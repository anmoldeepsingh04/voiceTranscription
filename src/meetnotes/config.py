"""Paths, user configuration and first-run setup of the meetings folder."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, fields
from importlib import resources
from pathlib import Path

DEFAULT_HOME = Path.home() / "Meetings"

DEFAULT_CONFIG = """\
# meetnotes configuration. Edit and restart the menu bar app to apply.

# Days to keep audio.m4a after notes are written. 0 = delete right away, -1 = keep forever.
audio_retention_days = 7

# Spoken language of your meetings ("en", "de", ...). Empty = auto-detect.
language = "en"

# Hugging Face repo of the MLX Whisper model.
whisper_model = "mlx-community/whisper-large-v3-turbo"

# Microphone name (or part of it). Empty = system default input.
input_device = ""

# Path to the `claude` CLI. Empty = search PATH and the usual install locations.
claude_path = ""

# Model for notes, passed to `claude --model` (e.g. "sonnet", "opus"). Empty = Claude Code default.
notes_model = ""

# Give up on a single notes run after this many minutes.
notes_timeout_minutes = 15

# Keep the Mac from going to sleep while the menu bar app is running (the screen can
# still turn off). Closing the lid still puts a MacBook to sleep.
keep_awake = true
"""

DEFAULT_GLOSSARY = """\
# One term per line: colleague names, project and product names, acronyms.
# Lines starting with # are ignored. These help Whisper spell things right,
# and Claude uses them to fix misheard words in the notes.
"""


@dataclass
class Config:
    home: Path
    audio_retention_days: int = 7
    language: str = "en"
    whisper_model: str = "mlx-community/whisper-large-v3-turbo"
    input_device: str = ""
    claude_path: str = ""
    notes_model: str = ""
    notes_timeout_minutes: int = 15
    keep_awake: bool = True

    @property
    def config_path(self) -> Path:
        return self.home / "config.toml"

    @property
    def glossary_path(self) -> Path:
        return self.home / "glossary.txt"

    @property
    def prompt_path(self) -> Path:
        return self.home / "notes_prompt.md"

    @property
    def state_dir(self) -> Path:
        return self.home / ".meetnotes"

    @property
    def worker_state_path(self) -> Path:
        return self.state_dir / "worker.json"

    @property
    def lock_path(self) -> Path:
        return self.state_dir / "worker.lock"

    @property
    def log_path(self) -> Path:
        return self.state_dir / "worker.log"

    def glossary_terms(self) -> list[str]:
        if not self.glossary_path.exists():
            return []
        terms = []
        for line in self.glossary_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                terms.append(line)
        return terms


def home_dir() -> Path:
    return Path(os.environ.get("MEETNOTES_HOME", DEFAULT_HOME)).expanduser()


def default_prompt() -> str:
    return resources.files("meetnotes.defaults").joinpath("notes_prompt.md").read_text(encoding="utf-8")


def ensure_home(home: Path | None = None) -> Path:
    """Create the meetings folder and default files if they don't exist yet."""
    home = home or home_dir()
    (home / ".meetnotes").mkdir(parents=True, exist_ok=True)
    defaults = {
        "config.toml": DEFAULT_CONFIG,
        "glossary.txt": DEFAULT_GLOSSARY,
        "notes_prompt.md": default_prompt(),
    }
    for name, content in defaults.items():
        path = home / name
        if not path.exists():
            path.write_text(content, encoding="utf-8")
    return home


def load_config() -> Config:
    home = ensure_home()
    values: dict = {}
    config_file = home / "config.toml"
    if config_file.exists():
        with config_file.open("rb") as f:
            values = tomllib.load(f)
    known = {f.name for f in fields(Config)} - {"home"}
    return Config(home=home, **{k: v for k, v in values.items() if k in known})
