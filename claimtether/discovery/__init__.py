"""Candidate retrieval and the local suggestion adapter contract."""

from dataclasses import dataclass
import re
from typing import Protocol, Sequence

from claimtether.manuscript import Span, sentence_spans


@dataclass(frozen=True)
class Suggestion:
    key: str
    start: int
    end: int
    quote: str


class TextAdapter(Protocol):
    def decompose(self, source: str) -> Sequence[Span]:
        ...

    def suggest(self, claim: dict, candidates: Sequence) -> Sequence[Suggestion]:
        ...


class LocalAdapter:
    def decompose(self, source):
        return list(sentence_spans(source))

    def suggest(self, claim, candidates):
        return [Suggestion(row.key, row.span.start, row.span.end, row.span.text)
                for row in candidates]


def _score(claim, row):
    scope = claim["scope"]
    query = set(re.findall(r"[a-z0-9_]+", claim["text"].lower()))
    terms = set(row.tags)
    matched = sum(bool(tag and tag in claim["text"].lower()) for tag in terms)
    if scope["outcome"] != row.outcome and not (query & terms or matched):
        return 0
    return matched + len(query & terms) + 3 * (scope["outcome"] == row.outcome) + sum(
        scope[field] == getattr(row, field) for field in ("population", "intervention", "comparator")
    )


def discover(claim, corpus, pins, adapter, limit=8):
    active = corpus.active_editions(pins)
    scored = []
    for row in corpus.observations.values():
        if active[row.study] != row.edition:
            continue
        score = _score(claim, row)
        if score:
            scored.append((score, row))
    ranked = tuple(row for _, row in sorted(scored, key=lambda item: (-item[0], item[1].key))[:limit])
    eligible = {row.key: row for row in ranked}
    accepted, rejected = [], []
    seen = set()
    for suggestion in adapter.suggest(claim, ranked):
        row = eligible.get(suggestion.key)
        if row is None:
            rejected.append({"key": suggestion.key, "reason": "outside_current_retrieval"})
            continue
        if row.span != Span(suggestion.start, suggestion.end, suggestion.quote):
            rejected.append({"key": suggestion.key, "reason": "unverified_quote"})
            continue
        if suggestion.key not in seen:
            accepted.append(row)
            seen.add(suggestion.key)
    return active, accepted, rejected
