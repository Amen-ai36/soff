import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from etl.index_feed import FeedError, IndexFeed
from etl.pipeline import Pipeline
from etl.sources import digest


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


class IndexFeedTest(unittest.TestCase):
    def _pages(self, fetch, **options):
        cursor = ""
        while cursor is not None:
            page = fetch("demo", after_work_id=cursor, limit=2, **options)
            yield page
            cursor = page["next_after_work_id"]

    def test_index_can_redeliver_and_read_current_docs_without_historical_exposure(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "index.sqlite3"
            feed = IndexFeed(path)
            with closing(Pipeline(path)) as pipeline:
                self.assertIsNone(feed.changes("demo"))
                first = pipeline.create(FIXTURES / "manifest.json", batch_size=2)
                pipeline.run(first, stop_after_batches=1)
                self.assertIsNone(feed.projection("demo"))
                pipeline.run(first, resume=True)

                def works(version):
                    return {work["work_id"]: work
                            for page in self._pages(feed.projection, version=version) for work in page["works"]}

                indexed = works(1)
                self.assertEqual(len(indexed), 6)
                first_events = [event for page in self._pages(feed.changes, version=1) for event in page["events"]]
                self.assertEqual({event["work_id"] for event in first_events}, indexed.keys())
                self.assertEqual(len({event["event_id"] for event in first_events}), 6)

                update = pipeline.create(FIXTURES / "manifest-update.json")
                pipeline.run(update)
                head = feed.changes("demo", after_version=1)
                self.assertEqual((head["version"], head["previous_version"]), (2, 1))
                self.assertEqual(head, feed.changes("demo", after_version=1))
                with self.assertRaises(FeedError):
                    feed.projection("demo", version=1)
                target = works(2)
                events = [event for page in self._pages(feed.changes, version=2) for event in page["events"]]
                self.assertEqual(sum(event["action"] == "RETRACT" for event in events), 1)
                for event in events[:1] + events:
                    key = event["work_id"]
                    self.assertTrue(event["is_simulated"])
                    if event["action"] == "RETRACT":
                        self.assertIsNone(event["projection_hash"])
                        self.assertIsNone(feed.document("demo", 2, key))
                        indexed.pop(key, None)
                    else:
                        self.assertEqual(event["projection_hash"], digest(target[key]))
                        self.assertEqual(feed.document("demo", 2, key), target[key])
                        indexed[key] = target[key]
                self.assertEqual(indexed, target)

                fixture_copy = Path(folder) / "inputs"
                shutil.copytree(FIXTURES, fixture_copy)
                manifest = fixture_copy / "manifest-update.json"
                data = json.loads(manifest.read_text(encoding="utf-8"))
                data["version"] = 3
                manifest.write_text(json.dumps(data), encoding="utf-8")
                pipeline.run(pipeline.create(manifest))
                empty = feed.changes("demo", after_version=2)
                self.assertEqual((empty["version"], empty["events"], empty["next_after_work_id"]), (3, [], None))
                self.assertIsNone(feed.changes("demo", after_version=3))
