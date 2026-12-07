"""A meeting is a folder in the meetings home holding its audio, transcript, notes and meeting.json."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import Config

# Lifecycle: recording -> recorded -> transcribing -> transcribed -> writing_notes -> done
# Failures:  transcription_failed (audio kept, retried), notes_failed (transcript kept, retried)
RECORDING = "recording"
RECORDED = "recorded"
TRANSCRIBING = "transcribing"
TRANSCRIBED = "transcribed"
WRITING_NOTES = "writing_notes"
DONE = "done"
TRANSCRIPTION_FAILED = "transcription_failed"
NOTES_FAILED = "notes_failed"

META_FILE = "meeting.json"


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:50].strip("-") or "meeting"


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@dataclass
class Meeting:
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def meta_path(self) -> Path:
        return self.path / META_FILE

    @property
    def segments_dir(self) -> Path:
        return self.path / "segments"

    @property
    def audio_path(self) -> Path:
        return self.path / "audio.m4a"

    @property
    def transcript_path(self) -> Path:
        return self.path / "transcript.md"

    @property
    def notes_path(self) -> Path:
        return self.path / "notes.md"

    def load(self) -> dict:
        try:
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def update(self, **changes) -> dict:
        meta = self.load()
        meta.update(changes)
        tmp = self.meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.meta_path)
        return meta

    @property
    def title(self) -> str:
        return self.load().get("title") or self.name

    @property
    def status(self) -> str:
        return self.load().get("status", "")

    @property
    def started_at(self) -> datetime:
        raw = self.load().get("started_at")
        return datetime.fromisoformat(raw) if raw else datetime.fromtimestamp(self.path.stat().st_mtime)

    def segment_files(self) -> list[Path]:
        if not self.segments_dir.exists():
            return []
        return sorted(self.segments_dir.glob("seg-*.flac"))

    def is_orphaned_recording(self) -> bool:
        """A meeting stuck in 'recording' whose recorder process is gone (crash, forced quit)."""
        meta = self.load()
        return meta.get("status") == RECORDING and not pid_alive(meta.get("recorder_pid"))


def create_meeting(cfg: Config, title: str = "", started_at: datetime | None = None) -> Meeting:
    started_at = started_at or datetime.now()
    title = title.strip()
    base = f"{started_at:%Y-%m-%d_%H%M}_{slugify(title) if title else 'meeting'}"
    path = cfg.home / base
    n = 2
    while path.exists():
        path = cfg.home / f"{base}-{n}"
        n += 1
    path.mkdir(parents=True)
    meeting = Meeting(path)
    meeting.update(
        title=title or f"Meeting {started_at:%Y-%m-%d %H:%M}",
        started_at=started_at.isoformat(timespec="seconds"),
        status=RECORDING,
        attempts=0,
    )
    return meeting


def list_meetings(cfg: Config) -> list[Meeting]:
    """All meetings, newest first."""
    meetings = [Meeting(p.parent) for p in cfg.home.glob(f"*/{META_FILE}")]
    return sorted(meetings, key=lambda m: m.name, reverse=True)


def find_meeting(cfg: Config, ref: str | None) -> Meeting:
    """Resolve 'latest', a folder name (or unique prefix/substring), or a path."""
    meetings = list_meetings(cfg)
    if not ref or ref == "latest":
        if not meetings:
            raise LookupError(f"No meetings in {cfg.home}")
        return meetings[0]
    path = Path(ref).expanduser()
    if (path / META_FILE).exists():
        return Meeting(path.resolve())
    matches = [m for m in meetings if m.name == ref] or [m for m in meetings if ref in m.name]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise LookupError(f"No meeting matches '{ref}'")
    raise LookupError(f"'{ref}' matches several meetings: " + ", ".join(m.name for m in matches[:5]))
