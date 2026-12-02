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
