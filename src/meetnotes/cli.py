"""`meet` command-line interface."""

from __future__ import annotations

import argparse
import shutil
import signal
import sys
import time
from importlib import resources
from pathlib import Path

from .config import load_config
from .meeting import (
    DONE, NOTES_FAILED, RECORDED, TRANSCRIBED, Meeting, create_meeting, find_meeting, format_duration,
    list_meetings,
)


def cmd_app(args) -> int:
    from .app import run

    run()
    return 0


def cmd_record(args) -> int:
    from . import pipeline
    from .recorder import Recorder

    cfg = load_config()
    meeting = create_meeting(cfg, args.title or "")
    recorder = Recorder(meeting, cfg.input_device)
    print("Reminder: tell everyone in the room that you're recording.")
    recorder.start()
    print(f"Recording to {meeting.path}\nPress Ctrl+C to stop.")
    stop = False

    def handle(sig, frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, handle)
    signal.signal(signal.SIGTERM, handle)
    warned = False
    while not stop:
        time.sleep(0.5)
        print(f"\r  {format_duration(recorder.elapsed)}  level {recorder.peak:4.2f}   ", end="", flush=True)
        if not warned and recorder.elapsed > 5 and recorder.peak == 0:
            print("\n  Warning: the microphone is silent. Check System Settings > Privacy & Security > Microphone.")
            warned = True
    duration = recorder.stop()
    print(f"\nSaved {format_duration(duration)} of audio.")
    if args.no_process:
        print(f"Process it later with: meet process {meeting.name}")
        return 0
    return cmd_process(argparse.Namespace(meeting=meeting.name, force=False, background=args.background))


def cmd_import(args) -> int:
    from . import audio

    cfg = load_config()
    source = Path(args.file).expanduser()
    if not source.exists():
        print(f"File not found: {source}", file=sys.stderr)
        return 1
    meeting = create_meeting(cfg, args.title or source.stem)
    audio.convert_to_m4a(source, meeting.audio_path)
    meeting.update(status=RECORDED, duration_seconds=round(audio.duration_seconds(meeting.audio_path), 1),
                   imported_from=str(source))
    print(f"Imported into {meeting.path}")
    if args.no_process:
        return 0
    return cmd_process(argparse.Namespace(meeting=meeting.name, force=False, background=args.background))


def cmd_process(args) -> int:
    from . import pipeline

    cfg = load_config()
    if getattr(args, "background", False):
        pipeline.spawn_worker(cfg)
        print(f"Processing in the background. You'll get a notification. Log: {cfg.log_path}")
        return 0
    only = find_meeting(cfg, args.meeting) if args.meeting else None
    if only and args.force and only.status == DONE:
        only.update(status=TRANSCRIBED)  # regenerate notes
    count = pipeline.process_pending(cfg, only=only, force=args.force)
    if only:
        status = only.status
        print(f"{only.name}: {status}" + (f" ({only.load().get('error')})" if status != DONE else ""))
        if status == DONE:
            print(f"Notes: {only.notes_path}")
        return 0 if status == DONE else 1
    print(f"Done. Notes written for {count} meeting(s).")
    return 0


def cmd_transcribe(args) -> int:
    from . import pipeline, transcriber

    cfg = load_config()
    meeting = find_meeting(cfg, args.meeting)
    pipeline.finalize_audio(meeting)
    print(f"Transcribing {meeting.name} (the first run downloads the model, ~1.6 GB)...")
    started = time.monotonic()
    language = transcriber.transcribe(cfg, meeting)
    meeting.update(status=TRANSCRIBED, language=language, error=None, attempts=0)
    print(f"Done in {time.monotonic() - started:.0f}s: {meeting.transcript_path}")
    return 0


def cmd_notes(args) -> int:
    from . import notes

    cfg = load_config()
    meeting = find_meeting(cfg, args.meeting)
    if not meeting.transcript_path.exists():
        print(f"{meeting.name} has no transcript yet. Run: meet transcribe {meeting.name}", file=sys.stderr)
        return 1
    print(f"Writing notes for {meeting.name} with Claude Code...")
    try:
        path = notes.generate_notes(cfg, meeting)
    except Exception as exc:
        meeting.update(status=NOTES_FAILED, error=str(exc))
        print(f"Failed: {exc}", file=sys.stderr)
        return 1
    meeting.update(status=DONE, error=None, attempts=0)
    print(path)
    return 0


