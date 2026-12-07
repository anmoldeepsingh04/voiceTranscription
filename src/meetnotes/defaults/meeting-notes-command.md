---
description: Show or regenerate notes for a recorded meeting (latest by default)
argument-hint: "[latest | meeting-folder | today | this week | regenerate <meeting>]"
---

Meeting recordings live in `~/Meetings/`, one folder per meeting with `transcript.md` and `notes.md` (written automatically by the `meet` tool).

Request: $ARGUMENTS

- No argument or `latest`: read `notes.md` of the newest meeting folder (folder names start with `YYYY-MM-DD_HHMM`). If it has no notes yet, run `meet notes latest` first.
- A folder name or part of one: same, for that meeting.
- `today` / `this week` / a date range: read `notes.md` of every meeting in that range and merge their action items, decisions and open questions into one list, citing which meeting each came from.
- `regenerate <meeting>`: run `meet notes <meeting>` to rewrite its notes (for example after editing `~/Meetings/glossary.txt` or `~/Meetings/notes_prompt.md`), then read the result.

Use `meet list` to see meetings and their status. Then give a short overview: the summary and the action items with deadlines. Be ready to help plan work from them.
