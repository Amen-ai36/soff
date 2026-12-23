import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from etl.cloud import archive, candidate, index_documents, smoke
from etl.deployment import Conflict, Deployment, SMOKE_SHA
from etl.pipeline import TaskError


class DeploymentTest(unittest.TestCase):
    def test_css_rejects_a_different_document_at_equal_count(self):
        from io import BytesIO

        env = dict(ELASTICSEARCH_URL="https://css.example", ELASTICSEARCH_INDEX_PREFIX="soff-dev-a")
        responses = [BytesIO(b'{"errors":false}'), BytesIO(b'{"count":1}'),
                     BytesIO(b'{"docs":[{"_id":"wrong","_source":{"work_id":"wrong"}}]}')]
        with patch("etl.cloud.urlopen", side_effect=responses), self.assertRaises(Conflict):
            index_documents(env, "v1", [{"work_id": "expected"}])

    def test_archive_failure_never_writes_commit_manifest(self):
        with closing(Deployment(self.path, self.env)) as job:
            smoke(job, "check")
            task_id = job.db.execute("SELECT id FROM etl_task WHERE status='SUCCEEDED'").fetchone()[0]
            keys = []

            def reject_batch(key, data):
                if "/batches/" in key:
                    raise OSError("upload interrupted")
                keys.append(key)

            with self.assertRaises(OSError):
                archive(job, task_id, reject_batch)
            self.assertEqual(len(keys), 6)
            self.assertTrue(all("/raw/" in key for key in keys))
            self.assertIsNone(job.get(task_id)["data_version"])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "fixtures", root / "inputs")
        self.path = root / "inputs" / "manifest.json"
        self.env = dict(APP_GROUP="a", APP_ENV="development", ETL_DATASET_VERSION="soff-smoke-v1",
                        ETL_MANIFEST_SHA256=SMOKE_SHA, ETL_DB_PATH=str(root / "stage.sqlite3"))
        self.types = ["paper", "project", "patent", "award"]

    def test_rejects_wrong_group_manifest_and_source_before_writes(self):
        for key in ("APP_GROUP", "APP_ENV", "ETL_DATASET_VERSION", "ETL_MANIFEST_SHA256"):
            with self.assertRaises(TaskError):
                Deployment(self.path, {**self.env, key: "wrong"})
        (self.path.parent / "paper-a.jsonl").write_bytes(b"{}")
        with self.assertRaises(TaskError):
            Deployment(self.path, self.env)
        self.assertFalse(Path(self.env["ETL_DB_PATH"]).exists())

    def test_stop_replay_command_and_resume_preserve_history(self):
        with closing(Deployment(self.path, self.env)) as job:
            task = job.create("admin", "one", job.dataset, self.types)
            self.assertEqual(task, job.create("admin", "one", job.dataset, self.types))
            key = task["task_id"]
            with self.assertRaises(Conflict):
                job.action("admin", "bad", key, "STOP", 11)
            command = job.action("admin", "stop", key, "STOP", 1)
            self.assertEqual(job.action("admin", "stop", key, "STOP", 1), command)
            self.assertEqual(job.get(key)["state"], "STOPPED")
            with self.assertRaises(Conflict):
                job.create("admin", "two", job.dataset, ["paper"], key)
            new = job.create("admin", "two", job.dataset, self.types, key)
            self.assertNotEqual(new["task_id"], key)
            self.assertEqual(job.get(key)["state"], "STOPPED")

    def test_failure_retry_reuses_id_and_archive_is_repeatable(self):
        with closing(Deployment(self.path, self.env)) as job:
            result = smoke(job, "check")
            self.assertEqual(result, smoke(job, "check"))
            task = job.create("deployment", "smoke-start", job.dataset, self.types)
            key = job.create("deployment", "smoke-continue", job.dataset, self.types, task["task_id"])["task_id"]
            objects = {}
            archive(job, key, objects.__setitem__)
            self.assertEqual(len(objects), 12)
            original = objects.copy()
            archive(job, key, objects.__setitem__)
            self.assertEqual(original, objects)
            self.assertEqual(len(json.loads(objects[next(reversed(objects))])["parts"]), 11)

            def unavailable(*args):
                raise OSError("test dependency failure")

            with self.assertRaises(TaskError):
                job.finalize(key, unavailable)
            failed = job.get(key)
            self.assertIsNone(failed["data_version"])
            self.assertEqual(failed["state"], "FAILED")
            job.action("admin", "retry", key, "RETRY", failed["version"])
            job.stage(key)
            version = job.finalize(key, lambda job, identity: candidate(job, identity)[0])
            self.assertEqual(job.get(key)["data_version"], version)
            self.assertEqual(job.get(key)["state"], "SUCCEEDED")
            self.assertEqual(job.get(key)["processed_count"], 8)
            states = [row[0] for row in job.db.execute("""
                SELECT state FROM etl_deploy_history WHERE task_id=? ORDER BY revision
            """, (key,))]
            self.assertIn("FAILED", states)
            self.assertEqual(states[-3:], ["RUNNING", "RUNNING", "SUCCEEDED"])
            self.assertEqual(job.finalize(key, unavailable), version)
