"""Microphone recorder that streams to disk in FLAC segments.

Audio is written continuously, in a new segment file every few minutes, so a crash
loses at most a few seconds. If the audio stream stalls (Mac went to sleep, mic was
unplugged) a watchdog reopens it into a new segment.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from datetime import datetime

import numpy as np
import sounddevice as sd
import soundfile as sf

from .meeting import RECORDED, Meeting

SEGMENT_SECONDS = 300
STALL_SECONDS = 5.0


def resolve_device(name: str) -> int | None:
    """Find an input device by (partial, case-insensitive) name. None = system default."""
    if not name:
        return None
    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] > 0 and name.lower() in dev["name"].lower():
            return idx
    return None


def input_devices() -> list[str]:
    return [d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0]


class Recorder:
    def __init__(self, meeting: Meeting, device_name: str = "", segment_seconds: int = SEGMENT_SECONDS):
        self.meeting = meeting
        self.device_name = device_name
        self.segment_seconds = segment_seconds
        self.state = "idle"  # idle | recording | paused | stopped
        self.peak = 0.0  # loudest sample since start, to detect a muted/denied mic

        self._queue: queue.Queue = queue.Queue()
        self._stream: sd.InputStream | None = None
        self._writer: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_callback = 0.0
        self._active_since: float | None = None
        self._accumulated = 0.0
        self._segment_index = 0
        self.restarts = 0

    # ---- public API -------------------------------------------------------

    @property
    def elapsed(self) -> float:
        extra = time.monotonic() - self._active_since if self._active_since else 0.0
        return self._accumulated + extra

    def start(self) -> None:
        self.meeting.segments_dir.mkdir(parents=True, exist_ok=True)
        self.meeting.update(recorder_pid=os.getpid())
        self._writer = threading.Thread(target=self._writer_loop, name="recorder-writer", daemon=True)
        self._writer.start()
        self._open_stream()
        self.state = "recording"
        self._active_since = time.monotonic()

    def pause(self) -> None:
        if self.state != "recording":
            return
        self._close_stream()
        self._queue.put(("rotate",))
        self._accumulated += time.monotonic() - self._active_since
        self._active_since = None
        self.state = "paused"

    def resume(self) -> None:
        if self.state != "paused":
            return
        self._open_stream()
        self._active_since = time.monotonic()
        self.state = "recording"

    def stop(self) -> float:
        """Stop and flush everything to disk. Returns the recorded duration in seconds."""
        if self.state in ("idle", "stopped"):
            return self._accumulated
        if self.state == "recording":
            self._accumulated += time.monotonic() - self._active_since
            self._active_since = None
        self._close_stream()
        self.state = "stopped"
        self._queue.put(("stop",))
        if self._writer:
            self._writer.join(timeout=10)
        self.meeting.update(
            status=RECORDED,
            ended_at=datetime.now().isoformat(timespec="seconds"),
            duration_seconds=round(self._accumulated, 1),
            recorder_pid=None,
        )
        return self._accumulated

    def discard(self) -> None:
        """Stop and delete the meeting folder entirely."""
        import shutil

        self._close_stream()
        self.state = "stopped"
        self._queue.put(("stop",))
        if self._writer:
            self._writer.join(timeout=10)
        shutil.rmtree(self.meeting.path, ignore_errors=True)

    # ---- stream handling --------------------------------------------------

    def _open_stream(self) -> None:
        with self._lock:
            device = resolve_device(self.device_name)
            info = sd.query_devices(device, "input")
            samplerate = int(info["default_samplerate"])
            self._stream = sd.InputStream(
                device=device,
                channels=1,
                samplerate=samplerate,
                dtype="int16",
                callback=self._make_callback(samplerate),
            )
            self._last_callback = time.monotonic()
            self._stream.start()

    def _close_stream(self) -> None:
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.abort()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None

    def _make_callback(self, samplerate: int):
        def callback(indata, frames, time_info, status):
            self._last_callback = time.monotonic()
            chunk = indata.copy()
            peak = float(np.abs(chunk).max()) / 32768.0 if len(chunk) else 0.0
            if peak > self.peak:
                self.peak = peak
            self._queue.put(("data", chunk, samplerate))

        return callback

    def _restart_stream(self) -> None:
        self._close_stream()
        self._queue.put(("rotate",))
        try:
            self._open_stream()
            self.restarts += 1
        except Exception:
            # Device not available yet (e.g. just waking up); the watchdog will try again.
            self._last_callback = time.monotonic()

    # ---- writer thread ----------------------------------------------------

    def _new_segment(self, samplerate: int) -> sf.SoundFile:
        self._segment_index += 1
        path = self.meeting.segments_dir / f"seg-{self._segment_index:04d}.flac"
        return sf.SoundFile(path, mode="w", samplerate=samplerate, channels=1, subtype="PCM_16", format="FLAC")

    def _writer_loop(self) -> None:
        current: sf.SoundFile | None = None
        current_rate = 0
        frames_in_segment = 0
        while True:
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                stalled = time.monotonic() - self._last_callback > STALL_SECONDS
                if self.state == "recording" and stalled:
                    self._restart_stream()
                continue

            kind = item[0]
            if kind == "data":
                _, chunk, rate = item
                if current is None or rate != current_rate or frames_in_segment >= self.segment_seconds * rate:
                    if current is not None:
                        current.close()
                    current, current_rate, frames_in_segment = self._new_segment(rate), rate, 0
                current.write(chunk)
                frames_in_segment += len(chunk)
            elif kind in ("rotate", "stop"):
                if current is not None:
                    current.close()
                    current = None
                if kind == "stop":
                    return
