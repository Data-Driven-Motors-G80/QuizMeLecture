"""The agent loop: Claude picks tools, this file runs them and sends results back.

A hand-written loop (rather than the SDK's beta tool runner) so that each
task can (a) give the model only the tools it needs, (b) keep a trace of every
tool call for the UI and the evals, and (c) nudge the model when it stops
before the job is done.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

import anthropic

from . import prompts
from .session import StudySession
from .tools import GENERATION_TOOLS, GRADING_TOOLS

DEFAULT_MODEL = "claude-opus-5-5"
MAX_ITEMS = 15


class AgentError(RuntimeError):
    pass


class AgentNotConfigured(AgentError):
    """No usable credentials: ANTHROPIC_API_KEY unset, invalid, or without access."""


class AgentRefused(AgentError):
    """The model declined the request (stop_reason == 'refusal')."""


@dataclass
class ToolCall:
    name: str
    input: dict
    is_error: bool
    result: str


@dataclass
class AgentResult:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    turns: int = 0
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cache_read": 0})
    stopped_early: bool = False

    def trace(self) -> list[dict]:
        return [
            {"tool": c.name, "input": c.input, "error": c.is_error, "result": c.result[:300]}
            for c in self.tool_calls
        ]


def _block_type(block: Any) -> str:
    return block["type"] if isinstance(block, dict) else block.type


class StudyAgent:
    def __init__(
        self,
        client: Any = None,
        model: str | None = None,
        effort: str | None = None,
        max_turns: int = 24,
    ):
        if client is None:
            # Reads ANTHROPIC_API_KEY, or a profile saved by `ant auth login`.
            client = anthropic.Anthropic()
        self.client = client
        self.model = model or os.environ.get("QUIZME_MODEL", DEFAULT_MODEL)
        self.effort = effort or os.environ.get("QUIZME_EFFORT", "medium")
        self.max_turns = max_turns

    # ----- public tasks --------------------------------------------------

    def make_flashcards(self, session: StudySession, count: int = 8, focus: str | None = None) -> AgentResult:
        count = max(1, min(count, MAX_ITEMS))
        start = len(session.flashcards)
        task = prompts.FLASHCARDS_TASK.format(count=count, focus=self._focus(focus))
        return self._run(
            session, task, GENERATION_TOOLS,
            done=lambda: len(session.flashcards) - start >= count,
            progress=lambda: f"{len(session.flashcards) - start} of {count} flashcards are saved",
            allow_empty=focus not in (None, "", "weak"),
        )

    def make_quiz(self, session: StudySession, count: int = 5, focus: str | None = None) -> AgentResult:
        count = max(1, min(count, MAX_ITEMS))
        start = len(session.questions)
        task = prompts.QUIZ_TASK.format(count=count, focus=self._focus(focus))
        return self._run(
            session, task, GENERATION_TOOLS,
            done=lambda: len(session.questions) - start >= count,
            progress=lambda: f"{len(session.questions) - start} of {count} questions are saved",
            allow_empty=focus not in (None, "", "weak"),
        )

    def grade_flashcard(self, session: StudySession, card_id: str, answer: str) -> tuple[AgentResult, dict]:
        card = session.flashcards.get(card_id)
        if card is None:
            raise KeyError(card_id)
        session.last_grade = None
        task = prompts.GRADE_TASK.format(
            card_id=card.id,
            front=card.front,
            back=card.back,
            sources=", ".join(card.sources),
            source_ids=", ".join(card.source_ids),
            answer=answer.strip()[:2000] or "(no answer)",
        )
        result = self._run(
            session, task, GRADING_TOOLS,
            done=lambda: session.last_grade is not None,
            progress=lambda: "record_grade has not been called yet",
        )
        if session.last_grade is None:
            raise AgentError("The model finished without recording a grade.")
        return result, session.last_grade

    # ----- the loop ------------------------------------------------------

    @staticmethod
    def _focus(focus: str | None) -> str:
        if not focus:
            return ""
        if focus == "weak":
            return prompts.FOCUS_WEAK
        return prompts.FOCUS_TOPIC.format(topic=focus.strip()[:100])

    def _create(self, system: str, tools: list[dict], messages: list) -> Any:
        try:
            return self._send(system, tools, messages)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise AgentNotConfigured("The API key was rejected. Check ANTHROPIC_API_KEY.") from exc
        except anthropic.RateLimitError as exc:
            raise AgentError("The Claude API is rate limiting requests. Try again in a minute.") from exc
        except anthropic.APIStatusError as exc:
            raise AgentError(f"The Claude API returned an error ({exc.status_code}).") from exc
        except anthropic.APIConnectionError as exc:
            raise AgentError("Could not reach the Claude API.") from exc
        except TypeError as exc:
            # The SDK raises TypeError at request time when it finds no credentials at all.
            if "authentication" in str(exc).lower():
                raise AgentNotConfigured("No Claude API credentials. Set ANTHROPIC_API_KEY.") from exc
            raise

    def _send(self, system: str, tools: list[dict], messages: list) -> Any:
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            tools=tools,
            messages=messages,
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            # The system prompt (with the lecture outline) and tools are the same for every
            # request about one lecture, so cache them.
            cache_control={"type": "ephemeral"},
            # If a safety classifier declines (e.g. a clinical slide misread as harmful), let the
            # API retry on a fallback model instead of failing the whole request.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def _run(self, session, task, tools, done, progress, allow_empty=False, max_nudges=2) -> AgentResult:
        system = prompts.SYSTEM_PROMPT.format(title=session.index.title, outline=session.index.outline())
        messages: list = [{"role": "user", "content": task}]
        result = AgentResult(text="")
        nudges = 0

        while result.turns < self.max_turns:
            response = self._create(system, tools, messages)
            result.turns += 1
            self._add_usage(result, response)

            stop = response.stop_reason
            if stop == "refusal":
                raise AgentRefused("The model declined this request.")
            if stop == "max_tokens":
                raise AgentError("The model ran out of output tokens mid-reply.")

            messages.append({"role": "assistant", "content": response.content})
            text = "".join(b.text for b in response.content if _block_type(b) == "text").strip()
            if text:
                result.text = text

            if stop == "pause_turn":
                continue

            tool_uses = [b for b in response.content if _block_type(b) == "tool_use"]
            if tool_uses:
                tool_results = []
                for block in tool_uses:
                    args = block.input if isinstance(block.input, dict) else json.loads(block.input)
                    output, is_error = session.call_tool(block.name, args)
                    result.tool_calls.append(ToolCall(block.name, args, is_error, output))
                    tool_results.append(
                        {"type": "tool_result", "tool_use_id": block.id, "content": output, "is_error": is_error}
                    )
                # All results go back in one user message so the model keeps making parallel calls.
                messages.append({"role": "user", "content": tool_results})
                continue

            # The model ended its turn without calling a tool.
            if done() or allow_empty:
                return result
            if nudges >= max_nudges:
                result.stopped_early = True
                return result
            nudges += 1
            messages.append(
                {"role": "user", "content": f"Not finished: {progress()}. Please continue using the tools."}
            )

        result.stopped_early = not done()
        return result

    @staticmethod
    def _add_usage(result: AgentResult, response: Any) -> None:
        usage = getattr(response, "usage", None)
        if usage is None:
            return
        result.usage["input"] += getattr(usage, "input_tokens", 0) or 0
        result.usage["output"] += getattr(usage, "output_tokens", 0) or 0
        result.usage["cache_read"] += getattr(usage, "cache_read_input_tokens", 0) or 0
