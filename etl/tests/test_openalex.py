import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from etl.openalex import ENDPOINT, freeze, request_articles
from etl.pipeline import Pipeline
from etl.sources import SourceError


class OpenAlexTest(unittest.TestCase):
    def response(self, data, content_type="application/json"):
        headers = Message()
        headers["Content-Type"] = content_type
        response = Mock(status=200, headers=headers)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps(data).encode()
        return response

    def test_bounded_metadata_can_be_imported_as_real_records(self):
        work = {
            "id": "https://openalex.org/W9999", "display_name": "Synthetic response for adapter testing",
            "doi": "https://doi.org/10.9999/example", "publication_year": 2024, "type": "article",
            "authorships": ["discarded"], "abstract_inverted_index": {"discarded": [0]},
        }
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "snapshot"
            with patch("etl.public_sample.urlopen", return_value=self.response({"results": [work]})) as send:
                frozen = freeze(output, "test-api", 1, 2, True)
            self.assertEqual(frozen["records"], 1)
            self.assertIn("per_page=2", send.call_args.args[0].full_url)
            stored = json.loads((output / "works.jsonl").read_text())
            self.assertEqual(set(stored), {"id", "doi", "title", "publication_date"})
            pipeline = Pipeline(Path(folder) / "etl.sqlite3")
            try:
                task = pipeline.create(frozen["manifest"])
                result = pipeline.run(task)["published"]
                self.assertEqual((result["real_public_count"], result["simulated_count"]), (1, 0))
            finally:
                pipeline.close()

    def test_challenge_page_and_missing_results_are_failures(self):
        for response in (self.response({}, "text/html"), self.response({"group_by": []})):
            with patch("etl.public_sample.urlopen", return_value=response):
                with self.assertRaises(SourceError) as raised:
                    request_articles(2)
                self.assertEqual(raised.exception.code, "SOURCE_CONTRACT_MISMATCH")

    def test_rate_limit_stops_without_followup_request(self):
        headers = Message()
        headers["Retry-After"] = "60"
        response = HTTPError(ENDPOINT, 429, "Too many requests", headers, io.BytesIO())
        with patch("etl.public_sample.urlopen", side_effect=response) as send:
            with self.assertRaises(SourceError) as raised:
                request_articles(2)
        self.assertEqual(raised.exception.code, "SOURCE_RATE_LIMITED")
        self.assertIn("60", str(raised.exception))
        send.assert_called_once()
