"""macOS notifications via osascript (works without an app bundle)."""

from __future__ import annotations

import subprocess


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(title: str, message: str, sound: bool = True) -> None:
    script = f"display notification {_quote(message)} with title {_quote(title)}"
    if sound:
        script += ' sound name "Glass"'
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
    except Exception:
        pass
