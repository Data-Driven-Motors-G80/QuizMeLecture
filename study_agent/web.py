"""Flask routes for the study agent, mounted under /study.

Sessions live in memory on the server and the uploaded file is deleted as soon
as its text is extracted, the same as the original /upload route. Only topic
scores are written to disk (see memory.py).
"""

from __future__ import annotations

import os
import tempfile
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file
from werkzeug.utils import secure_filename

from .agent import AgentError, AgentNotConfigured, AgentRefused, StudyAgent
from .documents import LectureIndex
from .memory import StudyMemory
from .session import StudySession

bp = Blueprint("study", __name__, url_prefix="/study")

MAX_SESSIONS = 20
_sessions: "OrderedDict[str, StudySession]" = OrderedDict()
_lock = threading.Lock()
_agent: StudyAgent | None = None
_memory: StudyMemory | None = None


def get_memory() -> StudyMemory:
    global _memory
    if _memory is None:
        path = current_app.config.get("STUDY_MEMORY_PATH") or os.path.join(
            current_app.instance_path, "study_memory.json"
        )
        _memory = StudyMemory(path)
    return _memory


def get_agent() -> StudyAgent:
    global _agent
    if _agent is None:
        _agent = current_app.config.get("STUDY_AGENT") or StudyAgent()
    return _agent


def reset_state() -> None:
    """For tests."""
    global _agent, _memory
    with _lock:
        _sessions.clear()
    _agent = None
    _memory = None


def _session_or_404(session_id: str) -> StudySession | None:
    with _lock:
        session = _sessions.get(session_id)
        if session is not None:
            _sessions.move_to_end(session_id)
        return session


def _not_configured(exc: Exception):
    current_app.logger.warning("Study agent unavailable: %s", exc)
    return jsonify({"success": False, "error": "The study agent is not configured. Set ANTHROPIC_API_KEY and restart."}), 503


def _agent_or_error():
    try:
        return get_agent(), None
    except Exception as exc:
        return None, _not_configured(exc)


def _extract(path: str, filename: str) -> dict:
    from lecture_scraper import LectureScraper  # the project's existing extractor

    scraper = LectureScraper(output_dir=tempfile.gettempdir())
    if filename.lower().endswith(".pdf"):
        return scraper.extract_from_pdf(path)
    return scraper.extract_from_powerpoint(path)


@bp.get("/")
def study_page():
    return send_file(Path(current_app.root_path) / "templates" / "study.html")


@bp.post("/sessions")
def create_session():
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"success": False, "error": "No file uploaded."}), 400
    filename = secure_filename(file.filename)
    if not filename.lower().endswith((".pdf", ".pptx")):
        return jsonify({"success": False, "error": "Upload a .pdf or .pptx file."}), 415

    fd, path = tempfile.mkstemp(suffix=Path(filename).suffix)
    os.close(fd)
    try:
        file.save(path)
        content = _extract(path, filename)
    finally:
        os.remove(path)
    if "error" in content:
        return jsonify({"success": False, "error": "Could not read that file."}), 422

    content["file_name"] = filename
    index = LectureIndex.from_extracted(content)
    if len(index) == 0:
        return jsonify({"success": False, "error": "No text found. Scanned slides need OCR, which is not supported yet."}), 422

    session_id = uuid.uuid4().hex
    with _lock:
        _sessions[session_id] = StudySession(index, get_memory())
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
    return jsonify({"success": True, "session_id": session_id, "title": index.title, "sources": len(index)})


def _count(default: int) -> int:
    try:
        return int((request.get_json(silent=True) or {}).get("count", default))
    except (TypeError, ValueError):
        return default


def _run_generation(session_id: str, kind: str):
    session = _session_or_404(session_id)
    if session is None:
        return jsonify({"success": False, "error": "Session not found. Upload the lecture again."}), 404
    agent, error = _agent_or_error()
    if error:
        return error
    focus = (request.get_json(silent=True) or {}).get("focus") or None
    try:
        if kind == "flashcards":
            before = set(session.flashcards)
            result = agent.make_flashcards(session, _count(8), focus)
            items = [vars(c) for cid, c in session.flashcards.items() if cid not in before]
        else:
            before = set(session.questions)
            result = agent.make_quiz(session, _count(5), focus)
            items = [q.public() for qid, q in session.questions.items() if qid not in before]
    except AgentNotConfigured as exc:
        return _not_configured(exc)
    except AgentRefused:
        return jsonify({"success": False, "error": "The model declined this lecture. Try another file."}), 422
    except AgentError as exc:
        return jsonify({"success": False, "error": str(exc)}), 502
    return jsonify(
        {
            "success": True,
            kind: items,
            "message": result.text,
            "stopped_early": result.stopped_early,
            "trace": result.trace(),
            "usage": result.usage,
        }
    )


@bp.post("/sessions/<session_id>/flashcards")
def make_flashcards(session_id):
    return _run_generation(session_id, "flashcards")


@bp.post("/sessions/<session_id>/quiz")
def make_quiz(session_id):
    return _run_generation(session_id, "questions")


@bp.post("/sessions/<session_id>/flashcards/<card_id>/grade")
def grade_flashcard(session_id, card_id):
    session = _session_or_404(session_id)
    if session is None or card_id not in session.flashcards:
        return jsonify({"success": False, "error": "Card not found."}), 404
    answer = str((request.get_json(silent=True) or {}).get("answer", "")).strip()
    if not answer:
        return jsonify({"success": False, "error": "Type an answer first."}), 400
    agent, error = _agent_or_error()
    if error:
        return error
    try:
        result, grade = agent.grade_flashcard(session, card_id, answer)
    except AgentNotConfigured as exc:
        return _not_configured(exc)
    except AgentError as exc:
        return jsonify({"success": False, "error": str(exc)}), 502
    return jsonify({"success": True, "grade": grade, "trace": result.trace(), "usage": result.usage})


@bp.post("/sessions/<session_id>/quiz/<question_id>/answer")
def answer_question(session_id, question_id):
    session = _session_or_404(session_id)
    if session is None or question_id not in session.questions:
        return jsonify({"success": False, "error": "Question not found."}), 404
    try:
        choice = int((request.get_json(silent=True) or {})["choice"])
        outcome = session.answer_question(question_id, choice)
    except (KeyError, TypeError, ValueError):
        return jsonify({"success": False, "error": "Send a valid choice index."}), 400
    return jsonify({"success": True, **outcome})


@bp.get("/progress")
def progress():
    memory = get_memory()
    return jsonify({"success": True, "weak_topics": memory.weak_topics(limit=8), "summary": memory.summary()})
