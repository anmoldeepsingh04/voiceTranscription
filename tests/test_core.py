from datetime import datetime, timedelta

import pytest

from meetnotes import pipeline
from meetnotes.config import Config, ensure_home
from meetnotes.meeting import DONE, RECORDING, create_meeting, find_meeting, format_duration, slugify
from meetnotes.notes import strip_fences
from meetnotes.transcriber import build_prompt, clean_segments, paragraphs


@pytest.fixture
def cfg(tmp_path):
    ensure_home(tmp_path)
    return Config(home=tmp_path)


def test_slugify():
    assert slugify("Project Sync: Q1 / Roadmap!") == "project-sync-q1-roadmap"
    assert slugify("   ") == "meeting"


def test_format_duration():
    assert format_duration(65) == "01:05"
    assert format_duration(3725) == "1:02:05"


def test_create_and_find_meeting(cfg):
    when = datetime(2026, 12, 7, 14, 0)
    a = create_meeting(cfg, "Project sync", started_at=when)
    b = create_meeting(cfg, "Project sync", started_at=when)
    assert a.name == "2026-12-07_1400_project-sync"
    assert b.name == "2026-12-07_1400_project-sync-2"
    assert a.status == RECORDING
    assert find_meeting(cfg, "latest").name == b.name
    assert find_meeting(cfg, a.name).name == a.name


def test_glossary_prompt(cfg):
    cfg.glossary_path.write_text("# comment\nKubernetes\n\nAnmol\n")
    assert cfg.glossary_terms() == ["Kubernetes", "Anmol"]
    assert build_prompt(["Kubernetes", "Anmol"]) == "Glossary: Kubernetes, Anmol."
    assert build_prompt([]) is None
    assert len(build_prompt(["x" * 50] * 100)) < 620


def test_clean_segments_drops_repetition_loops():
    segs = [{"start": i, "end": i + 1, "text": "Thank you."} for i in range(6)]
    assert len(clean_segments(segs)) == 2


def test_paragraphs_split_on_time_and_pauses():
    segs = [{"start": t, "end": t + 4, "text": f"s{t}"} for t in range(0, 130, 5)]
    paras = paragraphs(segs)
    assert paras[0][0] == 0
    assert all(b[0] - a[0] >= 20 for a, b in zip(paras, paras[1:]))
    assert len(paras) == 3  # 0-60, 60-120, 120+


def test_strip_fences():
    assert strip_fences("```markdown\n# Notes\n## A\n```") == "# Notes\n## A"
    assert strip_fences("# Notes") == "# Notes"


def test_cleanup_only_old_finished_meetings(cfg):
    cfg.audio_retention_days = 7
    old = create_meeting(cfg, "old", started_at=datetime.now() - timedelta(days=10))
    new = create_meeting(cfg, "new")
    for m in (old, new):
        m.audio_path.write_bytes(b"x")
        m.transcript_path.write_text("t")
        m.update(status=DONE, ended_at=m.load()["started_at"])
    assert pipeline.cleanup_audio(cfg) == [old.name]
    assert not old.audio_path.exists() and new.audio_path.exists()


def test_orphaned_recording_needs_work(cfg):
    m = create_meeting(cfg, "crashed")
    m.update(recorder_pid=999999)  # no such process
    assert pipeline.needs_work(m)
