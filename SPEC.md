# Spec

## Goal

Capture in-person work meetings and turn them into notes automatically, so action items can be handed to Claude for planning.

## Requirements (agreed 2026-12-07)

| Area | Decision |
|---|---|
| Meetings | In person, ~1 hour, weekly, English, work context |
| Recording | MacBook built-in mic; menu bar app; consent reminder when starting |
| Transcription | Local, MLX Whisper `large-v3-turbo`, language fixed to English; glossary file for names and jargon |
| Live view | None. Transcribe after the recording stops |
| Speakers | No speaker labels in v1 (possible later phase) |
| Notes | Generated automatically after transcription by headless Claude Code (`claude -p`), no API key. Detailed: summary, decisions, all action items (no owner split), open questions, per-topic sections with timestamps |
| Output | `notes.md` per meeting; no task-tool integration |
| Retention | Audio deleted after 7 days; transcripts and notes kept |
| Fallback | `/meeting-notes` Claude Code command to view, merge or regenerate notes |

## Pipeline

1. **Record:** `sounddevice` → 5-minute FLAC segments; a watchdog reopens the stream after sleep or a device change.
2. **Finalize:** ffmpeg merges segments into `audio.m4a` (16 kHz mono AAC, about 22 MB/h).
3. **Transcribe:** MLX Whisper with the glossary as the initial prompt, word timestamps and silence-hallucination filtering → timestamped `transcript.md`.
4. **Notes:** `claude -p <notes_prompt.md + meeting details>` with the transcript on stdin → `notes.md`.
5. **Notify:** macOS notification.

Each meeting's state is kept in `meeting.json` (`recording → recorded → transcribing → transcribed → writing_notes → done`, or `*_failed`). Only one background worker (`meet process`) runs at a time, enforced by a lock file. It resumes interrupted work and retries failures up to 3 times. The menu bar app starts it after each recording, at launch and every 30 minutes.

## Later

- Speaker labels (pyannote)
- Start at login / proper `.app` bundle
- Smaller (4-bit) Whisper model or remote transcription to save disk space
- Search across past meetings
