"""SPEC-DEPLOY-ETL-001. A-group task adapter for an isolated staging database."""
import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4

from .normalize import RULE_VERSION
from .pipeline import Pipeline, TaskError, utc_now
from .sources import digest, json_text, load_manifest

SMOKE_SHA = "5988ee3ec791a4d7f06ac8a65b4c08d57f58e3364efe465210ee9161a1b9a2e6"


class Conflict(TaskError):
    """Map to HTTP 409 after the caller has checked administrator permissions."""


def file_hash(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def verify(path, env):
    if env.get("APP_GROUP") != "a" or env.get("APP_ENV") != "development":
        raise TaskError("requires the A development environment")
    if env.get("ETL_DATASET_VERSION") != "soff-smoke-v1" or env.get("ETL_MANIFEST_SHA256") != SMOKE_SHA:
        raise TaskError("unregistered dataset or manifest")
    if file_hash(path) != SMOKE_SHA:
        raise TaskError("manifest bytes changed")
    manifest = load_manifest(path)
    for source in manifest.sources:
        if file_hash(source.path) != source.sha256:
            raise TaskError("source bytes changed: " + source.id)
    return manifest


class Deployment:
    def __init__(self, path, env=None):
        self.env = dict(os.environ if env is None else env)
        self.path = Path(path).resolve()
        self.manifest = verify(self.path, self.env)
        self.dataset = self.env["ETL_DATASET_VERSION"]
        self.input_hash = digest([self.manifest.fingerprint, RULE_VERSION])
        if not self.env.get("ETL_DB_PATH"):
            raise TaskError("missing staging database path")
        self.pipeline = Pipeline(self.env["ETL_DB_PATH"])
        self.db = self.pipeline.db
        self.db.executescript(Path(__file__).with_name("002_deployment.sql").read_text(encoding="utf-8"))

    def close(self):
        self.pipeline.close()

    def _row(self, task_id):
        row = self.db.execute("""
            SELECT t.*,d.revision,d.updated_at,d.data_version,d.failure,d.dataset,d.manifest_sha
            FROM etl_task t JOIN etl_deploy_task d ON d.task_id=t.id WHERE t.id=?
        """, (task_id,)).fetchone()
        if not row or row["dataset"] != self.dataset or row["manifest_hash"] != self.input_hash:
            raise Conflict("task input or processing rule differs")
        return row

    def get(self, task_id):
        row = self._row(task_id)
        state = {"QUEUED": "PENDING", "CANCELLED": "STOPPED", "PARTIAL_SUCCESS": "FAILED"}.get(
            row["status"], row["status"])
        if state == "SUCCEEDED" and not row["data_version"]:
            state = "FAILED" if row["failure"] else "RUNNING"
        return dict(task_id=task_id, state=state, version=row["revision"], processed_count=row["checkpoint"],
                    failure_summary=row["failure"] or row["error"], data_version=row["data_version"],
                    updated_at=row["updated_at"])

    def _command(self, actor, operation, key, params, perform):
        if not actor or not isinstance(key, str) or not 1 <= len(key) <= 128:
            raise TaskError("authenticated actor and request key required")
        now = int(time.time())
        with self.pipeline.transaction():
            existing = self.db.execute("""
                SELECT * FROM etl_deploy_request WHERE actor=? AND operation=? AND request_key=?
            """, (actor, operation, key)).fetchone()
            if existing and now - existing["created_at"] < 86400:
                if existing["fingerprint"] != digest(params):
                    raise Conflict("request key reused with different arguments")
                return json.loads(existing["result"])
            result = perform()
            self.db.execute("INSERT OR REPLACE INTO etl_deploy_request VALUES (?,?,?,?,?,?)",
                            (actor, operation, key, digest(params), json_text(result), now))
            return result

    def create(self, actor, key, source_configuration_id, work_types, previous_task_id=None):
        verify(self.path, self.env)
        types = sorted(work_types)
        if source_configuration_id != self.dataset or types != sorted({s.work_type for s in self.manifest.sources}):
            raise Conflict("source configuration or work types differ")

        def insert():
            previous = self._row(previous_task_id) if previous_task_id is not None else None
            if previous and self.get(previous_task_id)["state"] != "STOPPED":
                raise Conflict("only a stopped task may be continued")
            if self.db.execute("""
                SELECT 1 FROM etl_task WHERE scope=? AND status IN ('QUEUED','RUNNING','STOPPING','RETRY_WAIT')
            """, (self.manifest.scope,)).fetchone():
                raise Conflict("another task is active in this scope")
            task_id = uuid4().hex
            self.db.execute("""
                INSERT INTO etl_task(id,request_key,scope,version,manifest_hash,manifest_path,batch_size,status,checkpoint)
                VALUES (?,?,?,?,?,?,?,'QUEUED',?)
            """, (task_id, "deploy-" + task_id, self.manifest.scope, self.manifest.version, self.input_hash,
                  str(self.path), 3, previous["checkpoint"] if previous else 0))
            self.db.execute("""
                INSERT INTO etl_deploy_task(task_id,dataset,manifest_sha,previous_task_id,updated_at)
                VALUES (?,?,?,?,?)
            """, (task_id, self.dataset, SMOKE_SHA, previous_task_id, utc_now()))
            if previous:
                self.db.execute("""
                    INSERT INTO etl_batch SELECT ?,first_row,last_row,sha256 FROM etl_batch WHERE task_id=?
                """, (task_id, previous_task_id))
                self.db.execute("""
                    INSERT INTO etl_staged SELECT ?,row_no,source_id,data FROM etl_staged WHERE task_id=?
                """, (task_id, previous_task_id))
            return self.get(task_id)

        return self._command(actor, "CREATE", key, [source_configuration_id, types, previous_task_id], insert)

    def action(self, actor, key, task_id, intent, expected_version):
        def apply():
            current = self.get(task_id)
            if current["version"] != expected_version:
                raise Conflict("stale task version")
            row = self._row(task_id)
            if intent == "STOP" and current["state"] == "RUNNING" and row["status"] == "SUCCEEDED":
                self.db.execute("UPDATE etl_task SET status='STOPPED' WHERE id=?", (task_id,))
            elif intent == "STOP" and row["status"] in {"QUEUED", "RUNNING", "RETRY_WAIT"}:
                state = "STOPPING" if row["status"] == "RUNNING" else "STOPPED"
                self.db.execute("UPDATE etl_task SET status=? WHERE id=?", (state, task_id))
            elif intent == "RETRY" and current["state"] == "FAILED":
                verify(self.path, self.env)
                if self.db.execute("""
                    SELECT 1 FROM etl_task WHERE scope=? AND status IN ('QUEUED','RUNNING','STOPPING','RETRY_WAIT')
                """, (row["scope"],)).fetchone():
                    raise Conflict("another task is active in this scope")
                self.db.execute("UPDATE etl_deploy_task SET failure=NULL WHERE task_id=?", (task_id,))
                self.db.execute("""
                    UPDATE etl_task SET status='QUEUED',error=NULL,retry_at=NULL,attempt=0 WHERE id=?
                """, (task_id,))
            else:
                raise Conflict("illegal task transition")
            return dict(command_id=uuid4().hex, task_id=task_id, intent=intent, command_state="ACCEPTED",
                        version=self.get(task_id)["version"], updated_at=utc_now())

        return self._command(actor, intent, key, [task_id, expected_version], apply)

    def stage(self, task_id, stop_after_batches=None):
        self._row(task_id)
        verify(self.path, self.env)
        return self.pipeline.run(task_id, stop_after_batches=stop_after_batches)

    def finalize(self, task_id, deliver):
        # Serialize STOP and delivery. A failed external transaction never sets data_version.
        with self.pipeline.transaction():
            row = self._row(task_id)
            if row["data_version"]:
                return row["data_version"]
            if row["status"] != "SUCCEEDED" or row["failure"]:
                raise Conflict("task is not ready for delivery")
            try:
                version = deliver(self, task_id)
            except Exception as exc:
                failure = type(exc).__name__
                self.db.execute("""
                    UPDATE etl_deploy_task SET failure=?,revision=revision+1,updated_at=? WHERE task_id=?
                """, (failure, utc_now(), task_id))
            else:
                self.db.execute("""
                    UPDATE etl_deploy_task SET data_version=?,revision=revision+1,updated_at=? WHERE task_id=?
                """, (version, utc_now(), task_id))
                return version
        raise TaskError("delivery failed: " + failure)
