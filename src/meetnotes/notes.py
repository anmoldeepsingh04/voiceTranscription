"""Turn a transcript into notes.md by running Claude Code headless (`claude -p`).

Uses your existing Claude Code login, so no API key is needed.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from pathlib import Path

from .config import Config
from .meeting import Meeting, format_duration

# A GUI app (menu bar, login item) gets a minimal PATH, so look in the usual places too.
EXTRA_PATHS = [
    Path.home() / ".local/bin",
    Path.home() / ".claude/local",
    Path("/opt/homebrew/bin"),
    Path("/usr/local/bin"),
]


def find_claude(cfg: Config) -> str | None:
    if cfg.claude_path:
        path = Path(cfg.claude_path).expanduser()
        return str(path) if path.exists() else None
    found = shutil.which("claude")
    if found:
        return found
    for directory in EXTRA_PATHS:
        candidate = directory / "claude"
        if candidate.exists():
            return str(candidate)
    # Last resort: the binary bundled with the VS Code extension (newest version).
    bundled = sorted(glob.glob(str(Path.home() / ".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude")))
    return bundled[-1] if bundled else None


def build_prompt(cfg: Config, meeting: Meeting) -> str:
    meta = meeting.load()
    template = cfg.prompt_path.read_text(encoding="utf-8") if cfg.prompt_path.exists() else ""
    terms = cfg.glossary_terms()
    context = [
        "",
        "Meeting details:",
        f"- Title: {meeting.title}",
        f"- Date: {meeting.started_at:%Y-%m-%d (%A)} {meeting.started_at:%H:%M}",
        f"- Duration: {format_duration(meta.get('duration_seconds') or 0)}",
        f"- Glossary: {', '.join(terms) if terms else '(empty)'}",
        "",
        "The full transcript is provided on standard input.",
    ]
    return template.rstrip() + "\n" + "\n".join(context)


def strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def generate_notes(cfg: Config, meeting: Meeting) -> Path:
    claude = find_claude(cfg)
    if not claude:
        raise FileNotFoundError(
            "Claude Code CLI not found. Install it (https://docs.claude.com/en/docs/claude-code) "
            "or set claude_path in config.toml."
        )
    transcript = meeting.transcript_path.read_text(encoding="utf-8")
    # Pure text-in/text-out: no tools, and don't clutter your Claude Code session history.
    cmd = [
        claude, "-p", build_prompt(cfg, meeting),
        "--output-format", "text",
        "--tools", "",
        "--no-session-persistence",
    ]
    if cfg.notes_model:
        cmd += ["--model", cfg.notes_model]
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([env.get("PATH", "")] + [str(p) for p in EXTRA_PATHS])
    try:
        result = subprocess.run(
            cmd,
            input=transcript,
            capture_output=True,
            text=True,
            timeout=cfg.notes_timeout_minutes * 60,
            cwd=meeting.path,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Claude did not finish within {cfg.notes_timeout_minutes} minutes") from exc
    notes = strip_fences(result.stdout)
    if result.returncode != 0 or not notes:
        detail = (result.stderr or result.stdout).strip().splitlines()[-5:]
        raise RuntimeError("claude -p failed: " + (" | ".join(detail) or f"exit code {result.returncode}"))
    if "## " not in notes:
        raise RuntimeError("Claude's reply doesn't look like notes: " + notes[:200])
    tmp = meeting.notes_path.with_suffix(".part")
    tmp.write_text(notes + "\n", encoding="utf-8")
    tmp.replace(meeting.notes_path)
    return meeting.notes_path
