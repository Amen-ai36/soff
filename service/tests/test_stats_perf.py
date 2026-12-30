"""SPEC-M3-DESIGN-001: publication-bound statistics and public type distribution."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from etl.pipeline import Pipeline
from service.api import create_server
from service.domain import Service, ServiceError


FIXTURES = Path(__file__).resolve().parents[2] / "etl" / "fixtures"
BASE = "/api/v1/statistics/distributions?"


class StatisticsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "stats.sqlite"
        with closing(Pipeline(self.db)) as pipe:
            self.task = pipe.create(FIXTURES / "manifest.json")
            pipe.run(self.task)
        self.service = Service(self.db)
        self.addCleanup(self.service.close)
        self.sql = self.service.db.execute
        self.http = create_server(self.db, port=0)
        thread = threading.Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.http.shutdown)
        env = patch.dict("os.environ", SOFF_STATS_SCOPE="demo")
        env.start()
        self.addCleanup(env.stop)

    def get(self, params="dimension=type&simulated=true", expected=200):
        with closing(HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)) as conn:
            conn.request("GET", BASE + params)
            response = conn.getresponse()
            record = json.load(response)
        self.assertEqual(response.status, expected, record)
        return record

    def test_http11_stats_connection_reuse_and_explicit_close(self):
        with closing(HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)) as conn:
            for i in range(3):
                headers = {"Connection":"close"} if i == 2 else {}
                conn.request("GET", BASE + "dimension=type&simulated=true", headers=headers)
                if not i:
                    initial = conn.sock
                self.assertIs(conn.sock, initial)
                response = conn.getresponse()
                self.assertEqual(json.load(response)["denominator"], 6)
                self.assertEqual(response.will_close, i == 2)
            self.assertIsNone(conn.sock)

    def test_type_reads_transactional_summary_without_materializing_entries(self):
        with patch("etl.catalog.read_snapshot", side_effect=AssertionError("full scan")), \
                patch("service.domain.stream_entries", side_effect=AssertionError("decoded projections")):
            data = self.get()
        self.assertEqual(set(data), {"dimension", "denominator", "data_version", "query_context",
                                     "updated_at", "groups", "unknown_count", "counting_rule"})
        self.assertEqual(data["data_version"], self.task)
        self.assertEqual(data["denominator"], 6)
        self.assertEqual(data["unknown_count"], 0)
        self.assertEqual(len(data["groups"]), 4)
        counts = dict(self.sql("SELECT work_type,count(*) FROM etl_snapshot_entry GROUP BY work_type"))
        for group in data["groups"]:
            self.assertEqual(set(group), {"id", "count", "share", "rank"})
            self.assertEqual(group["count"], counts.get(group["id"], 0))
            self.assertAlmostEqual(group["share"], group["count"] / 6)
            self.assertEqual(group["rank"], 1 + sum(v > group["count"] for v in counts.values()))
        self.assertEqual(self.get("dimension=type&simulated=true&query_context=" + data["query_context"]), data)

    def test_empty_real_partition_and_context_isolation(self):
        data = self.get("dimension=type")
        self.assertEqual(data["denominator"], 0)
        self.assertTrue(all(g["count"] == 0 and g["share"] is None for g in data["groups"]))
        self.get("dimension=type&simulated=true&query_context=" + data["query_context"], 409)

    def test_invalid_parameters_do_not_silently_expand_the_result(self):
        for params in ("", "dimension=institution", "dimension=type&dimension=type",
                       "dimension=type&typo=1", "dimension=type&simulated=1",
                       "dimension=type&year_from=2022&year_to=2010", "dimension=type&year_from=",
                       "dimension=type&type=other", "dimension=type&type=paper&type=paper",
                       "dimension=type&scope=unapproved", "dimension=type&field_ids="):
            with self.subTest(params=params):
                self.get(params, 400)

    def test_filters_match_historical_projection_and_context(self):
        entry = self.sql("SELECT work_id,projection FROM etl_snapshot_entry LIMIT 1").fetchone()
        obj = dict(json.loads(entry["projection"]), publication_date="2012-05-06",
                   authors=[{"institutions": [{"institution_id": "x"}, {"institution_id": "x"}]}],
                   field_ids=["f", "f"])
        self.sql("UPDATE etl_snapshot_entry SET projection=? WHERE work_id=?",
                 (json.dumps(obj), entry["work_id"]))
        params = ("dimension=type&simulated=true&year_from=2012&year_to=2012&field_ids=f"
                  "&institution_ids=x&institution_ids=y&type=" + obj["type"])
        data = self.get(params)
        self.assertEqual(data["denominator"], 1)
        self.assertEqual(self.get(params.replace("=f&", "=g&"))["denominator"], 0)
        self.get(params.replace("=f&", "=g&") + "&query_context=" + data["query_context"], 409)
        original = self.service.statistics()
        self.assertIn(("x", 1), original["organizations"])
        self.assertIn(("f", 1), original["fields"])

    def test_context_conflict_republish_and_withdrawal(self):
        old = self.get()
        first = self.service.statistics()
        with closing(Pipeline(self.db)) as pipe:
            task = pipe.create(FIXTURES / "manifest-update.json")
            pipe.run(task)
        self.assertNotEqual(self.task, task)
        self.assertEqual(self.get()["data_version"], task)
        self.get("dimension=type&simulated=true&data_version=" + self.task, 409)
        self.get("dimension=type&simulated=true&query_context=" + old["query_context"], 409)
        self.assertNotEqual(self.get()["query_context"], old["query_context"])
        self.sql("DELETE FROM etl_published")
        self.get(expected=503)
        self.assertEqual(first["total"], 6)
        self.assertEqual(self.service.statistics()["total"], 0)

    def test_malformed_receipt_never_returns_cached_success(self):
        self.get()
        for damaged in ("invalid", "{}", '{"snapshot_id":"other"}'):
            self.sql("UPDATE etl_task SET result=?", (damaged,))
            self.get(expected=503)

    def test_missing_entries_cannot_be_masked_by_old_counts(self):
        self.get()
        self.service.statistics()
        self.sql("DELETE FROM etl_snapshot_entry")
        self.get(expected=503)
        with self.assertRaises(ServiceError):
            self.service.statistics()

    def test_activity_in_other_scope_cannot_leak(self):
        with patch.dict("os.environ", SOFF_STATS_SCOPE="unpublished"):
            self.get(expected=503)
        self.assertEqual(self.service.statistics("unpublished")["total"], 0)

    def test_type_filter_preserves_empty_buckets(self):
        one = self.get("dimension=type&simulated=true&type=paper&type=award")
        expected = dict(self.sql("SELECT work_type,count(*) FROM etl_snapshot_entry GROUP BY work_type"))
        self.assertEqual(one["denominator"], expected["paper"] + expected["award"])
        self.assertEqual({g["id"] for g in one["groups"] if not g["count"]}, {"patent", "project"})
        other = self.get("dimension=type&simulated=true&type=award&type=paper")
        self.assertEqual(one, other)

    def test_legacy_cannot_poison_other_threads_or_partitions(self):
        expected = self.service.statistics()
        def read(_):
            with closing(Service(self.db, initialize=False)) as svc:
                result = svc.statistics()
                self.assertEqual(result, expected)
                result["by_type"]["paper"] = 999
                result["organizations"].append(("injected", 1))
                self.assertEqual(svc.statistics(simulated=False)["total"], 0)
        with patch("etl.catalog.read_snapshot", side_effect=AssertionError("materialized entries")):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(read, range(12)))
            self.assertEqual(self.service.statistics(), expected)

    def test_unreadable_catalog_after_success(self):
        self.get()
        self.service.statistics()
        self.sql("DROP TABLE etl_published")
        self.get(expected=503)
        with self.assertRaises(ServiceError) as error:
            self.service.statistics()
        self.assertEqual(error.exception.category, "DEPENDENCY_UNAVAILABLE")
