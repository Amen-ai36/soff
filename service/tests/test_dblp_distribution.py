"""SPEC-A-CLOUD-STATS-02. No external databases or network."""
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from service.api import Handler
from service.cloud import CloudReader
from service.domain import ServiceError
from service.scholars import Directory


class DBLPDistributionTest(unittest.TestCase):
    def setUp(self):
        self.report = dict(scope="dblp-real", built_at="2026-12-01T01:02:03+00:00",
                           prefix_sha256="a" * 64, real=42, simulated=0)
        self.directory = Directory(None, self.report, 0)
        self.version = self.directory.version
        self.source = SimpleNamespace(dblp=("papers", "index"), service=Mock())
        self.reader = CloudReader(MagicMock(), Mock(), self.version, 42)
        self.reader.index.request.return_value = {"count": 42}
        self.current = dict(version=self.version, total=42, report=self.report)
        self.reader.db.execute.return_value.fetchone.return_value = self.current
        env = patch.dict(os.environ, SOFF_DBLP_CLOUD="1", SOFF_STATS_SCOPE="demo")
        env.start()
        self.addCleanup(env.stop)
        for name, obj in (("catalog", self.directory), ("cloud_reader", self.reader)):
            manager = patch("service.api." + name)
            target = manager.start()
            self.addCleanup(manager.stop)
            target.return_value.__enter__.return_value = obj
            setattr(self, name, target)

    def get(self, **values):
        args = {"dimension": ["type"], **values}
        return Handler.read(self.source, "/api/v1/statistics/distributions", args)

    def reject(self, category, **values):
        with self.assertRaises(ServiceError) as caught:
            self.get(**values)
        self.assertEqual(caught.exception.category, category)
        self.source.service.distribution.assert_not_called()

    def test_contract_counts_rank_share_and_timestamp(self):
        result = self.get()
        models = Path(__file__).resolve().parents[2] / "docs/deliverables/04-component-design/models"
        shapes = json.loads((models / "openapi.json").read_bytes())["components"]["schemas"]
        self.assertEqual(set(result), set(shapes["Distribution"]["required"]))
        self.assertEqual(result["updated_at"], self.directory.timestamp)
        self.assertEqual(result["data_version"], self.version)
        self.assertEqual(result["denominator"], 42)
        self.assertEqual(result["unknown_count"], 0)
        self.assertEqual(len(result["groups"]), 4)
        for group in result["groups"]:
            self.assertEqual(set(group), set(shapes["DistributionGroup"]["required"]))
            expected = (42, 1, 1) if group["id"] == "paper" else (0, 2, 0)
            self.assertEqual((group["count"], group["rank"], group["share"]), expected)
        self.reader.index.request.assert_called_once_with("/_count")
        self.assertNotIn("soff_a_read.paper", self.reader.db.execute.call_args.args[0])
        self.source.service.distribution.assert_not_called()
        self.assertEqual(result, self.get(scope=["dblp-real"], simulated=["false"],
                                          data_version=[self.version], query_context=[result["query_context"]]))

    def test_year_selection_bound_to_version_and_inclusive(self):
        self.reader.db.execute.return_value.fetchone.side_effect = [{"n": 12}, self.current]
        data = self.get(year_from=["2022"], year_to=["2022"], type=["patent", "paper"])
        self.assertEqual(data["denominator"], 12)
        sql, params = self.reader.db.execute.call_args_list[0].args
        self.assertIn("version=%s", sql)
        self.assertIn("year BETWEEN %s AND %s", sql)
        self.assertEqual(params, (self.version, 2022, 2022))
        self.reject("CONFLICT", type=["paper", "patent"], query_context=[data["query_context"]])

    def test_empty_partition(self):
        result = self.get(type=["project"])
        self.assertEqual(result["denominator"], 0)
        self.assertTrue(all(g["count"] == 0 and g["rank"] == 1 and g["share"] is None
                            for g in result["groups"]))

    def test_invalid_input_does_not_open_dependencies(self):
        for args in (dict(institution_ids=["abc"]), dict(field_ids=["xyz"]), dict(simulated=["true"]),
                     dict(type=["paper", "paper"]), dict(scope=["demo"]), dict(scope=["dblp-real"] * 2),
                     dict(dimension=["field"]), dict(year_from=["2020"], year_to=["2019"]),
                     dict(year_from=["0001"]), dict(other=["yes"])):
            self.reject("INVALID_INPUT", **args)
        self.catalog.assert_not_called()
        self.cloud_reader.assert_not_called()

    def test_conflict_is_distinct_from_broken_pointer(self):
        self.reject("CONFLICT", data_version=["old"])
        self.reject("CONFLICT", query_context=["other-scope"])
        self.current["version"] = "new"
        self.reject("DEPENDENCY_UNAVAILABLE")

    def test_disconnected_css_or_edition_mismatch(self):
        self.reader.index.request.return_value = {"count": 41}
        self.reject("DEPENDENCY_UNAVAILABLE")
        self.reader.index.request.side_effect = OSError("offline")
        self.reject("DEPENDENCY_UNAVAILABLE")

    def test_year_count_rejected_if_incomplete(self):
        for row in (None, {"n": -1}, {"n": True}, {"n": 43}):
            self.reader.db.execute.return_value.fetchone.return_value = row
            self.reject("DEPENDENCY_UNAVAILABLE", year_to=["2009"])

    def test_unverified_release_and_missing_configuration(self):
        self.directory.report["simulated"] = 1
        self.reject("DEPENDENCY_UNAVAILABLE")
        self.directory.report["simulated"] = 0
        self.directory.timestamp = "not-a-date"
        self.reject("DEPENDENCY_UNAVAILABLE")
        self.source.dblp = None
        self.reject("DEPENDENCY_UNAVAILABLE")
        self.cloud_reader.assert_not_called()

    def test_non_cloud_path_unaffected(self):
        with patch.dict(os.environ, SOFF_DBLP_CLOUD="0"):
            self.get()
        self.source.service.distribution.assert_called_once()
        self.catalog.assert_not_called()
        self.cloud_reader.assert_not_called()

    def test_does_not_change_the_legacy_statistics_payload(self):
        handler = Handler.__new__(Handler)
        handler.dblp = self.source.dblp
        handler.service = self.source.service
        legacy = handler.read("/api/v1/statistics", {"scope": ["dblp-real"], "simulated": ["false"]})
        self.assertEqual(legacy["by_type"]["paper"], 42)
        self.assertNotIn("groups", legacy)
        self.assertEqual(legacy["data_version"], self.version)
        self.reader.index.request.assert_not_called()

    def test_each_read_revalidates_the_pointer_and_css(self):
        self.get()
        self.get()
        self.assertEqual(self.cloud_reader.call_count, 2)
        self.assertEqual(self.reader.index.request.call_count, 2)
        self.assertEqual(self.reader.db.execute.call_count, 2)
        for call in self.reader.db.execute.call_args_list:
            self.assertIn("soff_a_read.current_batch", call.args[0])
            self.assertIn("verified", call.args[0])
            self.assertTrue(call.args[0].strip().startswith("SELECT"))

    def test_reader_failure_and_malformed_release_are_503(self):
        self.reader.version = "not-this-generation"
        self.reject("DEPENDENCY_UNAVAILABLE")
        self.reader.version = self.version
        self.reader.total = True
        self.reject("DEPENDENCY_UNAVAILABLE")
        self.reader.total = self.report["real"]
        self.cloud_reader.side_effect = RuntimeError("offline")
        self.reject("DEPENDENCY_UNAVAILABLE")
        self.catalog.side_effect = KeyError("built_at")
        self.reject("DEPENDENCY_UNAVAILABLE")
