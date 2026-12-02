"""Ground generated claims in the original manuscript."""

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import re


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    text: str

    def verified(self, source):
        return 0 <= self.start < self.end <= len(source) and source[self.start:self.end] == self.text


def sentence_spans(source):
    for match in re.finditer(r"[^。！？；!?;\n]+", source):
        chunk = match.group()
        start = match.start() + len(chunk) - len(chunk.lstrip())
        end = match.start() + len(chunk.rstrip())
        if start < end:
            yield Span(start, end, source[start:end])


def grounded_claims(source, spans):
    accepted = []
    end = 0
    for span in sorted(spans, key=lambda span: (span.start, span.end)):
        if span.start >= end and span.verified(source):
            accepted.append({"key": f"c{len(accepted) + 1}", **asdict(span), "scope": None})
            end = span.end
    return accepted


def reconcile_claims(source, claims, spans, next_key):
    """Align requested boundary spans with the existing claims.

    A span identical to an existing claim keeps that claim with its scope,
    run and review state; every other span becomes a fresh claim keyed from
    ``next_key`` whose text is the exact source slice, so merged spans cover
    any connective text between the former claims. Returns the new claim
    list and the advanced key counter.
    """
    if not isinstance(spans, list):
        raise ValueError("spans must be a list of boundary objects")
    requested = []
    for item in spans:
        if not isinstance(item, dict):
            raise ValueError("each span must be an object with start and end")
        start, end = item.get("start"), item.get("end")
        if type(start) is not int or type(end) is not int:
            raise ValueError("span boundaries must be integers")
        if not 0 <= start < end <= len(source):
            raise ValueError("span outside manuscript")
        requested.append((start, end))
    if not requested:
        raise ValueError("keep at least one claim")
    requested.sort()
    for (_, previous_end), (start, _) in zip(requested, requested[1:]):
        if start < previous_end:
            raise ValueError("overlapping spans")
    surviving = {(claim["start"], claim["end"]): claim for claim in claims}
    reconciled = []
    for start, end in requested:
        claim = surviving.get((start, end))
        if claim is None:
            claim = {"key": f"c{next_key}", "start": start, "end": end,
                     "text": source[start:end], "scope": None}
            next_key += 1
        reconciled.append(claim)
    return reconciled, next_key


DIMENSIONS = {"c": "temperature_delta", "f": "temperature_delta", "pp": "percentage_point",
              "ratio": "relative_change", "percent": "relative_change"}
FIELDS = ("population", "intervention", "comparator", "outcome", "method", "unit", "threshold")


def scope_from(data):
    scope = {}
    for field in FIELDS:
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"missing {field}")
        scope[field] = value.strip()
    if scope["unit"] not in DIMENSIONS:
        raise ValueError("unknown effect unit")
    try:
        value = Decimal(scope["threshold"])
        if not value.is_finite() or value.adjusted() > 12 or abs(value.as_tuple().exponent) > 12:
            raise ValueError("threshold must be a bounded finite number")
    except InvalidOperation as exc:
        raise ValueError("invalid threshold") from exc
    return scope
