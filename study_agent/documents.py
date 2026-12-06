"""Lecture chunks, keyword search, and the citation check.

A lecture is split into one chunk per PDF page or PowerPoint slide, so every
citation maps to something the student can open: "Page 4" or "Slide 12".
Search is a small BM25 implementation with no extra dependencies. Lectures are
short (tens of pages), so this is fast enough and keeps the project easy to run.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

STOPWORDS = frozenset(
    """a an and are as at be been but by can could did do does for from had has have
    how i if in into is it its may might more most no not of on or our so some such
    than that the their them then there these they this those through to too under up
    use used uses using very was we were what when where which while who why will with
    would you your also each other only same both between about after before over
    eg ie vs""".split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")


def _stem(token: str) -> str:
    """Very light stemming so 'lenses' matches 'lens' and 'rays' matches 'ray'."""
    for suffix in ("ies", "es", "s"):
        if len(token) > 3 and token.endswith(suffix):
            if suffix == "ies":
                return token[:-3] + "y"
            if suffix == "es" and token[-3] in "sxz":
                return token[:-2]
            if suffix == "s" and not token.endswith(("ss", "us", "is", "ns")):
                return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    """Lowercase content words, stemmed lightly. Numbers such as 20 or 1.50 are kept."""
    tokens = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if raw in STOPWORDS:
            continue
        if len(raw) < 2 and not raw.isdigit():
            continue
        tokens.append(_stem(raw))
    return tokens


@dataclass(frozen=True)
class Chunk:
    source_id: str  # "page-3" or "slide-5": what the model cites
    label: str  # "Page 3" or "Slide 5": what the student sees
    text: str

    @property
    def heading(self) -> str:
        for line in self.text.splitlines():
            line = line.strip()
            if line:
                return line[:120]
        return "(no text)"


class LectureIndex:
    """One lecture, split into page or slide chunks, with BM25 search."""

    def __init__(self, title: str, chunks: list[Chunk]):
        self.title = title
        self.chunks = [c for c in chunks if c.text.strip()]
        self._by_id = {c.source_id: c for c in self.chunks}
        self._tokens = {c.source_id: tokenize(c.text) for c in self.chunks}
        self._token_sets = {sid: set(toks) for sid, toks in self._tokens.items()}
        self._df: Counter[str] = Counter()
        for toks in self._token_sets.values():
            self._df.update(toks)
        total = sum(len(t) for t in self._tokens.values())
        self._avg_len = total / len(self.chunks) if self.chunks else 0.0

    # ----- construction -------------------------------------------------

    @classmethod
    def from_extracted(cls, content: dict) -> "LectureIndex":
        """Build from the dict that LectureScraper.extract_from_pdf / _powerpoint returns."""
        title = content.get("file_name") or "Lecture"
        chunks: list[Chunk] = []
        for page in content.get("pages", []) or []:
            n = page.get("page_number")
            text = page.get("combined") or page.get("text") or ""
            chunks.append(Chunk(f"page-{n}", f"Page {n}", text))
        for slide in content.get("slides", []) or []:
            n = slide.get("slide_number")
            parts = [slide.get("text") or ""]
            if slide.get("notes"):
                parts.append("Speaker notes: " + slide["notes"])
            chunks.append(Chunk(f"slide-{n}", f"Slide {n}", "\n".join(parts)))
        return cls(title, chunks)

    # ----- lookup -------------------------------------------------------

    def __len__(self) -> int:
        return len(self.chunks)

    def get(self, source_id: str) -> Chunk | None:
        return self._by_id.get(source_id.strip().lower())

    def outline(self, max_heading: int = 90) -> str:
        """One line per page or slide, so the model knows what exists before it searches."""
        return "\n".join(f"{c.source_id}: {c.heading[:max_heading]}" for c in self.chunks)

    def search(self, query: str, k: int = 4) -> list[tuple[Chunk, float]]:
        q_terms = tokenize(query)
        if not q_terms or not self.chunks:
            return []
        n_docs = len(self.chunks)
        k1, b = 1.5, 0.75
        scored = []
        for chunk in self.chunks:
            toks = self._tokens[chunk.source_id]
            tf = Counter(toks)
            score = 0.0
            for term in set(q_terms):
                if term not in tf:
                    continue
                df = self._df[term]
                idf = math.log(1 + (n_docs - df + 0.5) / (df + 0.5))
                freq = tf[term]
                denom = freq + k1 * (1 - b + b * len(toks) / (self._avg_len or 1))
                score += idf * freq * (k1 + 1) / denom
            if score > 0:
                scored.append((chunk, score))
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:k]

    # ----- citation check -----------------------------------------------

    def support(self, claim: str, source_ids: list[str]) -> tuple[float, list[str], list[str]]:
        """How well the cited pages back up a claim.

        Returns (coverage, missing, conflicting):
          coverage    share of the claim's content words found on the cited pages
          missing     words not found there
          conflicting the missing words that are distinctive terms from *other* pages
                      of this lecture (used on fewer than half the pages)

        Coverage alone missed swapped facts: "Myopia is corrected with a convex (plus)
        lens" citing the myopia page still scored 0.6, because only "convex" and "plus"
        were missing. Those two words are lecture terms from the hyperopia page, which
        is exactly the signal of a mixed-up fact or a wrong citation. Words the lecture
        never uses ("blurry", "eyeball") are ordinary paraphrase and only lower coverage.
        """
        words = set(tokenize(claim))
        if not words:
            return 0.0, [], []
        cited: set[str] = set()
        for sid in source_ids:
            chunk = self.get(sid)
            if chunk is not None:
                cited |= self._token_sets[chunk.source_id]
        missing = sorted(w for w in words if w not in cited)
        distinctive_limit = max(2, (len(self.chunks) + 1) // 2)
        conflicting = [w for w in missing if 0 < self._df[w] < distinctive_limit]
        return 1 - len(missing) / len(words), missing, conflicting

    def labels_containing(self, words: list[str]) -> list[str]:
        """Labels of the pages or slides that use any of these (already tokenized) words."""
        wanted = set(words)
        return [c.label for c in self.chunks if self._token_sets[c.source_id] & wanted]
