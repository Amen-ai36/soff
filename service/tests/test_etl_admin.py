import json
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from etl.management import TaskManager
from etl.pipeline import Pipeline
from service.api import create_server
from service.domain import Service
from service.etl_admin import MANIFESTS, ROOT


FIXTURES = Path(__file__).resolve().parents[2] / "etl" / "fixtures"


class ManagementHttpTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "manage.sqlite3"
        manager = TaskManager(path, {"demo": FIXTURES / "manifest.json"})
        self.addCleanup(manager.close)
        with closing(Service(path)) as service:
            service.seed_account("fixture-admin", "test-only", "admin")
            service.seed_account("fixture-user", "test-only")
        server = create_server(path, port=0, etl_manager=manager)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        _, login = self.request("/api/v1/sessions", body={"account_id": "fixture-admin", "password": "test-only"})
        self.token = login["token"]

    def request(self, path, *, body=None, token=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = Request(self.base + path, data=data, headers=headers)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            return response.code, json.load(response)

    def status_until(self, task_path, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, task = self.request(task_path, token=self.token)
            self.assertEqual(status, 200)
            if task["status"] == expected:
                return task
            time.sleep(0.025)
        self.fail(f"Task did not reach {expected}")

    def test_administrator_reads_and_controls_persistent_task(self):
        self.assertEqual(self.request(ROOT)[0], 401)
        _, login = self.request("/api/v1/sessions", body={"account_id": "fixture-user", "password": "test-only"})
        self.assertEqual(self.request(ROOT, token=login["token"])[0], 403)
        self.assertEqual(self.request(ROOT, body={"manifest_id": "../other.json"}, token=self.token)[0], 400)
        self.assertEqual(self.request(MANIFESTS, token=self.token),
                         (200, {"items": [{"manifest_id": "demo", "scope": "demo", "version": 1}]}))

        body = {"manifest_id": "demo", "idempotency_key": "click-1", "batch_size": 2}
        status, created = self.request(ROOT, body=body, token=self.token)
        self.assertEqual((status, created["status"]), (200, "DRAFT"))
        self.assertEqual(self.request(ROOT, body=body, token=self.token)[1]["id"], created["id"])
        self.assertNotIn("manifest_path", created)
        self.assertEqual(self.request(ROOT, body={**body, "batch_size": 3}, token=self.token)[0], 400)

        other = self.request(ROOT, body={**body, "idempotency_key": "click-2"}, token=self.token)[1]
        page = self.request(ROOT + "?limit=1", token=self.token)[1]
        self.assertEqual(page["items"][0]["id"], other["id"])
        next_page = self.request(ROOT + f"?limit=1&before={page['next_before']}", token=self.token)[1]
        self.assertEqual(next_page["items"][0]["id"], created["id"])

        task_path = ROOT + "/" + created["id"]
        staged, proceed = threading.Event(), threading.Event()
        stage = Pipeline._stage

        def held_stage(pipeline, task_id, epoch, checkpoint, rows):
            committed = stage(pipeline, task_id, epoch, checkpoint, rows)
            if committed and checkpoint == 0:
                staged.set()
                proceed.wait(5)
            return committed

        with patch.object(Pipeline, "_stage", held_stage):
            try:
                self.assertEqual(self.request(task_path + "/start", body={}, token=self.token)[0], 202)
                self.assertTrue(staged.wait(5))
                other_path = ROOT + "/" + other["id"]
                self.assertEqual(self.request(other_path + "/start", body={}, token=self.token)[0], 409)
                self.assertEqual(self.request(task_path + "/start", body={}, token=self.token)[0], 202)
                self.assertEqual(self.request(task_path + "/stop", body={}, token=self.token)[1]["status"], "STOPPING")
            finally:
                proceed.set()
            self.assertEqual(self.status_until(task_path, "STOPPED")["checkpoint"], 2)
        self.assertEqual(self.request(task_path + "/start", body={}, token=self.token)[0], 409)
        self.assertEqual(self.request(task_path + "/resume", body={}, token=self.token)[0], 202)
        self.status_until(task_path, "SUCCEEDED")
        report = self.request(task_path + "/report", token=self.token)[1]
        self.assertEqual((report["committed_batches"], report["published"]["simulated_count"]), (4, 6))
        self.assertEqual(self.request(ROOT + "/" + "0" * 32, token=self.token)[0], 404)
