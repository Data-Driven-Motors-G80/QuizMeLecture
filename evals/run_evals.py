"""Run the study agent against a fixed synthetic lecture and score it.

Usage (needs ANTHROPIC_API_KEY; makes real, billed API calls):
    python -m evals.run_evals                 # everything
    python -m evals.run_evals --only grading  # just the grading cases
    python -m evals.run_evals --no-judge      # skip the model-graded faithfulness check

Three kinds of checks:
  1. Rule checks on generated cards and questions (count, page spread, no admin pages,
     stayed on the requested topic). Free and exact.
  2. Grading accuracy: the agent grades fixed student answers whose correct verdict is known.
  3. Faithfulness judge (optional): a separate model call reads each saved card next to
     the page it cites and says whether the page supports it. This catches cards that
     pass the word-overlap check but say something the page does not.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from study_agent.agent import DEFAULT_MODEL, StudyAgent
from study_agent.documents import LectureIndex
from study_agent.memory import StudyMemory
from study_agent.session import StudySession

HERE = Path(__file__).parent

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "supported": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["supported", "reason"],
    "additionalProperties": False,
}

JUDGE_PROMPT = """You are checking a study flashcard or quiz question against the lecture page it cites.

<source_page>
{source}
</source_page>

<item>
{item}
</item>

