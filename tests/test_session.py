import json

import pytest

from study_agent.memory import StudyMemory
from study_agent.session import StudySession

from .fakes import LECTURE


@pytest.fixture
def session(tmp_path):
    return StudySession(LECTURE, StudyMemory(tmp_path / "m.json"))


def call(session, name, **args):
    output, is_error = session.call_tool(name, args)
    return json.loads(output), is_error


def test_save_flashcard_accepts_a_supported_card(session):
    out, err = call(
        session, "save_flashcard",
        front="How is myopia corrected?", back="With a concave (minus) lens.", topic="Myopia", source_ids=["page-2"],
    )
    assert not err and out["saved"] == "card-1"
    assert session.flashcards["card-1"].sources == ["Page 2"]
    assert session.flashcards["card-1"].topic == "myopia"


def test_save_flashcard_rejects_made_up_page(session):
    out, err = call(session, "save_flashcard", front="Q", back="A concave lens", topic="t", source_ids=["page-12"])
    assert err and "Unknown source_id" in out["error"]


def test_save_flashcard_rejects_answer_the_cited_page_does_not_state(session):
    out, err = call(
        session, "save_flashcard",
        front="How is myopia corrected?", back="With a concave (minus) lens.", topic="myopia", source_ids=["page-3"],
    )
    assert err and "concave" in out["error"]


def test_save_flashcard_rejects_swapped_lens_type(session):
    out, err = call(
        session, "save_flashcard",
        front="How is myopia corrected?", back="Myopia is corrected with a convex (plus) lens.", topic="myopia",
        source_ids=["page-2"],
    )
    assert err and "convex" in out["error"] and "Page 3" in out["error"]


def test_save_flashcard_rejects_general_knowledge_not_in_lecture(session):
    out, err = call(
        session, "save_flashcard",
        front="Normal IOP?", back="Normal intraocular pressure is 10 to 21 mmHg.", topic="glaucoma", source_ids=["page-2"],
    )
    assert err


def test_duplicate_card_front_is_rejected(session):
    args = dict(front="How is myopia corrected?", back="Concave (minus) lens", topic="myopia", source_ids=["page-2"])
    call(session, "save_flashcard", **args)
    out, err = call(session, "save_flashcard", **{**args, "front": "how is MYOPIA corrected"})
    assert err and "already exists" in out["error"]


def test_quiz_question_validation(session):
    good = dict(
        question="Which lens corrects hyperopia?",
        choices=["Concave (minus) lens", "Convex (plus) lens", "Prism", "Pinhole"],
        answer_index=1,
        explanation="Hyperopia is corrected with a convex (plus) lens.",
        topic="hyperopia",
        source_ids=["page-3"],
    )
    assert call(session, "save_quiz_question", **{**good, "answer_index": 7})[1]
    assert call(session, "save_quiz_question", **{**good, "choices": ["A", "A", "B", "C"]})[1]
    assert call(session, "save_quiz_question", **{**good, "choices": ["A", "B"], "answer_index": 0})[1]
    out, err = call(session, "save_quiz_question", **good)
    assert not err and out["saved"] == "q-1"
    assert "answer_index" not in session.questions["q-1"].public()


def test_answer_question_is_graded_without_a_model_and_updates_memory(session):
    call(
        session, "save_quiz_question",
        question="Which lens corrects hyperopia?",
        choices=["Concave (minus) lens", "Convex (plus) lens", "Prism", "Pinhole"],
        answer_index=1, explanation="Hyperopia is corrected with a convex (plus) lens.",
        topic="hyperopia", source_ids=["page-3"],
    )
    assert session.answer_question("q-1", 0)["correct"] is False
    assert session.answer_question("q-1", 1)["correct"] is True
    assert session.memory.weak_topics()[0]["attempts"] == 2


def test_record_grade_updates_memory_once(session):
    call(session, "save_flashcard", front="Myopia fix?", back="Concave (minus) lens", topic="myopia", source_ids=["page-2"])
    out, err = call(session, "record_grade", card_id="card-1", verdict="incorrect", feedback="Plus lenses are for hyperopia.")
    assert not err
    out, err = call(session, "record_grade", card_id="card-1", verdict="correct", feedback="again")
    assert err and "already graded" in out["error"]
    assert session.memory.summary()["attempts"] == 1


def test_unknown_tool_and_bad_arguments_return_errors_not_exceptions(session):
    assert call(session, "delete_everything")[1]
    out, err = call(session, "search_lecture", q="myopia")
    assert err and "Bad arguments" in out["error"]
