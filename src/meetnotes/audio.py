"""ffmpeg helpers: merge recorded segments into one compressed file, import external audio."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

# Whisper works at 16 kHz mono, so we store speech at that rate: ~22 MB per hour at 48 kbps AAC.
SAMPLE_RATE = 16000
BITRATE = "48k"


def ffmpeg_path() -> str:
    for candidate in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if candidate and Path(candidate).exists():
            return candidate
    raise FileNotFoundError("ffmpeg not found. Install it with: brew install ffmpeg")


def _run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        tail = "\n".join(result.stderr.strip().splitlines()[-8:])
        raise RuntimeError(f"ffmpeg failed:\n{tail}")


def merge_segments(segments: list[Path], output: Path) -> None:
    """Concatenate recorded segments (which may differ in sample rate) into one 16 kHz mono AAC file."""
    if not segments:
        raise ValueError("No audio segments to merge")
    cmd = [ffmpeg_path(), "-hide_banner", "-y"]
    for seg in segments:
        cmd += ["-i", str(seg)]
    chains = "".join(
        f"[{i}:a]aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=mono[a{i}];"
        for i in range(len(segments))
    )
    inputs = "".join(f"[a{i}]" for i in range(len(segments)))
    graph = f"{chains}{inputs}concat=n={len(segments)}:v=0:a=1[out]"
    tmp = output.with_name(output.stem + ".part" + output.suffix)
    cmd += ["-filter_complex", graph, "-map", "[out]", "-c:a", "aac", "-b:a", BITRATE, str(tmp)]
    _run(cmd)
    tmp.replace(output)


def convert_to_m4a(source: Path, output: Path) -> None:
    """Convert any audio/video file ffmpeg understands into the meeting's audio.m4a."""
    tmp = output.with_name(output.stem + ".part" + output.suffix)
    _run([
        ffmpeg_path(), "-hide_banner", "-y", "-i", str(source), "-vn",
        "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "aac", "-b:a", BITRATE, str(tmp),
    ])
    tmp.replace(output)


def duration_seconds(path: Path) -> float:
    ffprobe = str(Path(ffmpeg_path()).with_name("ffprobe"))
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0
