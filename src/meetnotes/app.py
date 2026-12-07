"""macOS menu bar app: start/stop recordings; transcription and notes happen automatically."""

from __future__ import annotations

import subprocess

import rumps

from . import pipeline
from .awake import KeepAwake
from .config import load_config
from .meeting import DONE, NOTES_FAILED, TRANSCRIPTION_FAILED, create_meeting, format_duration, list_meetings
from .notify import notify
from .recorder import Recorder

IDLE = "🎙"
STAGE_ICONS = {"transcribing": "⏳", "writing_notes": "📝"}
STATUS_ICONS = {DONE: "✅", NOTES_FAILED: "⚠️", TRANSCRIPTION_FAILED: "⚠️"}
RECENT_COUNT = 8
PERIODIC_SECONDS = 30 * 60  # retry failed steps and clean up old audio


def open_path(path) -> None:
    subprocess.run(["open", str(path)])


def open_text(path) -> None:
    subprocess.run(["open", "-t", str(path)])


class MeetApp(rumps.App):
    def __init__(self):
        super().__init__("meetnotes", title=IDLE, quit_button=None)
        self.cfg = load_config()
        self.recorder: Recorder | None = None
        self.silence_warned = False
        self._recent_signature = None
        self._ticks = 0

        self.start_item = rumps.MenuItem("Start Recording…", callback=self.start_recording)
        self.stop_item = rumps.MenuItem("Stop", callback=None)
        self.pause_item = rumps.MenuItem("Pause", callback=None)
        self.discard_item = rumps.MenuItem("Discard Recording", callback=None)
        self.status_item = rumps.MenuItem("Idle", callback=None)
        self.recent_menu = rumps.MenuItem("Recent Meetings")
        self.keep_awake = KeepAwake()
        self.awake_item = rumps.MenuItem("Prevent Sleep", callback=self.toggle_keep_awake)
        if self.cfg.keep_awake:
            self.keep_awake.on()
        self.awake_item.state = int(self.keep_awake.active)
        self.menu = [
            self.start_item,
            self.stop_item,
            self.pause_item,
            self.discard_item,
            None,
            self.status_item,
            self.recent_menu,
            rumps.MenuItem("Open Meetings Folder", callback=lambda _: open_path(self.cfg.home)),
            self.awake_item,
            None,
            rumps.MenuItem("Edit Glossary…", callback=lambda _: open_text(self.cfg.glossary_path)),
            rumps.MenuItem("Edit Notes Prompt…", callback=lambda _: open_text(self.cfg.prompt_path)),
            rumps.MenuItem("Edit Settings…", callback=lambda _: open_text(self.cfg.config_path)),
            rumps.MenuItem("Retry Failed Meetings", callback=self.retry_failed),
            rumps.MenuItem("Open Log", callback=lambda _: open_text(self.cfg.log_path)),
            None,
            rumps.MenuItem("Quit", callback=self.quit),
        ]
        self.refresh_recent()
        rumps.Timer(self.tick, 1).start()
        rumps.Timer(self.periodic, PERIODIC_SECONDS).start()
        # Pick up anything left over from last time (crash mid-recording, failed notes, ...).
        pipeline.spawn_worker(self.cfg)

    # ---- recording --------------------------------------------------------

    def start_recording(self, _):
        window = rumps.Window(
            message="Remember to tell everyone in the room that you're recording.\n\nMeeting title (optional):",
            title="Start Recording",
            default_text="",
            ok="Start",
            cancel="Cancel",
            dimensions=(280, 24),
        )
        response = window.run()
        if not response.clicked:
            return
        meeting = create_meeting(self.cfg, response.text)
        recorder = Recorder(meeting, self.cfg.input_device)
        try:
            recorder.start()
        except Exception as exc:
            recorder.discard()
            rumps.alert("Couldn't start recording", str(exc))
            return
        self.recorder = recorder
        self.silence_warned = False
        self.update_controls()

    def stop_recording(self, _):
        if not self.recorder:
            return
        recorder, self.recorder = self.recorder, None
        duration = recorder.stop()
        self.update_controls()
        notify("Recording saved", f"{recorder.meeting.title} ({format_duration(duration)}). Transcribing…", sound=False)
        pipeline.spawn_worker(self.cfg)
        self.refresh_recent(force=True)

    def toggle_pause(self, _):
        if not self.recorder:
            return
        if self.recorder.state == "recording":
            self.recorder.pause()
        else:
            self.recorder.resume()
        self.update_controls()

    def discard_recording(self, _):
        if not self.recorder:
            return
        if rumps.alert("Discard this recording?", "The audio will be deleted.", ok="Discard", cancel="Keep") != 1:
            return
        self.recorder.discard()
        self.recorder = None
        self.update_controls()

    def update_controls(self):
        recording = self.recorder is not None
        self.start_item.set_callback(None if recording else self.start_recording)
        self.stop_item.set_callback(self.stop_recording if recording else None)
        self.stop_item.title = "Stop & Make Notes" if recording else "Stop"
        self.pause_item.set_callback(self.toggle_pause if recording else None)
        self.pause_item.title = "Resume" if recording and self.recorder.state == "paused" else "Pause"
        self.discard_item.set_callback(self.discard_recording if recording else None)
        self.update_title()

    # ---- status -----------------------------------------------------------

    def update_title(self):
        stage = pipeline.read_worker_state(self.cfg).get("stage")
        stage_icon = STAGE_ICONS.get(stage, "")
        if self.recorder:
            icon = "⏸" if self.recorder.state == "paused" else "🔴"
            title = f"{icon} {format_duration(self.recorder.elapsed)}"
            self.title = f"{title} {stage_icon}".strip()
        else:
            self.title = stage_icon or IDLE
        if stage == "transcribing":
            self.status_item.title = "Transcribing…"
        elif stage == "writing_notes":
            self.status_item.title = "Writing notes with Claude…"
        else:
            self.status_item.title = "Recording" if self.recorder else "Idle"

    def tick(self, _):
        self._ticks += 1
        self.update_title()
        rec = self.recorder
        if rec and not self.silence_warned and rec.elapsed > 5 and rec.peak == 0:
            self.silence_warned = True
            notify("Microphone is silent",
                   "No sound is coming in. Check System Settings > Privacy & Security > Microphone.")
        if self._ticks % 5 == 0:
            self.refresh_recent()

    def periodic(self, _):
        pipeline.spawn_worker(self.cfg)  # retries failed steps, then deletes old audio

    def toggle_keep_awake(self, _):
        """Turn sleep prevention on/off for this session (config.toml sets the default)."""
        if self.keep_awake.active:
            self.keep_awake.off()
        else:
            self.keep_awake.on()
        self.awake_item.state = int(self.keep_awake.active)

    def retry_failed(self, _):
        for m in list_meetings(self.cfg):
            if m.status in (NOTES_FAILED, TRANSCRIPTION_FAILED):
                m.update(attempts=0)
        pipeline.spawn_worker(self.cfg)

    # ---- recent meetings submenu -----------------------------------------

    def refresh_recent(self, force: bool = False):
        meetings = list_meetings(self.cfg)[:RECENT_COUNT]
        signature = [(m.name, m.status) for m in meetings]
        if not force and signature == self._recent_signature:
            return
        self._recent_signature = signature
        if self.recent_menu._menu is not None:
            self.recent_menu.clear()
        if not meetings:
            self.recent_menu.add(rumps.MenuItem("No meetings yet"))
            return
        for m in meetings:
            icon = STATUS_ICONS.get(m.status, "⏳")
            label = f"{icon} {m.started_at:%a %d %b %H:%M}: {m.title}"
            item = rumps.MenuItem(label)
            target = m.notes_path if m.notes_path.exists() else (
                m.transcript_path if m.transcript_path.exists() else m.path)
            item.add(rumps.MenuItem("Open Notes" if target == m.notes_path else "Open", callback=lambda _, t=target: open_path(t)))
            item.add(rumps.MenuItem("Open Folder", callback=lambda _, p=m.path: open_path(p)))
            if m.status in (NOTES_FAILED, TRANSCRIPTION_FAILED):
                err = (m.load().get("error") or "")[:80]
                item.add(rumps.MenuItem(f"Error: {err}"))
            self.recent_menu.add(item)

    # ---- quit -------------------------------------------------------------

    def quit(self, _):
        if self.recorder:
            choice = rumps.alert("A recording is in progress", "Save it and quit?", ok="Save & Quit", cancel="Cancel")
            if choice != 1:
                return
            self.stop_recording(None)
        self.keep_awake.off()
        rumps.quit_application()


def hide_dock_icon() -> None:
    try:
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory

        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    except Exception:
        pass


def run() -> None:
    hide_dock_icon()
    MeetApp().run()
