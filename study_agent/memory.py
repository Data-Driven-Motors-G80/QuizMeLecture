"""Long-term study memory: which topics the student keeps getting wrong.

Stored as a small JSON file on the machine running the app (under instance/,
which git ignores). It holds topic names and right/wrong counts only, never
lecture text or the student's answers.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

HISTORY_LIMIT = 200


def normalize_topic(topic: str) -> str:
    topic = re.sub(r"\s+", " ", topic.strip().lower())
    return topic[:80] or "general"


class StudyMemory:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("topics"), dict):
                    data.setdefault("history", [])
                    return data
            except (OSError, json.JSONDecodeError):
                pass  # A corrupt file should not crash a study session; start fresh.
        return {"topics": {}, "history": []}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self.path)  # atomic, so a crash never leaves half a file

    def record(self, topic: str, outcome: str) -> dict:
        """outcome is 'correct', 'partial' or 'incorrect'. Partial counts as half."""
        if outcome not in ("correct", "partial", "incorrect"):
            raise ValueError(f"unknown outcome {outcome!r}")
        key = normalize_topic(topic)
        score = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}[outcome]
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            stats = self._data["topics"].setdefault(key, {"attempts": 0, "score": 0.0})
            stats["attempts"] += 1
            stats["score"] += score
            stats["last_seen"] = now
            self._data["history"].append({"topic": key, "outcome": outcome, "at": now})
            del self._data["history"][:-HISTORY_LIMIT]
            self._save()
            return {"topic": key, **stats}

    @staticmethod
    def weakness(stats: dict) -> float:
        """Smoothed error rate, so one lucky answer does not make a topic look mastered.

        (score + 1) / (attempts + 2) is the add-one estimate of accuracy; a topic
        with no attempts sits at 0.5.
        """
        return 1 - (stats["score"] + 1) / (stats["attempts"] + 2)

    def weak_topics(self, limit: int = 5) -> list[dict]:
        with self._lock:
            rows = [
                {
                    "topic": topic,
                    "attempts": s["attempts"],
                    "accuracy": round(s["score"] / s["attempts"], 2) if s["attempts"] else None,
                    "weakness": round(self.weakness(s), 3),
                }
                for topic, s in self._data["topics"].items()
            ]
        rows.sort(key=lambda r: (r["weakness"], r["attempts"]), reverse=True)
        return rows[:limit]

    def summary(self) -> dict:
        with self._lock:
            attempts = sum(s["attempts"] for s in self._data["topics"].values())
            score = sum(s["score"] for s in self._data["topics"].values())
        return {
            "topics_seen": len(self._data["topics"]),
            "attempts": attempts,
            "accuracy": round(score / attempts, 2) if attempts else None,
        }
