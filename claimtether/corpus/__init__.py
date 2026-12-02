"""Published study editions and anchored observations."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from claimtether.manuscript import Span


@dataclass(frozen=True)
class Observation:
    key: str
    study: str
    edition: str
    title: str
    issued: str
    passage: str
    span: Span
    tags: tuple
    population: str
    intervention: str
    comparator: str
    outcome: str
    method: str
    unit: str
    effect: str

    def citation(self):
        return {
            "key": self.key, "study": self.study, "edition": self.edition,
            "title": self.title, "issued": self.issued, "start": self.span.start,
            "end": self.span.end, "quote": self.span.text, "passage": self.passage,
            "passage_sha256": sha256(self.passage.encode("utf-8")).hexdigest(),
            "population": self.population, "intervention": self.intervention,
            "comparator": self.comparator, "outcome": self.outcome, "method": self.method,
            "unit": self.unit, "effect": self.effect,
        }


class Corpus:
    def __init__(self, studies):
        self.studies = {}
        self.observations = {}
        for study in studies:
            study_id = study["id"]
            if study_id in self.studies:
                raise ValueError(f"duplicate study {study_id}")
            editions = self.studies[study_id] = {}
            for edition in study["editions"]:
                edition_id = edition["id"]
                if edition_id in editions:
                    raise ValueError(f"duplicate edition {study_id}/{edition_id}")
                editions[edition_id] = edition["issued"]
                for row in edition["observations"]:
                    self._add_observation(study_id, edition, row)

    def _add_observation(self, study, edition, row):
        key = f"{study}/{edition['id']}/{row['id']}"
        if key in self.observations:
            raise ValueError(f"duplicate observation {key}")
        span = Span(row["start"], row["end"], row["quote"])
        if not span.verified(row["passage"]):
            raise ValueError(f"invalid quotation {key}")
        self.observations[key] = Observation(
            key, study, edition["id"], edition["title"], edition["issued"], row["passage"],
            span, tuple(row["tags"]), row["population"], row["intervention"], row["comparator"],
            row["outcome"], row["method"], row["unit"], row["effect"],
        )

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8"))["studies"])

    def active_editions(self, pins):
        if any(study not in self.studies or edition not in self.studies[study]
               for study, edition in pins.items()):
            raise ValueError("unknown study edition")
        return {
            study: pins.get(study, max(editions, key=lambda edition: (editions[edition], edition)))
            for study, editions in self.studies.items()
        }

    def catalog(self):
        return {study: sorted(editions, key=lambda edition: (editions[edition], edition))
                for study, editions in self.studies.items()}
