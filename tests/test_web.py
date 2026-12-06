import io

import pytest
from pptx import Presentation

import app as app_module
from study_agent import web
from study_agent.agent import StudyAgent

from .fakes import FakeClient, reply, text, tool


def make_pptx() -> bytes:
    prs = Presentation()
    for title, body in [
        ("Myopia", "In myopia, parallel light focuses in front of the retina. Corrected with a concave (minus) lens."),
        ("Hyperopia", "Hyperopia is corrected with a convex (plus) lens."),
    ]:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


@pytest.fixture
def client_factory(tmp_path):
    def build(replies):
        web.reset_state()
        flask_app = app_module.app
        flask_app.config.update(
            TESTING=True,
            STUDY_MEMORY_PATH=str(tmp_path / "memory.json"),
            STUDY_AGENT=StudyAgent(client=FakeClient(replies)),
        )
        return flask_app.test_client()

    yield build
    web.reset_state()
    app_module.app.config.pop("STUDY_AGENT", None)


def upload(client):
    res = client.post("/study/sessions", data={"file": (io.BytesIO(make_pptx()), "lecture.pptx")})
    assert res.status_code == 200, res.json
    return res.json


def test_upload_flashcards_grade_and_progress(client_factory):
    client = client_factory([
        reply(tool("save_flashcard", front="How is myopia corrected?", back="With a concave (minus) lens.",
                   topic="myopia", source_ids=["slide-1"])),
        reply(text("Saved.")),
        reply(tool("record_grade", card_id="card-1", verdict="incorrect", feedback="That lens is for hyperopia.")),
        reply(text("Graded.")),
    ])
    session = upload(client)
    assert session["sources"] == 2

    res = client.post(f"/study/sessions/{session['session_id']}/flashcards", json={"count": 1})
    assert res.status_code == 200
    card = res.json["flashcards"][0]
    assert card["sources"] == ["Slide 1"] and res.json["trace"][0]["tool"] == "save_flashcard"

    res = client.post(f"/study/sessions/{session['session_id']}/flashcards/card-1/grade", json={"answer": "plus lens"})
    assert res.json["grade"]["verdict"] == "incorrect"

    progress = client.get("/study/progress").json
    assert progress["weak_topics"][0]["topic"] == "myopia"


def test_quiz_hides_answer_until_answered(client_factory):
    client = client_factory([
        reply(tool("save_quiz_question", question="Which lens corrects hyperopia?",
                   choices=["Concave (minus) lens", "Convex (plus) lens", "Prism", "Pinhole"], answer_index=1,
                   explanation="Hyperopia is corrected with a convex (plus) lens.", topic="hyperopia",
                   source_ids=["slide-2"])),
        reply(text("Saved.")),
    ])
    sid = upload(client)["session_id"]
    q = client.post(f"/study/sessions/{sid}/quiz", json={"count": 1}).json["questions"][0]
    assert "answer_index" not in q and "explanation" not in q
    res = client.post(f"/study/sessions/{sid}/quiz/{q['id']}/answer", json={"choice": 1}).json
    assert res["correct"] is True and res["sources"] == ["Slide 2"]
    assert client.post(f"/study/sessions/{sid}/quiz/{q['id']}/answer", json={"choice": "x"}).status_code == 400


def test_rejects_wrong_file_type_and_unknown_session(client_factory):
    client = client_factory([])
    res = client.post("/study/sessions", data={"file": (io.BytesIO(b"hi"), "notes.txt")})
    assert res.status_code == 415
    assert client.post("/study/sessions/nope/flashcards", json={}).status_code == 404


def test_missing_api_key_gives_a_clear_503(client_factory):
    def no_credentials(kwargs):
        # What the real SDK raises at request time when it finds no credentials.
        raise TypeError("Could not resolve authentication method. Expected one of api_key, auth_token...")

    client = client_factory([no_credentials])
    sid = upload(client)["session_id"]
    res = client.post(f"/study/sessions/{sid}/flashcards", json={})
    assert res.status_code == 503 and "ANTHROPIC_API_KEY" in res.json["error"]


def test_study_page_is_served(client_factory):
    res = client_factory([]).get("/study/")
    assert res.status_code == 200 and b"Study mode" in res.data
