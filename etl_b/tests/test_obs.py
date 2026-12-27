"""SPEC-M7-OBS：OBS 上传（本机回环 HTTP 服务，独立重算 SigV4 签名比对）。"""
import hashlib
import hmac
import http.server
import io
import json
import os
import sqlite3
import threading
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

from etl_b import __main__ as cli
from etl_b.config import Config, ConfigError
from etl_b.obs import (ObsClient, ObsError, backup_database, batch_key, client_from_config, raw_key,
                       upload_batch_receipts, upload_source_files, upload_task_artifacts, validate_key)
from etl_b.tests.helpers import EtlTestCase, paper, write_manifest, write_source

FIXED_NOW = datetime(2026, 12, 28, 1, 2, 3, tzinfo=timezone.utc)


def reference_authorization(method, host, path, payload_hash, amz_date, ak, sk, region, token=None):
    """测试内独立重算 SigV4（不复用 etl_b.obs 的签名函数）。"""
    headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
    if token:
        headers["x-amz-security-token"] = token
    names = sorted(headers)
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in names)
    signed = ";".join(names)
    canonical = "\n".join([method, path, "", canonical_headers, signed, payload_hash])
    scope = f"{amz_date[:8]}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical.encode("utf-8")).hexdigest()])
    k_date = hmac.new(("AWS4" + sk).encode(), amz_date[:8].encode(), hashlib.sha256).digest()
    k_region = hmac.new(k_date, region.encode(), hashlib.sha256).digest()
    k_service = hmac.new(k_region, b"s3", hashlib.sha256).digest()
    k_signing = hmac.new(k_service, b"aws4_request", hashlib.sha256).digest()
    signature = hmac.new(k_signing, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={ak}/{scope}, SignedHeaders={signed}, Signature={signature}"


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _handle(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.requests.append({
            "method": method, "path": self.path, "body": body,
            "headers": {k.lower(): v for k, v in self.headers.items()}})
        status = self.server.responses.pop(0) if self.server.responses else 200
        if method == "PUT" and status == 200:
            self.server.objects[self.path] = body
        payload = self.server.objects.get(self.path, b"") if method == "GET" and status == 200 else b""
        self.send_response(status)
        if method == "PUT" and status == 200:
            etag = self.server.etags.pop(0) if self.server.etags else hashlib.md5(body).hexdigest()
            self.send_header("ETag", f'"{etag}"')
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        if payload:
            self.wfile.write(payload)
        self.close_connection = True

    def do_PUT(self):
        self._handle("PUT")

    def do_GET(self):
        self._handle("GET")

    def do_DELETE(self):
        self._handle("DELETE")


class ObsTestCase(EtlTestCase):
    def setUp(self):
        super().setUp()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.requests = []
        self.server.responses = []
        self.server.objects = {}
        self.server.etags = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.endpoint = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.sleeps = []
        self.client = self.make_client()

    def make_client(self, **kwargs):
        options = dict(endpoint=self.endpoint, bucket="soff-team15-data", prefix="dev/b/",
                       access_key="AKTEST", secret_key="SKTEST", region="cn-north-4",
                       now=lambda: FIXED_NOW, sleep=self.sleeps.append)
        options.update(kwargs)
        return ObsClient(**options)

    def put_paper_task(self, rows=None, batch_size=100):
        src = write_source(self.dir, "papers", rows or [paper("P1", "Title", "10.1000/1")])
        manifest = write_manifest(self.dir, [src])
        task_id = self.sched.create("admin", str(manifest), request_key="k1", batch_size=batch_size)
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        return task_id, manifest, src


class SigV4Tests(ObsTestCase):
    def test_put_signature_matches_independent_reference(self):
        key = "dev/b/raw/demo/v1/papers/" + "a" * 64 + ".jsonl"
        result = self.client.put_object(key, b"hello obs")
        req = self.server.requests[-1]
        self.assertEqual((req["method"], req["path"]), ("PUT", "/soff-team15-data/" + key))
        self.assertEqual(req["headers"]["x-amz-date"], "20261228T010203Z")
        self.assertEqual(req["headers"]["x-amz-content-sha256"], hashlib.sha256(b"hello obs").hexdigest())
        self.assertEqual(req["headers"]["authorization"], reference_authorization(
            "PUT", req["headers"]["host"], req["path"], hashlib.sha256(b"hello obs").hexdigest(),
            "20261228T010203Z", "AKTEST", "SKTEST", "cn-north-4"))
        self.assertEqual(req["body"], b"hello obs")
        self.assertEqual(result["etag"], hashlib.md5(b"hello obs").hexdigest())
        self.assertEqual(result["sha256"], hashlib.sha256(b"hello obs").hexdigest())
        self.assertEqual(result["bytes"], 9)

    def test_session_token_is_sent_and_signed(self):
        client = self.make_client(session_token="TOKEN-123")
        key = "dev/b/batches/T1/batch-000001.json"
        client.put_object(key, b"{}")
        req = self.server.requests[-1]
        self.assertEqual(req["headers"]["x-amz-security-token"], "TOKEN-123")
        self.assertEqual(req["headers"]["authorization"], reference_authorization(
            "PUT", req["headers"]["host"], req["path"], hashlib.sha256(b"{}").hexdigest(),
            "20261228T010203Z", "AKTEST", "SKTEST", "cn-north-4", token="TOKEN-123"))
        self.assertIn("x-amz-security-token", req["headers"]["authorization"])

    def test_get_and_delete_roundtrip(self):
        key = "dev/b/raw/demo/v1/papers/" + "b" * 64 + ".jsonl"
        self.client.put_object(key, b"round trip")
        self.assertEqual(self.client.get_object(key), b"round trip")
        self.assertEqual(self.server.requests[-1]["method"], "GET")
        self.assertIsNone(self.client.delete_object(key))
        self.assertEqual(self.server.requests[-1]["method"], "DELETE")
        self.assertEqual(self.server.requests[-1]["path"], "/soff-team15-data/" + key)
        empty = hashlib.sha256(b"").hexdigest()
        self.assertEqual(self.server.requests[-1]["headers"]["x-amz-content-sha256"], empty)

    def test_etag_mismatch_fails_verification(self):
        self.server.etags.append("0" * 32)
        with self.assertRaises(ObsError) as ctx:
            self.client.put_object("dev/b/batches/T1/batch-000001.json", b"{}")
        self.assertEqual(ctx.exception.code, "OBS_VERIFY_FAILED")

    def test_retry_on_503_then_success(self):
        self.server.responses.extend([503, 503, 200])
        result = self.client.put_object("dev/b/batches/T1/batch-000001.json", b"{}")
        self.assertEqual(result["bytes"], 2)
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual(self.sleeps, [1, 2])

    def test_403_is_not_retried_and_message_has_no_secret(self):
        self.server.responses.extend([403])
        with self.assertRaises(ObsError) as ctx:
            self.client.put_object("dev/b/batches/T1/batch-000001.json", b"{}")
        self.assertEqual(ctx.exception.code, "OBS_ACCESS_DENIED")
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.sleeps, [])
        self.assertNotIn("SKTEST", str(ctx.exception))
        self.assertNotIn("AKTEST", str(ctx.exception))

    def test_client_repr_hides_credentials(self):
        self.assertNotIn("SKTEST", repr(self.client))
        self.assertNotIn("AKTEST", repr(self.client))

    def test_put_file_streams_large_content(self):
        path = self.dir / "big.bin"
        payload = os.urandom(2 * 1024 * 1024 + 123)
        path.write_bytes(payload)
        result = self.client.put_file("dev/b/backups/b/20261228T010203Z.sqlite3", path)
        self.assertEqual(self.server.requests[-1]["body"], payload)
        self.assertEqual(result["bytes"], len(payload))
        self.assertEqual(result["sha256"], hashlib.sha256(payload).hexdigest())


class KeyTests(unittest.TestCase):
    def test_key_validation_rejects_escape_and_foreign_prefix(self):
        for key in ("/dev/b/x", "dev/a/x", "dev/b/../a/x", "dev/b/a//b", "dev/b/", "dev/b/a\\b",
                    "dev/b/a\x01b", "", "dev/b/./a"):
            with self.subTest(key=key):
                with self.assertRaises(ObsError) as ctx:
                    validate_key("dev/b/", key)
                self.assertEqual(ctx.exception.code, "OBS_KEY_INVALID")

    def test_key_builders(self):
        sha = "c" * 64
        self.assertEqual(raw_key("dev/b/", "demo", 2, "papers", sha, "jsonl"),
                         f"dev/b/raw/demo/v2/papers/{sha}.jsonl")
        self.assertEqual(batch_key("dev/b/", "Tabc", 7), "dev/b/batches/Tabc/batch-000007.json")
        with self.assertRaises(ObsError):
            raw_key("dev/b/", "../a", 1, "papers", sha, "jsonl")
        with self.assertRaises(ObsError):
            batch_key("dev/b/", "T/../x", 1)


class UploadTests(ObsTestCase):
    def test_upload_source_files_keys_and_bytes(self):
        task_id, manifest, src = self.put_paper_task()
        from etl_b.sources import load_manifest
        results = upload_source_files(self.client, load_manifest(str(manifest)))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["key"], f"dev/b/raw/demo/v1/papers/{src['sha256']}.jsonl")
        self.assertEqual(self.server.requests[-1]["body"], (self.dir / "papers.jsonl").read_bytes())
        self.assertEqual(self.server.requests[-1]["headers"]["content-type"], "application/x-ndjson")

    def test_source_hash_mismatch_does_not_upload(self):
        task_id, manifest, src = self.put_paper_task()
        (self.dir / "papers.jsonl").write_text('{"id":"X","title":"changed"}\n', encoding="utf-8")
        from etl_b.sources import load_manifest
        with self.assertRaises(ObsError) as ctx:
            upload_source_files(self.client, load_manifest(str(manifest)))
        self.assertEqual(ctx.exception.code, "OBS_SOURCE_HASH_MISMATCH")
        self.assertEqual(self.server.requests, [])

    def test_upload_batch_receipts_contents(self):
        rows = [paper("P1", "One", "10.1000/1"), paper("P2", "Two", "10.1000/2")]
        task_id, _, _ = self.put_paper_task(rows, batch_size=1)
        results = upload_batch_receipts(self.client, self.sched.conn, task_id)
        self.assertEqual([r["key"] for r in results],
                         [f"dev/b/batches/{task_id}/batch-000001.json",
                          f"dev/b/batches/{task_id}/batch-000002.json"])
        first = json.loads(self.server.requests[0]["body"])
        second = json.loads(self.server.requests[1]["body"])
        self.assertEqual((first["task_id"], first["batch_no"], first["checkpoint"], first["counts"]["read"]),
                         (task_id, 1, 1, 1))
        self.assertEqual((second["batch_no"], second["checkpoint"], second["counts"]["read"]), (2, 2, 2))

    def test_backup_database_uploads_valid_sqlite(self):
        self.put_paper_task()
        result = backup_database(self.sched.conn, self.client, "b", now=FIXED_NOW)
        self.assertEqual(result["key"], "dev/b/backups/b/20261228T010203Z.sqlite3")
        data = self.client.get_object(result["key"])
        self.assertTrue(data.startswith(b"SQLite format 3\x00"))
        copy = self.dir / "downloaded.sqlite3"
        copy.write_bytes(data)
        conn = sqlite3.connect(str(copy))
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM work WHERE active=1").fetchone()[0], 1)
        finally:
            conn.close()
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())

    def test_upload_task_artifacts_and_cli(self):
        rows = [paper("P1", "One", "10.1000/1"), paper("P2", "Two", "10.1000/2")]
        task_id, manifest, src = self.put_paper_task(rows, batch_size=1)
        out = upload_task_artifacts(self.sched, task_id, self.client, raw=True, batches=True, backup=True,
                                    group="b", now=FIXED_NOW)
        self.assertEqual(len(out["raw"]), 1)
        self.assertEqual(len(out["batches"]), 2)
        self.assertEqual(out["backup"]["key"], "dev/b/backups/b/20261228T010203Z.sqlite3")

        env = {"APP_ENV": "development", "APP_GROUP": "b", "ETL_DB_PATH": self.db,
               "ETL_DATASET_VERSION": "soff-smoke-v1", "ETL_MANIFEST_SHA256": "a" * 64,
               "OBS_ENDPOINT": "https://obs.cn-north-4.myhuaweicloud.com", "OBS_BUCKET": "soff-team15-data",
               "OBS_PREFIX": "dev/b/"}
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(cli, "client_from_config", return_value=self.client), redirect_stdout(buf):
            code = cli.main(["obs-upload", task_id])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(len(payload["batches"]), 2)
        key = payload["batches"][0]["key"]
        target = self.dir / "readback.json"
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(cli, "client_from_config", return_value=self.client), redirect_stdout(buf):
            code = cli.main(["obs-get", key, str(target)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["batch_no"], 1)


class ConfigCredentialTests(unittest.TestCase):
    def base_env(self, **extra):
        env = {"APP_ENV": "development", "APP_GROUP": "b", "ETL_DB_PATH": "./var/b/etl.sqlite3",
               "ETL_DATASET_VERSION": "soff-smoke-v1", "ETL_MANIFEST_SHA256": "a" * 64,
               "OBS_ENDPOINT": "https://obs.cn-north-4.myhuaweicloud.com", "OBS_BUCKET": "soff-team15-data",
               "OBS_PREFIX": "dev/b/"}
        env.update(extra)
        return {k: v for k, v in env.items() if v is not None}

    def test_access_key_and_secret_must_come_together(self):
        with self.assertRaises(ConfigError):
            Config.from_env(self.base_env(OBS_ACCESS_KEY_ID="AKONLY"))
        with self.assertRaises(ConfigError):
            Config.from_env(self.base_env(OBS_SECRET_ACCESS_KEY="SKONLY"))

    def test_credentials_hidden_from_repr(self):
        cfg = Config.from_env(self.base_env(OBS_ACCESS_KEY_ID="AKTEST", OBS_SECRET_ACCESS_KEY="SKTEST",
                                            OBS_SECURITY_TOKEN="TOKTEST"))
        self.assertEqual((cfg.obs_access_key_id, cfg.obs_secret_access_key, cfg.obs_security_token),
                         ("AKTEST", "SKTEST", "TOKTEST"))
        self.assertNotIn("SKTEST", repr(cfg))
        self.assertNotIn("TOKTEST", repr(cfg))

    def test_client_from_config_errors(self):
        cfg = Config.from_env({"APP_ENV": "development", "APP_GROUP": "b", "ETL_DB_PATH": "./var/b/etl.sqlite3",
                               "ETL_DATASET_VERSION": "soff-smoke-v1", "ETL_MANIFEST_SHA256": "a" * 64})
        with self.assertRaises(ObsError) as ctx:
            client_from_config(cfg)
        self.assertEqual(ctx.exception.code, "OBS_NOT_CONFIGURED")
        cfg = Config.from_env(self.base_env())
        with self.assertRaises(ObsError) as ctx:
            client_from_config(cfg)
        self.assertEqual(ctx.exception.code, "OBS_CREDENTIALS_MISSING")


if __name__ == "__main__":
    unittest.main()
