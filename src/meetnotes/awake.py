"""Keep the Mac from idle-sleeping by running macOS's `caffeinate` tied to our process."""

from __future__ import annotations

import os
import subprocess


class KeepAwake:
    """`caffeinate -i -w <pid>`: blocks idle system sleep (the display may still sleep).

    `-w` makes caffeinate exit on its own when this process exits, so the Mac never
    stays awake after the app quits or crashes.
    """

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None

    @property
    def active(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def on(self) -> None:
        if self.active:
            return
        try:
            self._proc = subprocess.Popen(
                ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            self._proc = None

    def off(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None
