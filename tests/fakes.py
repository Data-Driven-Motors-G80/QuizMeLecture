"""A scripted stand-in for anthropic.Anthropic, so tests run offline and free."""

from __future__ import annotations

import itertools
from types import SimpleNamespace

from study_agent.documents import Chunk, LectureIndex

_ids = itertools.count(1)


def text(t: str):
    return SimpleNamespace(type="text", text=t)


def tool(name: str, **args):
    return SimpleNamespace(type="tool_use", id=f"toolu_{next(_ids)}", name=name, input=args)


def reply(*blocks, stop=None):
    if stop is None:
        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    usage = SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=80)
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=usage)


class FakeClient:
    """Returns the scripted replies in order and records every request."""

    def __init__(self, replies):
        self._replies = list(replies)
        self.requests: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        # Copy the message list: the agent keeps appending to the same list object.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        if not self._replies:
            raise AssertionError("FakeClient ran out of scripted replies")
        nxt = self._replies.pop(0)
        return nxt(kwargs) if callable(nxt) else nxt


LECTURE = LectureIndex(
    "refraction_basics.pdf",
    [
        Chunk("page-1", "Page 1", "Refractive Errors: Introduction\nLearning objectives and reading list."),
        Chunk(
            "page-2",
            "Page 2",
            "Myopia\nIn myopia, parallel light focuses in front of the retina. "
            "Distance vision is blurred. Myopia is corrected with a concave (minus) lens.",
        ),
        Chunk(
            "page-3",
            "Page 3",
            "Hyperopia\nIn hyperopia, parallel light focuses behind the retina when accommodation is relaxed. "
            "Hyperopia is corrected with a convex (plus) lens.",
        ),
        Chunk(
            "page-4",
            "Page 4",
            "Presbyopia\nPresbyopia is the age-related loss of accommodation as the crystalline lens stiffens. "
            "It usually becomes symptomatic in the early to mid 40s and is corrected with a plus reading addition.",
        ),
    ],
)
