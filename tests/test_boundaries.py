import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from claimtether.corpus import Corpus
from claimtether.discovery import LocalAdapter
from claimtether.manuscript import Span
from claimtether.publication import export_review
from claimtether.review import Conflict, Missing, Workspace
from claimtether.web import handler_for


SOURCE = "成人步道的遮阴使午间路表至少降温 2°C。学校步道的遮阴使午间路表至少降温 2°C。"
LONG = "成人步道的遮阴使午间路表至少降温 2°C，而学校步道的遮阴使午间路表至少降温 2°C。"
SCOPE = {"population": "adult", "intervention": "canopy", "comparator": "open",
         "outcome": "surface-cooling", "method": "paired-field", "unit": "c", "threshold": "2"}


class Boundaries(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "review.sqlite3"
        fixture = Path(__file__).resolve().parents[1] / "fixtures" / "studies.json"
        self.workspace = Workspace(self.db, Corpus.load(fixture), LocalAdapter())

    def reviewed(self, source, claim_key="c1"):
        doc = self.workspace.create(source)
        doc = self.workspace.configure(doc["id"], claim_key, doc["revision"], SCOPE)
        doc = self.workspace.check(doc["id"], claim_key, doc["revision"], {})
        run = doc["claims"][0]["run"]
        return self.workspace.decide(doc["id"], claim_key, doc["revision"], {
            "verdict": "refuted", "citations": ["stonewalk/journal/adult"],
            "run_id": run["id"], "reason": "核对了效应及适用人群",
        })

    def test_split_reviewed_claim_waits_for_fresh_reviews(self):
        saved = self.reviewed(LONG)
        doc = saved["manuscript"]
        self.assertEqual(1, len(doc["claims"]))
        old = doc["claims"][0]
        comma = LONG.index("，")
        spans = [{"start": 0, "end": comma}, {"start": comma + 1, "end": len(LONG) - 1}]
        adjusted = self.workspace.adjust(doc["id"], doc["revision"], spans)
        self.assertEqual(doc["revision"] + 1, adjusted["revision"])
        self.assertEqual(2, len(adjusted["claims"]))
        keys = set()
        for claim, (start, end) in zip(adjusted["claims"], [(0, comma), (comma + 1, len(LONG) - 1)]):
            self.assertEqual((start, end), (claim["start"], claim["end"]))
            self.assertEqual(LONG[start:end], claim["text"])
            self.assertIsNone(claim["scope"])
            self.assertNotIn("run", claim)
            self.assertNotIn("review_id", claim)
            keys.add(claim["key"])
        self.assertEqual(2, len(keys))
        self.assertNotIn(old["key"], keys)
        exported = export_review(self.workspace, saved["review_id"])
        self.assertEqual("refuted", exported["verdict"])
        self.assertEqual((old["start"], old["end"], old["text"]),
                         (exported["claim"]["start"], exported["claim"]["end"], exported["claim"]["text"]))
        reopened = Workspace(self.db, self.workspace.corpus, LocalAdapter())
        self.assertEqual(exported, export_review(reopened, saved["review_id"]))

    def test_merge_adjacent_claims_keeps_connective_and_boundaries(self):
        saved = self.reviewed(SOURCE)
        doc = saved["manuscript"]
        first, second = doc["claims"]
        old_export = export_review(self.workspace, saved["review_id"])
        merged = self.workspace.adjust(doc["id"], doc["revision"],
                                       [{"start": first["start"], "end": second["end"]}])
        self.assertEqual(1, len(merged["claims"]))
        claim = merged["claims"][0]
        self.assertEqual(SOURCE[first["start"]:second["end"]], claim["text"])
        self.assertIn("。", claim["text"])
        self.assertTrue(Span(claim["start"], claim["end"], claim["text"]).verified(SOURCE))
        self.assertIsNone(claim["scope"])
        self.assertNotIn("review_id", claim)
        self.assertEqual(old_export, export_review(self.workspace, saved["review_id"]))
        self.assertEqual((first["start"], first["end"]),
                         (old_export["claim"]["start"], old_export["claim"]["end"]))
        doc = self.workspace.configure(doc["id"], claim["key"], merged["revision"], SCOPE)
        doc = self.workspace.check(doc["id"], claim["key"], doc["revision"], {})
        run = doc["claims"][0]["run"]
        reviewed = self.workspace.decide(doc["id"], claim["key"], doc["revision"], {
            "verdict": "refuted", "citations": ["stonewalk/journal/adult"],
            "run_id": run["id"], "reason": "合并后重新核对",
        })
        new_export = export_review(self.workspace, reviewed["review_id"])
        self.assertEqual((first["start"], second["end"]),
                         (new_export["claim"]["start"], new_export["claim"]["end"]))
        self.assertEqual(SOURCE[first["start"]:second["end"]], new_export["claim"]["text"])
        self.assertNotEqual((old_export["claim"]["start"], old_export["claim"]["end"]),
                            (new_export["claim"]["start"], new_export["claim"]["end"]))

    def test_stale_tab_conflicts_after_boundary_adjust(self):
        doc = self.workspace.create(SOURCE)
        first, second = doc["claims"]
        doc = self.workspace.configure(doc["id"], "c1", doc["revision"], SCOPE)
        checked = self.workspace.check(doc["id"], "c1", doc["revision"], {})
        run_id = checked["claims"][0]["run"]["id"]
        merged = self.workspace.adjust(doc["id"], checked["revision"],
                                       [{"start": first["start"], "end": second["end"]}])
        stale = {"verdict": "refuted", "citations": ["stonewalk/journal/adult"],
                 "run_id": run_id, "reason": "旧标签页提交"}
        with self.assertRaises(Conflict):
            self.workspace.decide(doc["id"], "c1", checked["revision"], stale)
        with self.assertRaises(Conflict):
            self.workspace.check(doc["id"], "c1", checked["revision"], {})
        with self.assertRaises(Conflict):
            self.workspace.adjust(doc["id"], checked["revision"],
                                  [{"start": first["start"], "end": first["end"]}])
        with self.assertRaises(Missing):
            self.workspace.decide(doc["id"], "c1", merged["revision"], stale)
        self.assertEqual(merged, self.workspace.get(doc["id"]))

    def test_untouched_claim_survives_split_of_neighbor(self):
        saved = self.reviewed(SOURCE)
        doc = saved["manuscript"]
        first, second = doc["claims"]
        middle = second["start"] + 3
        adjusted = self.workspace.adjust(doc["id"], doc["revision"], [
            {"start": first["start"], "end": first["end"]},
            {"start": second["start"], "end": middle},
            {"start": middle, "end": second["end"]},
        ])
        kept, *fresh = adjusted["claims"]
        self.assertEqual("c1", kept["key"])
        self.assertEqual(SCOPE, kept["scope"])
        self.assertEqual(first["run"], kept["run"])
        self.assertEqual(saved["review_id"], kept["review_id"])
        self.assertEqual(2, len(fresh))
        for claim in fresh:
            self.assertIsNone(claim["scope"])
            self.assertNotIn("run", claim)
            self.assertNotIn("review_id", claim)
            self.assertEqual(SOURCE[claim["start"]:claim["end"]], claim["text"])
        self.assertEqual({second["start"], middle}, {claim["start"] for claim in fresh})

    def test_adjust_validation(self):
        doc = self.workspace.create(SOURCE)
        revision = doc["revision"]
        bad = [
            [{"start": 0, "end": 5}, {"start": 4, "end": 9}],
            [{"start": 5, "end": 5}],
            [{"start": -1, "end": 5}],
            [{"start": 0, "end": len(SOURCE) + 1}],
            [{"start": True, "end": 5}],
            [{"start": "0", "end": 5}],
            [[0, 5]],
            [],
        ]
        for spans in bad:
            with self.assertRaises(ValueError, msg=repr(spans)):
                self.workspace.adjust(doc["id"], revision, spans)
        with self.assertRaises(ValueError):
            self.workspace.adjust(doc["id"], revision, "not-a-list")
        with self.assertRaises(ValueError):
            self.workspace.adjust(doc["id"], -1, [{"start": 0, "end": 5}])
        with self.assertRaises(Missing):
            self.workspace.adjust("unknown", revision, [{"start": 0, "end": 5}])
        self.assertEqual(doc, self.workspace.get(doc["id"]))

    def test_adjust_without_changes_keeps_revision(self):
        doc = self.workspace.create(SOURCE)
        spans = [{"start": claim["start"], "end": claim["end"]} for claim in doc["claims"]]
        self.assertEqual(doc, self.workspace.adjust(doc["id"], doc["revision"], spans))
        self.assertEqual(doc, self.workspace.adjust(doc["id"], doc["revision"], list(reversed(spans))))

    def test_http_boundaries(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(self.workspace))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        root = f"http://127.0.0.1:{server.server_port}"

        def post(path, data):
            req = Request(root + path, json.dumps(data).encode(), {"Content-Type": "application/json"})
            with urlopen(req, timeout=5) as response:
                return json.load(response)

        doc = post("/api/manuscripts", {"source": SOURCE})
        first, second = doc["claims"]
        url = f"/api/manuscripts/{doc['id']}/boundaries"
        with self.assertRaises(HTTPError) as caught:
            post(url, {"revision": doc["revision"] + 9,
                       "spans": [{"start": first["start"], "end": second["end"]}]})
        self.assertEqual(409, caught.exception.code)
        caught.exception.close()
        with self.assertRaises(HTTPError) as caught:
            post(url, {"revision": doc["revision"],
                       "spans": [{"start": 0, "end": 3}, {"start": 2, "end": 5}]})
        self.assertEqual(400, caught.exception.code)
        caught.exception.close()
        merged = post(url, {"revision": doc["revision"],
                            "spans": [{"start": first["start"], "end": second["end"]}]})
        self.assertEqual(1, len(merged["claims"]))
        claim = merged["claims"][0]
        self.assertEqual(SOURCE[first["start"]:second["end"]], claim["text"])
        self.assertEqual(doc["revision"] + 1, merged["revision"])
