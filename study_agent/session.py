"""One study session: a lecture, the cards and questions made from it, and the tools.

Every tool the model can call is a method here. The tools that save
something (a flashcard, a quiz question, a grade) check the model's work
before accepting it and answer with an error the model can act on.
That check, not the prompt, is what keeps citations honest.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from .documents import LectureIndex
from .memory import StudyMemory, normalize_topic

SUPPORT_THRESHOLD = 0.6  # share of an answer's content words that must appear in the cited pages
MAX_SNIPPET = 1200
MAX_SOURCE_TEXT = 6000


class ToolError(Exception):
    """A tool call the model should fix and retry. Sent back with is_error=True."""


@dataclass
class Flashcard:
    id: str
    front: str
    back: str
    topic: str
    source_ids: list[str]
    sources: list[str] = field(default_factory=list)  # "Page 3", for display


@dataclass
class QuizQuestion:
    id: str
    question: str
    choices: list[str]
    answer_index: int
    explanation: str
    topic: str
    source_ids: list[str]
    sources: list[str] = field(default_factory=list)

    def public(self) -> dict:
        """What the student sees before answering: no answer key."""
        data = asdict(self)
        data.pop("answer_index")
        data.pop("explanation")
        return data


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class StudySession:
    def __init__(self, index: LectureIndex, memory: StudyMemory):
        self.index = index
        self.memory = memory
        self.flashcards: dict[str, Flashcard] = {}
        self.questions: dict[str, QuizQuestion] = {}
        self.last_grade: dict | None = None

    # ----- shared checks -------------------------------------------------

    def _check_sources(self, source_ids: list[str]) -> list[str]:
        if not source_ids:
            raise ToolError("Cite at least one source_id, such as 'page-3' or 'slide-5'.")
        unknown = [s for s in source_ids if self.index.get(s) is None]
        if unknown:
            raise ToolError(
                f"Unknown source_id(s): {unknown}. Only ids from search_lecture results or "
                f"the lecture outline exist. Valid ids look like: "
                f"{[c.source_id for c in self.index.chunks[:3]]}."
            )
        return [self.index.get(s).source_id for s in source_ids]

    def _check_support(self, claim: str, source_ids: list[str], what: str) -> None:
        score, missing, conflicting = self.index.support(claim, source_ids)
        if conflicting:
            others = self.index.labels_containing(conflicting)
            raise ToolError(
                f"The {what} uses lecture terms that are not on the cited pages: {conflicting}. "
                f"They appear on {others[:5]}. Either the fact is mixed up with another page, or "
                f"you need to cite that page too. Check with read_source before saving again."
            )
        if score < SUPPORT_THRESHOLD:
            raise ToolError(
                f"The {what} is not supported by the cited pages (only {score:.0%} of its key "
                f"words appear there; missing: {missing[:12]}). Read the cited source with "
                f"read_source and use the lecture's own wording, cite the page that actually "
                f"says this, or drop the card if the lecture does not say it."
            )

    def _labels(self, source_ids: list[str]) -> list[str]:
        return [self.index.get(s).label for s in source_ids]

    # ----- tools ---------------------------------------------------------

    def search_lecture(self, query: str) -> dict:
        hits = self.index.search(query, k=4)
        if not hits:
            return {"results": [], "note": "No page matched. Try different words, or check the outline."}
        return {
            "results": [
                {
                    "source_id": chunk.source_id,
                    "label": chunk.label,
                    "score": round(score, 2),
                    "text": chunk.text[:MAX_SNIPPET],
                }
                for chunk, score in hits
            ]
        }

    def read_source(self, source_id: str) -> dict:
        chunk = self.index.get(source_id)
        if chunk is None:
            raise ToolError(f"No source with id {source_id!r}.")
        return {"source_id": chunk.source_id, "label": chunk.label, "text": chunk.text[:MAX_SOURCE_TEXT]}

    def save_flashcard(self, front: str, back: str, topic: str, source_ids: list[str]) -> dict:
        front, back = front.strip(), back.strip()
        if not front or not back:
            raise ToolError("Both front and back must be non-empty.")
        if len(front) > 250 or len(back) > 400:
            raise ToolError("Keep cards short: front under 250 characters, back under 400. Split it into two cards.")
        if any(_norm(c.front) == _norm(front) for c in self.flashcards.values()):
            raise ToolError("A card with this front already exists. Write a card on a different fact.")
        ids = self._check_sources(source_ids)
        self._check_support(back, ids, "back of the card")
        card = Flashcard(
            id=f"card-{len(self.flashcards) + 1}",
            front=front,
            back=back,
            topic=normalize_topic(topic),
            source_ids=ids,
            sources=self._labels(ids),
        )
        self.flashcards[card.id] = card
        return {"saved": card.id, "total_cards": len(self.flashcards)}

    def save_quiz_question(
        self,
        question: str,
        choices: list[str],
        answer_index: int,
        explanation: str,
        topic: str,
        source_ids: list[str],
    ) -> dict:
        question = question.strip()
        choices = [c.strip() for c in choices]
        if not question:
            raise ToolError("The question is empty.")
        if not 3 <= len(choices) <= 5:
            raise ToolError("Give 3 to 5 choices (4 is best).")
        if len({_norm(c) for c in choices}) != len(choices) or not all(choices):
            raise ToolError("Choices must be non-empty and all different.")
        if not 0 <= answer_index < len(choices):
            raise ToolError(f"answer_index must be between 0 and {len(choices) - 1}.")
        if any(_norm(q.question) == _norm(question) for q in self.questions.values()):
            raise ToolError("This question already exists. Ask about something else.")
        ids = self._check_sources(source_ids)
        self._check_support(choices[answer_index] + " " + explanation, ids, "correct answer and explanation")
        q = QuizQuestion(
            id=f"q-{len(self.questions) + 1}",
            question=question,
            choices=choices,
            answer_index=answer_index,
            explanation=explanation.strip(),
            topic=normalize_topic(topic),
            source_ids=ids,
            sources=self._labels(ids),
        )
        self.questions[q.id] = q
        return {"saved": q.id, "total_questions": len(self.questions)}

    def get_weak_topics(self) -> dict:
        return {"weak_topics": self.memory.weak_topics(limit=5), "summary": self.memory.summary()}

    def record_grade(self, card_id: str, verdict: str, feedback: str) -> dict:
        card = self.flashcards.get(card_id)
        if card is None:
            raise ToolError(f"No flashcard with id {card_id!r}.")
        if verdict not in ("correct", "partial", "incorrect"):
            raise ToolError("verdict must be 'correct', 'partial' or 'incorrect'.")
        if self.last_grade is not None and self.last_grade.get("card_id") == card_id:
            raise ToolError("This answer is already graded. Do not grade it twice.")
        stats = self.memory.record(card.topic, verdict)
        self.last_grade = {
            "card_id": card_id,
            "verdict": verdict,
            "feedback": feedback.strip(),
            "topic": card.topic,
            "sources": card.sources,
        }
        return {"recorded": verdict, "topic_attempts": stats["attempts"]}

    # ----- answers that need no model ------------------------------------

    def answer_question(self, question_id: str, choice_index: int) -> dict:
        """Multiple choice is graded by comparing indexes. No model call, so no cost and no mistakes."""
        q = self.questions.get(question_id)
        if q is None:
            raise KeyError(question_id)
        if not 0 <= choice_index < len(q.choices):
            raise ValueError("choice out of range")
        correct = choice_index == q.answer_index
        self.memory.record(q.topic, "correct" if correct else "incorrect")
        return {
            "correct": correct,
            "answer_index": q.answer_index,
            "explanation": q.explanation,
            "sources": q.sources,
        }

    # ----- dispatch ------------------------------------------------------

    def call_tool(self, name: str, args: dict) -> tuple[str, bool]:
        """Run a tool by name. Returns (JSON text, is_error)."""
        handler = TOOL_HANDLERS.get(name)
        if handler is None:
            return json.dumps({"error": f"Unknown tool {name!r}."}), True
        try:
            result = handler(self, **args)
        except ToolError as exc:
            return json.dumps({"error": str(exc)}), True
        except TypeError as exc:  # wrong or missing arguments
            return json.dumps({"error": f"Bad arguments for {name}: {exc}"}), True
        return json.dumps(result), False


TOOL_HANDLERS = {
    "search_lecture": StudySession.search_lecture,
    "read_source": StudySession.read_source,
    "save_flashcard": StudySession.save_flashcard,
    "save_quiz_question": StudySession.save_quiz_question,
    "get_weak_topics": StudySession.get_weak_topics,
    "record_grade": StudySession.record_grade,
}
