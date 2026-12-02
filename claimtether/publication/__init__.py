"""Build independently checkable review exports."""

from hashlib import sha256

from claimtether.manuscript import Span


def verify_citation(citation):
    passage = citation["passage"]
    span = Span(citation["start"], citation["end"], citation["quote"])
    return span.verified(passage) and sha256(passage.encode("utf-8")).hexdigest() == citation["passage_sha256"]


def export_review(workspace, review_id):
    review = workspace.get_review(review_id)
    claim = review["claim"]
    span = Span(claim["start"], claim["end"], claim["text"])
    if not span.verified(review["source"]):
        raise ValueError("claim no longer matches its manuscript")
    if not all(verify_citation(item["citation"]) for item in (*review["selected"], *review["run"]["candidates"])):
        raise ValueError("citation no longer matches its edition")
    return {"format": "claimtether.review.v1", **review}