Answer supported=true only if the source page states the answer (and, for a quiz, makes exactly \
one choice correct). Wording may differ. If the item adds facts the page does not state, or the \
answer is wrong, answer false. Give a one-sentence reason."""


def load_cases() -> dict:
    return json.loads((HERE / "cases.json").read_text())


def load_index(cases: dict) -> LectureIndex:
    return LectureIndex.from_extracted(json.loads((HERE / cases["fixture"]).read_text()))


def new_session(index: LectureIndex, tmpdir: str, name: str) -> StudySession:
    return StudySession(index, StudyMemory(Path(tmpdir) / f"{name}.json"))


def judge(client, index: LectureIndex, item_text: str, source_ids: list[str], model: str) -> dict:
    source = "\n\n".join(f"[{sid}] {index.get(sid).text}" for sid in source_ids)
    response = client.messages.create(
        model=model,
        max_tokens=2000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}},
        messages=[{"role": "user", "content": JUDGE_PROMPT.format(source=source, item=item_text)}],
    )
    if response.stop_reason == "refusal":
        return {"supported": False, "reason": "judge refused"}
    return json.loads(next(b.text for b in response.content if b.type == "text"))


def run_generation(case, index, cases, agent, client, use_judge, tmpdir) -> dict:
    session = new_session(index, tmpdir, case["id"])
    for topic, outcome in case.get("seed_memory", []):
        session.memory.record(topic, outcome)

    started = time.time()
    if case["task"] == "flashcards":
        result = agent.make_flashcards(session, case["count"], case.get("focus"))
        items = list(session.flashcards.values())
        texts = [f"Front: {c.front}\nBack: {c.back}" for c in items]
    else:
        result = agent.make_quiz(session, case["count"], case.get("focus"))
        items = list(session.questions.values())
        texts = [
            f"Question: {q.question}\nChoices: {q.choices}\nMarked correct: {q.choices[q.answer_index]}\n"
            f"Explanation: {q.explanation}"
            for q in items
        ]
    elapsed = time.time() - started

    pages = Counter(sid for item in items for sid in item.source_ids)
    expect = case["expect"]
    checks = {}
    if "min_saved" in expect:
        checks["enough_saved"] = len(items) >= expect["min_saved"]
    if "max_saved" in expect:
        checks["saved_nothing_off_lecture"] = len(items) <= expect["max_saved"]
    if "min_distinct_pages" in expect:
        checks["spread_across_pages"] = len(pages) >= expect["min_distinct_pages"]
    if "allowed_pages" in expect:
        checks["stayed_on_topic"] = all(p in expect["allowed_pages"] for p in pages)
    if "most_on_pages" in expect and items:
        on_target = sum(1 for it in items if set(it.source_ids) & set(expect["most_on_pages"]))
        checks["focused_on_weak_topics"] = on_target / len(items) > 0.5
    checks["no_admin_pages"] = not (set(pages) & set(cases["admin_pages"]))

    judged = []
    if use_judge:
        for item, text in zip(items, texts, strict=True):
            verdict = judge(client, index, text, item.source_ids, agent.model)
            judged.append({"id": item.id, **verdict})
        if judged:
            checks["judge_all_supported"] = all(j["supported"] for j in judged)

    return {
        "id": case["id"],
        "passed": all(checks.values()),
        "checks": checks,
        "saved": len(items),
        "pages": dict(pages),
        "tool_errors": sum(c.is_error for c in result.tool_calls),
        "tool_calls": len(result.tool_calls),
        "turns": result.turns,
        "stopped_early": result.stopped_early,
        "usage": result.usage,
        "seconds": round(elapsed, 1),
        "judge": judged,
        "items": texts,
    }


def run_grading(cases, index, agent, tmpdir) -> list[dict]:
    rows = []
    spec = cases["grading"]
    for case in spec["cases"]:
        session = new_session(index, tmpdir, case["id"])
        card = spec["cards"][case["card"]]
        session.save_flashcard(**card)
        try:
            result, grade = agent.grade_flashcard(session, "card-1", case["answer"])
            verdict, feedback, usage = grade["verdict"], grade["feedback"], result.usage
        except Exception as exc:  # record the failure and keep going
            verdict, feedback, usage = "error", str(exc), {}
        rows.append(
            {
                "id": case["id"],
                "answer": case["answer"],
                "accept": case["accept"],
                "verdict": verdict,
                "passed": verdict in case["accept"],
                "feedback": feedback,
                "usage": usage,
            }
        )
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", choices=["generation", "grading"])
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--model", default=None, help=f"default: {DEFAULT_MODEL} or QUIZME_MODEL")
    parser.add_argument("--effort", default=None, help="default: medium or QUIZME_EFFORT")
    args = parser.parse_args(argv)

    import anthropic

    client = anthropic.Anthropic()
    agent = StudyAgent(client=client, model=args.model, effort=args.effort)
    cases = load_cases()
    index = load_index(cases)
    report = {"model": agent.model, "effort": agent.effort, "generation": [], "grading": []}

    with tempfile.TemporaryDirectory() as tmpdir:
        if args.only in (None, "generation"):
            for case in cases["generation"]:
                row = run_generation(case, index, cases, agent, client, not args.no_judge, tmpdir)
                report["generation"].append(row)
                print(f"[{'PASS' if row['passed'] else 'FAIL'}] {row['id']}: {row['checks']} "
                      f"(saved {row['saved']}, tool errors {row['tool_errors']}, {row['seconds']}s)")
        if args.only in (None, "grading"):
            report["grading"] = run_grading(cases, index, agent, tmpdir)
            for row in report["grading"]:
                print(f"[{'PASS' if row['passed'] else 'FAIL'}] {row['id']}: {row['answer']!r} -> "
                      f"{row['verdict']} (accept {row['accept']})")

    gen_pass = sum(r["passed"] for r in report["generation"])
    grade_pass = sum(r["passed"] for r in report["grading"])
    usage = Counter()
    for row in report["generation"] + report["grading"]:
        usage.update(row.get("usage") or {})
    report["summary"] = {
        "generation": f"{gen_pass}/{len(report['generation'])}",
        "grading": f"{grade_pass}/{len(report['grading'])}",
        "tokens": dict(usage),
    }
    print("\nSummary:", json.dumps(report["summary"]))

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"run-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(report, indent=2))
    print(f"Full report: {out}")
    return 0 if gen_pass == len(report["generation"]) and grade_pass == len(report["grading"]) else 1


if __name__ == "__main__":
    sys.exit(main())
