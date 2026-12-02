"""Transactional review workspace and immutable review history."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from claimtether.assessment import result
from claimtether.discovery import discover
from claimtether.manuscript import grounded_claims, reconcile_claims, scope_from


class Missing(LookupError):
    pass


class Conflict(RuntimeError):
    pass


class Workspace:
    def __init__(self, path, corpus, adapter):
        self.path = Path(path)
        self.corpus = corpus
        self.adapter = adapter
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS manuscripts (
                    id TEXT PRIMARY KEY,
                    revision INTEGER NOT NULL,
                    body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    id TEXT PRIMARY KEY,
                    body TEXT NOT NULL
                );
            """)

    def connect(self):
        return sqlite3.connect(self.path)

    def create(self, source):
        if not isinstance(source, str) or not source.strip() or len(source) > 12000:
            raise ValueError("enter 1 to 12000 characters")
        claims = grounded_claims(source, self.adapter.decompose(source))
        if not claims:
            raise ValueError("no grounded claims")
        doc = {"id": uuid4().hex, "revision": 0, "source": source, "claims": claims,
               "next_key": len(claims) + 1}
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO manuscripts VALUES (?, ?, ?)", (doc["id"], 0, json.dumps(doc)))
        return doc

    def _record(self, table, key):
        sql = {
            "manuscripts": "SELECT body FROM manuscripts WHERE id=?",
            "reviews": "SELECT body FROM reviews WHERE id=?",
        }[table]
        with closing(self.connect()) as db:
            row = db.execute(sql, (key,)).fetchone()
        if row is None:
            raise Missing(f"unknown {table} id")
        return json.loads(row[0])

    def get(self, key):
        return self._record("manuscripts", key)

    def get_review(self, key):
        return self._record("reviews", key)

    def _claim_at(self, key, claim_key, expected):
        if type(expected) is not int or expected < 0:
            raise ValueError("revision must be a nonnegative integer")
        doc = self.get(key)
        if doc["revision"] != expected:
            raise Conflict("manuscript revision has changed")
        for claim in doc["claims"]:
            if claim["key"] == claim_key:
                return doc, claim
        raise Missing("unknown claim")

    def _save(self, doc, review=None):
        previous = doc["revision"]
        doc["revision"] += 1
        with closing(self.connect()) as db, db:
            changed = db.execute("UPDATE manuscripts SET revision=?, body=? WHERE id=? AND revision=?",
                                 (doc["revision"], json.dumps(doc), doc["id"], previous))
            if changed.rowcount != 1:
                raise Conflict("manuscript revision has changed")
            if review is not None:
                db.execute("INSERT INTO reviews VALUES (?, ?)", (review["id"], json.dumps(review)))
        return doc

    def adjust(self, key, expected, spans):
        if type(expected) is not int or expected < 0:
            raise ValueError("revision must be a nonnegative integer")
        doc = self.get(key)
        if doc["revision"] != expected:
            raise Conflict("manuscript revision has changed")
        seed = max([doc.get("next_key", 1),
                    *(int(claim["key"][1:]) + 1 for claim in doc["claims"]
                      if claim["key"].startswith("c") and claim["key"][1:].isdigit())])
        claims, next_key = reconcile_claims(doc["source"], doc["claims"], spans, seed)
        if [(claim["start"], claim["end"]) for claim in claims] == \
                [(claim["start"], claim["end"]) for claim in doc["claims"]]:
            return doc
        doc["claims"] = claims
        doc["next_key"] = next_key
        return self._save(doc)

    def configure(self, key, claim_key, expected, data):
        doc, claim = self._claim_at(key, claim_key, expected)
        scope = scope_from(data)
        if claim["scope"] != scope:
            claim["scope"] = scope
            claim.pop("run", None)
            claim.pop("review_id", None)
            return self._save(doc)
        return doc

    def check(self, key, claim_key, expected, pins):
        doc, claim = self._claim_at(key, claim_key, expected)
        if claim["scope"] is None:
            raise ValueError("configure claim scope first")
        if not isinstance(pins, dict) or any(not isinstance(v, str) for v in pins.values()):
            raise ValueError("pins must map study ids to edition ids")
        editions, observations, rejected = discover(claim, self.corpus, pins, self.adapter)
        run = result(claim["scope"], observations, rejected)
        claim["run"] = {"id": uuid4().hex, "editions": editions, **run}
        claim.pop("review_id", None)
        return self._save(doc)

    def decide(self, key, claim_key, expected, data):
        doc, claim = self._claim_at(key, claim_key, expected)
        run = claim.get("run")
        if run is None or data.get("run_id") != run["id"]:
            raise Conflict("review requires the current evidence run")
        verdict = data.get("verdict")
        if verdict not in ("supported", "refuted", "conflicting", "unsupported"):
            raise ValueError("unknown verdict")
        reason = data.get("reason")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 3000:
            raise ValueError("enter a review reason up to 3000 characters")
        keys = data.get("citations")
        if not isinstance(keys, list) or any(not isinstance(item, str) for item in keys):
            raise ValueError("citations must be a list of observation keys")
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate citation")
        by_key = {candidate["key"]: candidate for candidate in run["candidates"]}
        if any(item not in by_key for item in keys):
            raise ValueError("citation not present in current evidence run")
        selected = [by_key[item] for item in keys]
        present = {item["relation"] for item in selected}
        required = {"supported": {"support"}, "refuted": {"refute"},
                    "conflicting": {"support", "refute"}, "unsupported": set()}[verdict]
        if not required <= present:
            raise ValueError("selected citations do not justify verdict")
        if verdict != "unsupported" and verdict != run["recommendation"]:
            raise ValueError("verdict must account for conflicting or ineligible evidence")
        review = {
            "id": uuid4().hex, "manuscript_id": doc["id"], "source": doc["source"],
            "claim": {field: claim[field] for field in ("key", "start", "end", "text", "scope")},
            "run": run, "verdict": verdict, "reason": reason.strip(), "selected": selected,
        }
        claim["review_id"] = review["id"]
        self._save(doc, review)
        return {"manuscript": doc, "review_id": review["id"]}
