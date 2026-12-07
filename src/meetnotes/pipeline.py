"""The automatic pipeline: recorded audio -> audio.m4a -> transcript.md -> notes.md.

Runs as a separate background process (`meet process`) so the menu bar app stays
responsive and the Whisper model's memory is released afterwards. A lock file makes
sure only one worker runs at a time; each meeting's state lives in its meeting.json,
so anything interrupted or failed is picked up again on the next run.
"""

from __future__ import annotations

import fcntl
import json
import logging
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

from . import audio
from .config import Config
from .meeting import (
    DONE, NOTES_FAILED, RECORDED, RECORDING, TRANSCRIBED, TRANSCRIBING, TRANSCRIPTION_FAILED,
    WRITING_NOTES, Meeting, list_meetings,
)
from .notify import notify

MAX_AUTO_ATTEMPTS = 3
log = logging.getLogger("meetnotes")


def setup_logging(cfg: Config) -> None:
    if log.handlers:
        return
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(cfg.log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.addHandler(logging.StreamHandler(sys.stderr))
    log.setLevel(logging.INFO)


# ---- worker state shown in the menu bar --------------------------------------

def write_worker_state(cfg: Config, stage: str | None, meeting: Meeting | None = None) -> None:
    state = {"stage": stage, "meeting": meeting.name if meeting else None, "updated": time.time()}
    cfg.worker_state_path.write_text(json.dumps(state), encoding="utf-8")


def read_worker_state(cfg: Config) -> dict:
    try:
        return json.loads(cfg.worker_state_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


@contextmanager
def worker_lock(cfg: Config):
    """Yield True if we got the lock, False if another worker is already running."""
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.lock_path, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def worker_running(cfg: Config) -> bool:
    with worker_lock(cfg) as got:
        return not got


# ---- pipeline steps ----------------------------------------------------------

def finalize_audio(meeting: Meeting) -> None:
    """Merge the recorded segments into audio.m4a (no-op if that already happened)."""
    segments = meeting.segment_files()
    if segments:
        audio.merge_segments(segments, meeting.audio_path)
        meta = meeting.load()
        if not meta.get("duration_seconds"):
            meeting.update(duration_seconds=round(audio.duration_seconds(meeting.audio_path), 1))
        shutil.rmtree(meeting.segments_dir, ignore_errors=True)
    if not meeting.audio_path.exists():
        raise FileNotFoundError("No audio was recorded")


def needs_work(meeting: Meeting, include_exhausted: bool = False) -> bool:
    meta = meeting.load()
    status = meta.get("status")
    if status == RECORDING:
        return meeting.is_orphaned_recording()
    if status in (RECORDED, TRANSCRIBING, TRANSCRIBED, WRITING_NOTES):
        return True
    if status in (TRANSCRIPTION_FAILED, NOTES_FAILED):
        return include_exhausted or meta.get("attempts", 0) < MAX_AUTO_ATTEMPTS
    return False


def process_meeting(cfg: Config, meeting: Meeting) -> bool:
    """Run every remaining step for one meeting. Returns True if notes were written."""
    from . import notes as notes_mod
    from . import transcriber

    status = meeting.status
    log.info("Processing %s (status: %s)", meeting.name, status)

    # Step 1+2: audio and transcript (also the retry path for a failed transcription).
    if status in (RECORDING, RECORDED, TRANSCRIBING, TRANSCRIPTION_FAILED) or not meeting.transcript_path.exists():
        try:
            if status == RECORDING:  # recorder crashed: keep what was saved
                meeting.update(ended_at=datetime.now().isoformat(timespec="seconds"), recorder_pid=None)
            finalize_audio(meeting)
            meeting.update(status=TRANSCRIBING, error=None)
            write_worker_state(cfg, "transcribing", meeting)
            started = time.monotonic()
            language = transcriber.transcribe(cfg, meeting)
            meeting.update(status=TRANSCRIBED, language=language, attempts=0,
                           transcribed_in_seconds=round(time.monotonic() - started))
            log.info("Transcribed %s in %ss", meeting.name, round(time.monotonic() - started))
        except Exception as exc:
            attempts = meeting.load().get("attempts", 0) + 1
            meeting.update(status=TRANSCRIPTION_FAILED, error=str(exc), attempts=attempts)
            log.exception("Transcription failed for %s", meeting.name)
            notify("Transcription failed", f"{meeting.title}: {exc}"[:200])
            return False

    # Step 3: notes.
    try:
        meeting.update(status=WRITING_NOTES, error=None)
        write_worker_state(cfg, "writing_notes", meeting)
        notes_mod.generate_notes(cfg, meeting)
        meeting.update(status=DONE, attempts=0, notes_at=datetime.now().isoformat(timespec="seconds"))
        log.info("Notes written for %s", meeting.name)
        notify("Notes ready", meeting.title)
        return True
    except Exception as exc:
        attempts = meeting.load().get("attempts", 0) + 1
        meeting.update(status=NOTES_FAILED, error=str(exc), attempts=attempts)
        log.exception("Notes failed for %s", meeting.name)
        notify("Notes failed (transcript saved)", f"{meeting.title}: {exc}"[:200])
        return False


def process_pending(cfg: Config, only: Meeting | None = None, force: bool = False) -> int:
    """Process all meetings that need work (or just `only`). Returns how many got notes."""
    setup_logging(cfg)
    with worker_lock(cfg) as got:
        if not got:
            log.info("Another worker is already running; it will pick this up.")
            return 0
        done = 0
        tried: set[str] = set()
        try:
            while True:
                if only is not None:
                    queue = [only] if only.name not in tried else []
                else:
                    queue = [m for m in reversed(list_meetings(cfg))
                             if m.name not in tried and needs_work(m, include_exhausted=force)]
                if not queue:
                    break
                meeting = queue[0]
                tried.add(meeting.name)
                if force:
                    meeting.update(attempts=0)
                done += process_meeting(cfg, meeting)
        finally:
            write_worker_state(cfg, None)
            cleanup_audio(cfg)
        return done


def spawn_worker(cfg: Config) -> None:
    """Start `meet process` in the background, detached from the caller."""
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    out = open(cfg.state_dir / "worker.out", "a")
    subprocess.Popen(
        [sys.executable, "-m", "meetnotes", "process"],
        stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
    )


# ---- audio retention ---------------------------------------------------------

def cleanup_audio(cfg: Config) -> list[str]:
    """Delete audio.m4a of finished meetings older than audio_retention_days."""
    if cfg.audio_retention_days < 0:
        return []
    cutoff = datetime.now() - timedelta(days=cfg.audio_retention_days)
    removed = []
    for meeting in list_meetings(cfg):
        meta = meeting.load()
        if meta.get("status") != DONE or not meeting.audio_path.exists() or not meeting.transcript_path.exists():
            continue
        ended = datetime.fromisoformat(meta.get("ended_at") or meta.get("started_at"))
        if ended <= cutoff:
            meeting.audio_path.unlink()
            meeting.update(audio_deleted_at=datetime.now().isoformat(timespec="seconds"))
            removed.append(meeting.name)
            log.info("Deleted audio of %s (older than %s days)", meeting.name, cfg.audio_retention_days)
    return removed
