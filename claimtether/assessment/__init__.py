"""Deterministic eligibility and effect calculations."""

from decimal import Decimal

from claimtether.manuscript import DIMENSIONS


def canonical(value, unit):
    number = Decimal(value)
    if unit == "f":
        return number * 5, "temperature_delta"
    if unit == "c":
        return number * 9, "temperature_delta"
    if unit == "ratio":
        return number * 100, "relative_change"
    return number, DIMENSIONS[unit]


def evaluate(scope, row):
    reasons = [f"{field}_mismatch"
               for field in ("population", "intervention", "comparator", "outcome", "method")
               if scope[field] != getattr(row, field)]
    effect, dimension = canonical(row.effect, row.unit)
    threshold, expected = canonical(scope["threshold"], scope["unit"])
    if dimension != expected:
        reasons.append("dimension_mismatch")
    relation = "context" if reasons else "support" if effect >= threshold else "refute"
    return {"key": row.key, "relation": relation, "reasons": reasons, "citation": row.citation()}


def result(scope, observations, rejected):
    candidates = [evaluate(scope, row) for row in observations]
    relations = {candidate["relation"] for candidate in candidates}
    if {"support", "refute"} <= relations:
        recommendation = "conflicting"
    elif "support" in relations:
        recommendation = "supported"
    elif "refute" in relations:
        recommendation = "refuted"
    else:
        recommendation = "unsupported"
    return {"recommendation": recommendation, "candidates": candidates, "rejected": rejected,
            "abstention": "no_eligible_evidence" if recommendation == "unsupported" else None}
