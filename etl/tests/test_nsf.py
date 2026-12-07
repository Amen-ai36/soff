import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from etl.nsf import freeze
from etl.pipeline import Pipeline


class NsfTest(unittest.TestCase):
    def test_frozen_project_excludes_contact_fields_and_publishes_as_project(self):
        response = {"response": {"award": [{
            "id": "9999901", "title": "Synthetic funding project", "date": "11/26/2026",
            "piEmail": "unretained@example.invalid", "abstractText": "Not included in the sample",
        }]}}
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            output = folder / "sample"
            with patch("etl.nsf.request_json", return_value=response):
                captured = freeze(output, "test-nsf", 1, 3, True)
            record = json.loads((output / "works.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(set(record), {"id", "title", "publication_date", "funder", "funder_award_id"})
            self.assertEqual(record["publication_date"], "2026-11-26")
            with closing(Pipeline(folder / "etl.sqlite3")) as pipeline:
                task = pipeline.create(captured["manifest"])
                published = pipeline.run(task)["published"]
                self.assertEqual((published["real_public_count"], published["simulated_count"]), (1, 0))
                self.assertEqual(pipeline.preview("test-nsf", simulated=False)[0]["type"], "project")