def cmd_list(args) -> int:
    cfg = load_config()
    meetings = list_meetings(cfg)[: args.limit]
    if not meetings:
        print(f"No meetings yet in {cfg.home}")
    for m in meetings:
        meta = m.load()
        duration = format_duration(meta.get("duration_seconds") or 0)
        flags = "".join([
            "A" if m.audio_path.exists() or m.segment_files() else "-",
            "T" if m.transcript_path.exists() else "-",
            "N" if m.notes_path.exists() else "-",
        ])
        print(f"{m.name:<48} {duration:>8}  {flags}  {meta.get('status', '?')}")
    return 0


def cmd_cleanup(args) -> int:
    from . import pipeline

    cfg = load_config()
    removed = pipeline.cleanup_audio(cfg)
    print(f"Deleted audio of {len(removed)} meeting(s)." if removed else "Nothing to clean up.")
    return 0


def cmd_devices(args) -> int:
    from .recorder import input_devices

    for name in input_devices():
        print(name)
    return 0


def cmd_init(args) -> int:
    cfg = load_config()
    print(f"Meetings folder: {cfg.home}")
    commands_dir = Path.home() / ".claude" / "commands"
    commands_dir.mkdir(parents=True, exist_ok=True)
    target = commands_dir / "meeting-notes.md"
    source = resources.files("meetnotes.defaults").joinpath("meeting-notes-command.md")
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"Installed Claude Code command: {target}  (use /meeting-notes)")
    from .notes import find_claude

    claude = find_claude(cfg)
    print(f"Claude Code CLI: {claude or 'NOT FOUND (needed for automatic notes)'}")
    print(f"ffmpeg: {shutil.which('ffmpeg') or 'NOT FOUND (brew install ffmpeg)'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="meet", description="Record meetings, transcribe locally, get notes automatically.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("app", help="run the menu bar app").set_defaults(func=cmd_app)

    p = sub.add_parser("record", help="record from the terminal (Ctrl+C to stop), then transcribe + write notes")
    p.add_argument("title", nargs="?", help="meeting title")
    p.add_argument("--no-process", action="store_true", help="only record")
    p.add_argument("--background", action="store_true", help="process in the background after stopping")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("import", help="import an audio file (e.g. a phone recording) as a meeting")
    p.add_argument("file")
    p.add_argument("--title")
    p.add_argument("--no-process", action="store_true")
    p.add_argument("--background", action="store_true")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("process", help="run the pipeline for pending meetings (or one meeting)")
    p.add_argument("meeting", nargs="?", help="meeting folder name; default: everything pending")
    p.add_argument("--force", action="store_true", help="retry even after repeated failures / regenerate notes")
    p.add_argument("--background", action="store_true")
    p.set_defaults(func=cmd_process)

    p = sub.add_parser("transcribe", help="(re)transcribe a meeting")
    p.add_argument("meeting", nargs="?", default="latest")
    p.set_defaults(func=cmd_transcribe)

    p = sub.add_parser("notes", help="(re)generate notes.md for a meeting with Claude Code")
    p.add_argument("meeting", nargs="?", default="latest")
    p.set_defaults(func=cmd_notes)

    p = sub.add_parser("list", help="list meetings  (A=audio T=transcript N=notes)")
    p.add_argument("-n", "--limit", type=int, default=20)
    p.set_defaults(func=cmd_list)

    sub.add_parser("cleanup", help="delete audio older than audio_retention_days").set_defaults(func=cmd_cleanup)
    sub.add_parser("devices", help="list microphones").set_defaults(func=cmd_devices)
    sub.add_parser("init", help="set up ~/Meetings and install the /meeting-notes Claude Code command").set_defaults(func=cmd_init)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except LookupError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
