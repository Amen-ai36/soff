import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from etl.pipeline import Pipeline
from service.api import create_server
from service.domain import Service


FIXTURES = Path(__file__).resolve().parents[2] / "etl" / "fixtures"


class Member3HttpTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "service.sqlite3"
        pipeline = Pipeline(self.db)
        task = pipeline.create(FIXTURES / "manifest.json")
        pipeline.run(task)
        pipeline.close()
        service = Service(self.db)
        service.seed_account("member3-user", "secret", "user")
        service.close()
        self.server = create_server(self.db, port=0)
        thread = threading.Thread(target=self.server.serve_forever)
        thread.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, payload=None, token=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(f"http://127.0.0.1:{self.server.server_port}{path}", data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response) if response.status != 204 else {}

    def test_detail_returns_current_public_work_and_rejects_unknown_id(self):
        status, listing = self.request("GET", "/api/v1/works?simulated=true&page_size=1")
        self.assertEqual(status, 200)
        work_id = listing["items"][0]["work_id"]
        status, detail = self.request("GET", f"/api/v1/works/{work_id}?simulated=true")
        self.assertEqual(status, 200)
        self.assertEqual(detail["work_id"], work_id)
        with self.assertRaises(HTTPError) as error:
            self.request("GET", "/api/v1/works/missing?simulated=true")
        self.assertEqual(error.exception.code, 404)

    def test_login_logout_revokes_session(self):
        status, session = self.request("POST", "/api/v1/sessions", {"account_id": "member3-user", "password": "secret"})
        self.assertEqual(status, 200)
        token = session["token"]
        self.assertEqual(self.request("POST", "/api/v1/sessions/logout", token=token)[0], 204)
        with self.assertRaises(HTTPError) as error:
            self.request("POST", "/api/v1/claims", {"portal_id": "p", "evidence_ref": "e", "statement": "s"}, token=token)
        self.assertEqual(error.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
