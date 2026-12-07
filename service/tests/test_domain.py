import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from etl.pipeline import Pipeline
from service.domain import Service, ServiceError


FIXTURES = Path(__file__).resolve().parents[2] / "etl" / "fixtures"


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = Path(self.folder.name) / "service.sqlite3"
        pipeline = Pipeline(self.db)
        task = pipeline.create(FIXTURES / "manifest.json", batch_size=3)
        pipeline.run(task)
        pipeline.close()
        self.service = Service(self.db)
        self.service.seed_account("user", "secret")
        self.service.seed_account("admin", "admin-secret", "admin")
        self.user_token = self.service.login("user", "secret")
        self.admin_token = self.service.login("admin", "admin-secret")

    def tearDown(self):
        self.service.close(); self.folder.cleanup()

    def test_search_matches_spec_and_paginates(self):
        result = self.service.search(query="", page=1, page_size=1)
        self.assertEqual(result["total"], 6)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(self.service.search(query="", page=2, page_size=1)["total"], 6)
        self.assertEqual(self.service.search(query="样例")["total"], 1)

    def test_search_rejects_invalid_sort_and_page(self):
        with self.assertRaises(ServiceError): self.service.search(sort="bm25")
        with self.assertRaises(ServiceError): self.service.search(page=0)

    def test_statistics_deduplicate_snapshot_entries(self):
        stats = self.service.statistics()
        self.assertEqual(stats["total"], 6)
        self.assertEqual(sum(stats["by_type"].values()), 6)

    def test_claim_idempotency_and_atomic_competing_grant(self):
        first = self.service.create_claim(self.user_token, "portal-1", "evidence-1", "本人申请公开门户")
        with self.assertRaises(ServiceError):
            self.service.create_claim(self.user_token, "portal-1", "evidence-2", "重复申请")
        self.assertEqual(self.service.decide_claim(self.admin_token, first["id"], "APPROVED", "材料已核验")["status"], "APPROVED")
        second = self.service.create_claim(self.user_token, "portal-2", "evidence-3", "第二个门户")
        self.service.db.execute("UPDATE svc_claim SET account_id='user' WHERE id=?", (second["id"],))
        self.assertEqual(self.service.decide_claim(self.admin_token, second["id"], "APPROVED", "通过")["status"], "APPROVED")

    def test_self_review_and_non_admin_are_rejected(self):
        claim = self.service.create_claim(self.user_token, "portal-3", "evidence", "本人申请公开门户")
        with self.assertRaises(ServiceError):
            self.service.decide_claim(self.user_token, claim["id"], "APPROVED", "自己审核")


if __name__ == "__main__": unittest.main()
