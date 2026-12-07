"""Local transcription with MLX Whisper, written out as a timestamped Markdown transcript."""

from __future__ import annotations

from .config import Config
from .meeting import Meeting, format_duration

# Start a new timestamped paragraph after this long, or after a pause once a paragraph is long enough.
PARAGRAPH_MAX_SECONDS = 60.0
PARAGRAPH_MIN_SECONDS = 20.0
PAUSE_SECONDS = 2.0

# Whisper's prompt window is ~224 tokens; keep the glossary hint comfortably inside it.
MAX_PROMPT_CHARS = 600


def stamp(seconds: float) -> str:
    return format_duration(seconds)


def build_prompt(terms: list[str]) -> str | None:
    if not terms:
        return None
    prompt = "Glossary: "
    for term in terms:
        addition = (", " if prompt != "Glossary: " else "") + term
        if len(prompt) + len(addition) > MAX_PROMPT_CHARS:
            break
        prompt += addition
    return prompt + "."


def clean_segments(segments: list[dict]) -> list[dict]:
    """Drop empty segments and Whisper's classic repetition loops (same line over and over)."""
    cleaned: list[dict] = []
    repeats = 0
    for seg in segments:
        text = seg.get("text", "").strip()
        if not text:
            continue
        if cleaned and text == cleaned[-1]["text"]:
            repeats += 1
            if repeats >= 2:
                continue
        else:
            repeats = 0
        cleaned.append({"start": float(seg["start"]), "end": float(seg["end"]), "text": text})
    return cleaned


def paragraphs(segments: list[dict]) -> list[tuple[float, str]]:
    paras: list[tuple[float, list[str]]] = []
    last_end = None
    for seg in segments:
        if not paras:
            paras.append((seg["start"], [seg["text"]]))
        else:
            para_start = paras[-1][0]
            length = seg["start"] - para_start
            pause = seg["start"] - (last_end or seg["start"])
            if length >= PARAGRAPH_MAX_SECONDS or (pause >= PAUSE_SECONDS and length >= PARAGRAPH_MIN_SECONDS):
                paras.append((seg["start"], [seg["text"]]))
            else:
                paras[-1][1].append(seg["text"])
        last_end = seg["end"]
    return [(start, " ".join(texts)) for start, texts in paras]


def render_transcript(meeting: Meeting, segments: list[dict], language: str, model: str) -> str:
    meta = meeting.load()
    lines = [
        f"# Transcript: {meeting.title}",
        "",
        f"- Date: {meeting.started_at:%Y-%m-%d %H:%M}",
        f"- Duration: {format_duration(meta.get('duration_seconds') or 0)}",
        f"- Language: {language}",
        f"- Model: {model}",
        "",
        "---",
        "",
    ]
    paras = paragraphs(clean_segments(segments))
    if not paras:
        lines.append("_No speech detected._")
    for start, text in paras:
        lines += [f"**[{stamp(start)}]** {text}", ""]
    return "\n".join(lines).rstrip() + "\n"


def transcribe(cfg: Config, meeting: Meeting) -> str:
    """Transcribe meeting.audio_path into meeting.transcript_path. Returns the detected language."""
    import mlx_whisper  # heavy import, keep it out of the menu bar app

    options: dict = {
        "path_or_hf_repo": cfg.whisper_model,
        "initial_prompt": build_prompt(cfg.glossary_terms()),
        # Word timestamps let Whisper skip hallucinated text during long silences.
        "word_timestamps": True,
        "hallucination_silence_threshold": 2.0,
        "verbose": None,
    }
    if cfg.language:
        options["language"] = cfg.language
    result = mlx_whisper.transcribe(str(meeting.audio_path), **options)
    language = result.get("language") or cfg.language or "unknown"
    text = render_transcript(meeting, result.get("segments", []), language, cfg.whisper_model)
    tmp = meeting.transcript_path.with_suffix(".part")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(meeting.transcript_path)
    return language
