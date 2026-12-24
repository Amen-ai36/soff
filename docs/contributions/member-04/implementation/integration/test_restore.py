"""Isolated migration/restore rehearsal. No production files or network access."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
with patch.dict(os.environ, {"M4_STATE": "unused"}):
    import demo as d


class Sample:
    people = {"s1": {}}
    by_id = {"w1": {"work_id": "w1", "version": 1}}


class RestoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        old = os.getcwd()
        os.chdir(ROOT)
        self.addCleanup(os.chdir, old)
        fake = patch.object(d, "Catalog", Sample)
        fake.start()
        self.addCleanup(fake.stop)
        self.boot("before")

    def boot(self, name):
        d.BASE = self.root / name
        d.DB = d.BASE / "demo.db"
        d.STORE = d.BASE / "state.json"
        self.addCleanup(self.close)
        d.initialize()
        users = json.loads((d.BASE / "demo-users.json").read_text())

        def login(user):
            return {
                "user": user,
                "admin": user == "reviewer",
                "token": d.svc.login(user, users[user]),
            }

        self.reader = login("reader")
        self.admin = login("reviewer")

    def close(self):
        if getattr(d, "manager", None):
            d.manager.close()
            d.manager = None
        if getattr(d, "svc", None):
            d.svc.close()
            d.svc = None

    def insert(self):
        c = d.write(
            ["claims"],
            dict(scholar_id="s1", evidence_refs=["demo-proof"]),
            self.reader,
            "POST",
        )[1]
        d.write(
            ["admin", "claims", c["application_id"], "reviews"],
            dict(expected_version=1, decision="APPROVED", reason="course test"),
            self.admin,
            "POST",
        )
        d.write(
            ["me", "portals", "s1"],
            dict(expected_version=1, biography="course test", interests=["A"]),
            self.reader,
            "PATCH",
        )
        f = d.write(
            ["governance-requests"],
            dict(
                work_id="w1",
                expected_version=1,
                reason="test",
                proposed_changes={"title": "example"},
            ),
            self.reader,
            "POST",
        )[1]
        d.state["keys"]["sample"] = [123, "hash", [201, f]]
        d.save()
        return f["request_id"]

    def verify(self, fid):
        self.assertEqual([r["status"] for r in d.claim_rows(self.reader)], ["APPROVED"])
        self.assertEqual(d.owner("s1"), "reader")
        self.assertEqual(d.state["profiles"]["s1"]["biography"], "course test")
        self.assertEqual(
            d.read(["governance-requests", fid], {}, self.reader)["state"], "RECEIVED"
        )
        self.assertIn("sample", d.state["keys"])
        self.assertEqual(d.svc.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_only_database_restored(self):
        fid = self.insert()
        dest = self.root / "after"
        dest.mkdir()
        with closing(sqlite3.connect(dest / "demo.db")) as db:
            d.svc.db.backup(db)
        self.close()
        self.boot("after")
        self.verify(fid)

    def test_failed_save_and_replay(self):
        b = dict(
            work_id="w1",
            expected_version=1,
            reason="test",
            proposed_changes={"title": "example"},
            request_key="retry",
        )

        def call():
            return d.persist(["governance-requests"], b, self.reader, "POST", 123)

        with patch.object(d, "save", side_effect=OSError("full")), self.assertRaises(
            OSError
        ):
            call()
        self.assertFalse(d.state["feedback"])
        first = call()
        self.close()
        self.boot("before")
        self.assertEqual(call()[1], first[1])
        self.assertEqual(len(d.state["feedback"]), 1)
        b["reason"] = "different"
        with self.assertRaises(d.Problem) as e:
            call()
        self.assertEqual(e.exception.status, 409)

    def test_legacy_import_once(self):
        fid = self.insert()
        legacy = {
            **d.state,
            "claims": [[d.claim_rows(self.reader)[0]["id"], "reader"]],
            "grants": {"s1": "reader"},
        }
        d.STORE.write_text(json.dumps(legacy))
        d.svc.db.execute("DROP TABLE IF EXISTS m4_state")
        self.close()
        self.boot("before")
        self.verify(fid)
        d.STORE.write_text("stale")
        self.close()
        self.boot("before")
        self.verify(fid)

    def test_bad_import_stops(self):
        d.svc.db.execute("DROP TABLE IF EXISTS m4_state")
        d.STORE.write_text('{"profiles":9}')
        self.close()
        with self.assertRaises(ValueError):
            self.boot("before")

    def test_published_is_separate(self):
        record = {
            "is_simulated": False,
            "type": "paper",
            "title": "sample",
            "private": "never",
        }
        with patch.object(
            d, "upstream", return_value={"items": [record], "total": 1}
        ) as fetch:
            report = d.read(["demo", "published"], {"page": "11", "q": "a"}, {})
            fetch.assert_called_once_with(
                "works", {"q": "a", "page": 11, "page_size": 10, "scope": "openalex-sample"}, simulated=False
            )
            self.assertNotIn("private", report["items"][0])
            record["is_simulated"] = True
            with self.assertRaises(d.Problem):
                d.read(["demo", "published"], {}, {})

    def test_wrong_version_and_unapproved(self):
        body = dict(expected_version=0, biography="test", interests=[])
        with self.assertRaises(d.Problem) as err:
            d.write(["me", "portals", "s1"], body, self.reader, "PATCH")
        self.assertEqual(err.exception.status, 403)
        self.insert()
        with self.assertRaises(d.Problem) as err:
            d.write(["me", "portals", "s1"], body, self.reader, "PATCH")
        self.assertEqual(err.exception.status, 409)


if __name__ == "__main__":
    unittest.main()
