import unittest
from unittest.mock import Mock
from types import SimpleNamespace

from service.cloud import CloudReader, cloud_reader
from service.domain import ServiceError
from scripts.publish_dblp import send


class CloudTest(unittest.TestCase):
    def setUp(self):
        self.db, self.index = Mock(), Mock()
        self.reader = CloudReader(self.db, self.index, "v1", 10001)
        self.row = dict(work_id="a", title="A", year=2024, doi=None, external_id="a", folded="a", authors="[]")
        self.doc = {k: self.row[k] for k in ("work_id", "year", "doi", "folded")}
        self.hits = {"total": {"relation": "eq", "value": 1}, "hits": [{"_id": "a", "_source": self.doc}]}
        self.index.request.return_value = {"hits": self.hits}
        self.db.execute.return_value.fetchall.return_value = [self.row]

    def search(self, query="a", **kwargs):
        params = dict(work_type=None, year_from=None, year_to=None, page=1, page_size=1, sort="relevance")
        params.update(kwargs)
        return self.reader.search(query, **params)

    def test_query_and_literal(self):
        result = self.search("A* b?", year_from=2020, year_to=2024)
        self.assertEqual(result["items"][0]["work_id"], "a")
        body = self.index.request.call_args.args[1]
        self.assertEqual(body["query"]["bool"]["filter"], [
            {"range": {"year": {"gte": 2020, "lte": 2024}}},
            {"wildcard": {"folded": "*a\\**"}}, {"wildcard": {"folded": "*b\\?*"}}])
        self.search("10.1/X")
        self.assertEqual(self.index.request.call_args.args[1]["query"]["bool"]["filter"][-1],
                         {"term": {"doi": "10.1/x"}})

    def test_deep_page(self):
        self.hits["total"]["value"] = 10001
        self.hits["hits"] = []
        self.assertEqual(self.search("", page=10001)["total"], 10001)
        self.assertEqual(self.index.request.call_args.args[1]["size"], 0)
        self.assertEqual(self.db.execute.call_args.args[1][-2:], (1, 10000))
        self.assertEqual(self.search("", page=10002)["items"], [])

    def test_invalid(self):
        for kw in [dict(page=0), dict(page_size=101), dict(year_from=2022, year_to=2021), dict(sort="unknown")]:
            with self.assertRaises(ServiceError):
                self.search(**kw)
        self.assertEqual(self.search(work_type="award")["total"], 0)
        self.index.request.assert_not_called()

    def test_inconsistent_or_unavailable(self):
        self.doc["year"] = 2022
        with self.assertRaises(ServiceError):
            self.search()
        with self.assertRaises(ServiceError):
            self.search("")
        with self.assertRaises(ServiceError) as error:
            with cloud_reader(SimpleNamespace(version="v1"), "v0"):
                self.fail()
        self.assertEqual(error.exception.category, "CONFLICT")
        self.index.request.return_value = {"count": 0}
        with self.assertRaises(ServiceError):
            self.reader.ready()

    def test_publish_rejects_changed_documents(self):
        self.index.request.side_effect = [{"errors": False}, {"docs": [{"_id": "a", "_source": {}}]}]
        with self.assertRaisesRegex(RuntimeError, "content mismatch"):
            send(self.index, [("a", "", None, "A", "a", 2024, "[]")])
