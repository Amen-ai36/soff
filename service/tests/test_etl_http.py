import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from etl.pipeline import Pipeline
from service.api import create_server


FIXTURES = Path(__file__).resolve().parents[2] / "etl" / "fixtures"


class PublishedHttpTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "integration.sqlite3"
        self.server = create_server(self.db_path, port=0)
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(self.server.shutdown)

    def request(self, path, **params):
        query = urlencode(params)
        url = f"http://127.0.0.1:{self.server.server_port}/api/v1/{path}?{query}"
        with urlopen(url, timeout=5) as response:
            return json.load(response)

    def test_uninitialized_etl_does_not_look_like_an_empty_catalog(self):
        with self.assertRaises(HTTPError) as raised:
            self.request("works")
        with raised.exception as response:
            self.assertEqual(response.code, 503)
            self.assertEqual(json.load(response)["category"], "DEPENDENCY_UNAVAILABLE")

    def test_reads_current_version_before_and_after_incremental_publication(self):
        pipeline = Pipeline(self.db_path)
        self.addCleanup(pipeline.close)
        self.assertEqual(self.request("works")["total"], 0)
        initial = pipeline.create(FIXTURES / "manifest.json", batch_size=3)
        self.assertEqual(pipeline.run(initial)["status"], "SUCCEEDED")

        works = self.request("works", simulated="true", page_size=3)
        self.assertEqual((works["total"], len(works["items"])), (6, 3))
        self.assertTrue(all(record["is_simulated"] for record in works["items"]))
        self.assertEqual(self.request("works", simulated="false")["total"], 0)
        self.assertEqual(self.request("works", type="paper", year_from=2024, year_to=2024)["total"], 1)
        old_work = self.request("works", q="同名作者")["items"][0]
        stats = self.request("statistics")
        self.assertEqual(stats["total"], works["total"])
        self.assertEqual(stats["by_type"], {"paper": 2, "award": 2, "patent": 1, "project": 1})
        self.assertEqual(stats["unknown_year_count"], 1)
        self.assertEqual(len(stats["organizations"]), 3)

        update = pipeline.create(FIXTURES / "manifest-update.json", batch_size=1)
        self.assertEqual(pipeline.run(update, stop_after_batches=2)["status"], "STOPPED")
        self.assertEqual(self.request("works", q="同名作者")["items"][0]["work_id"], old_work["work_id"])
        self.assertEqual(pipeline.run(update, resume=True)["status"], "SUCCEEDED")
        self.assertEqual(self.request("works", q="同名作者")["total"], 0)
        self.assertEqual(self.request("works", q="模拟增量新增论文")["total"], 1)
        self.assertEqual(self.request("statistics")["total"], 6)

        replay = pipeline.create(FIXTURES / "manifest-update.json", "replay-http")
        self.assertTrue(pipeline.run(replay)["published"]["replay"])
        self.assertEqual(self.request("works")["total"], 6)
