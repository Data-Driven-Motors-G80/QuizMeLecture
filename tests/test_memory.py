import json

import pytest

from study_agent.memory import StudyMemory


def test_weak_topics_ranks_by_smoothed_error_rate(tmp_path):
    memory = StudyMemory(tmp_path / "m.json")
    for _ in range(3):
        memory.record("Myopia", "correct")
    memory.record("presbyopia", "incorrect")
    memory.record("presbyopia", "incorrect")
    memory.record("hyperopia", "partial")

    topics = [row["topic"] for row in memory.weak_topics()]
    assert topics == ["presbyopia", "hyperopia", "myopia"]


def test_one_lucky_answer_does_not_look_mastered(tmp_path):
    memory = StudyMemory(tmp_path / "m.json")
    memory.record("a", "correct")  # 1 of 1
    for _ in range(9):
        memory.record("b", "correct")
    memory.record("b", "incorrect")  # 9 of 10
    weakness = {row["topic"]: row["weakness"] for row in memory.weak_topics()}
    assert weakness["a"] > weakness["b"]


def test_memory_persists_and_stores_no_answer_text(tmp_path):
    path = tmp_path / "m.json"
    StudyMemory(path).record("  Accommodation ", "correct")
    reloaded = StudyMemory(path)
    assert reloaded.summary() == {"topics_seen": 1, "attempts": 1, "accuracy": 1.0}
    assert set(json.loads(path.read_text())) == {"topics", "history"}


def test_corrupt_memory_file_starts_fresh(tmp_path):
    path = tmp_path / "m.json"
    path.write_text("{not json")
    assert StudyMemory(path).weak_topics() == []


def test_unknown_outcome_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        StudyMemory(tmp_path / "m.json").record("x", "maybe")
