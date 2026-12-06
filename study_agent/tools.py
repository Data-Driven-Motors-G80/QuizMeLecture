"""Tool definitions sent to Claude. Handlers live in session.py.

strict=True makes the API guarantee the arguments match the schema, so the
handlers only have to check meaning (is this page real, does it say this),
not shape.
"""

from __future__ import annotations


def _tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required if required is not None else list(properties),
            "additionalProperties": False,
        },
    }


_SOURCE_IDS = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Ids of the pages or slides that state this fact, e.g. ['page-3'].",
}
_TOPIC = {
    "type": "string",
    "description": "Short topic name, 1 to 4 words, e.g. 'myopia' or 'accommodation'. Reuse the same name for the same topic.",
}

SEARCH_LECTURE = _tool(
    "search_lecture",
    "Keyword search over the lecture. Returns up to 4 pages or slides with their source_id and text. "
    "Use specific terms from the lecture (e.g. 'hyperopia convex lens').",
    {"query": {"type": "string"}},
)

READ_SOURCE = _tool(
    "read_source",
    "Return the full text of one page or slide by source_id. Use it to check exact wording before citing.",
    {"source_id": {"type": "string"}},
)

SAVE_FLASHCARD = _tool(
    "save_flashcard",
    "Save one flashcard. The back must be something the cited pages actually state; the tool checks this "
    "and returns an error explaining what to fix. One fact per card.",
    {
        "front": {"type": "string", "description": "A question or prompt, under 250 characters."},
        "back": {"type": "string", "description": "The answer, under 400 characters, in the lecture's wording."},
        "topic": _TOPIC,
        "source_ids": _SOURCE_IDS,
    },
)

SAVE_QUIZ_QUESTION = _tool(
    "save_quiz_question",
    "Save one multiple-choice question with 4 choices and exactly one correct answer. The correct choice and "
    "the explanation must be supported by the cited pages; the tool checks this. Distractors should be "
    "plausible mistakes a student might make, not jokes.",
    {
        "question": {"type": "string"},
        "choices": {"type": "array", "items": {"type": "string"}},
        "answer_index": {"type": "integer", "description": "0-based index of the correct choice."},
        "explanation": {"type": "string", "description": "Why the answer is right, in one or two sentences."},
        "topic": _TOPIC,
        "source_ids": _SOURCE_IDS,
    },
)

GET_WEAK_TOPICS = _tool(
    "get_weak_topics",
    "Return the topics this student has answered worst so far, with attempts and accuracy.",
    {},
)

RECORD_GRADE = _tool(
    "record_grade",
    "Record the grade for the student's answer to a flashcard. Call exactly once per answer.",
    {
        "card_id": {"type": "string"},
        "verdict": {"type": "string", "enum": ["correct", "partial", "incorrect"]},
        "feedback": {
            "type": "string",
            "description": "One to three sentences to the student: what was right, what was missing or wrong.",
        },
    },
)

GENERATION_TOOLS = [SEARCH_LECTURE, READ_SOURCE, SAVE_FLASHCARD, SAVE_QUIZ_QUESTION, GET_WEAK_TOPICS]
GRADING_TOOLS = [READ_SOURCE, RECORD_GRADE]
