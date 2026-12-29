"""SPEC-M8-JOINT. Disposable database schemas only. No cloud endpoints."""
import json
import os
import secrets
import unittest
from unittest.mock import patch

from backend_b.app import create_app
from backend_b.catalog import available_version, publish, query_text
from backend_b.db import Problem, open_db, stamp
from backend_b.tests import test_cloud
from etl_b.tests.helpers import EtlTestCase, paper, write_manifest, write_source


class JointRules(unittest.TestCase):
    def test_metrics_refuse_partial_or_rate_limited_runs(self):
        from backend_b.tests.read_load import summarize
        good = [dict(query=i, ms=5.0, op=op, status=200, ok=True) for i in range(100)
                for op in ("search", "detail", "stats")]
        self.assertTrue(summarize(good, 300)["within_limits"])
        self.assertFalse(summarize(good[:-3], 300)["within_limits"])
        good[-1].update(status=429, ok=False)
        self.assertFalse(summarize(good, 300)["within_limits"])

    def test_private_obs_prefix(self):
        from backend_b.cloud import evidence_client
        config = dict(APP_GROUP="b", OBS_ENDPOINT="https://obs.cn-north-4.myhuaweicloud.com",
                      OBS_BUCKET="private-example", OBS_PREFIX="dev/b/", OBS_ACCESS_KEY_ID=secrets.token_hex(8),
                      OBS_SECRET_ACCESS_KEY=secrets.token_urlsafe())
        self.assertEqual(evidence_client(config).prefix, "dev/b/evidence/")
        for name, value in (("OBS_ENDPOINT", "http://example.invalid"), ("OBS_PREFIX", "dev/a/"),
                            ("OBS_PREFIX", "dev/b/datasets/"), ("OBS_SECRET_ACCESS_KEY", "")):
            with self.assertRaises(ValueError):
                evidence_client({**config, name: value})

    def test_raw_and_normalized_bound(self):
        for field in ("q", "name"):
            for value in ("x" * 200 + " ", "㍿" * 51):
                with self.assertRaises(Problem):
                    query_text(value, field)
            self.assertEqual(query_text("x" * 200, field), "x" * 200)

    def test_formal_gate(self):
        from backend_b.joint import require_scale
        require_scale({"real_count": 1000000, "simulated_count": 0}, True)
        for real, simulated in ((10000, 0), (999999, 0), (1000000, 1)):
            with self.assertRaises(ValueError):
                require_scale({"real_count": real, "simulated_count": simulated}, True)


@unittest.skipUnless(os.getenv("SOFF_TEST_DATABASE_URL"), "Disposable PostgreSQL required")
class JointFlow(EtlTestCase):
    def setUp(self):
        super().setUp()
        case = test_cloud.CloudTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.dsn = case.dsn

    def test_configured_limit(self):
        with open_db(self.dsn) as db:
            publish(db, [], stamp())
        with patch.dict(os.environ, SOFF_RATE_ANONYMOUS="1"):
            app = create_app(self.dsn, "http://localhost", demo=True)
        c = app.test_client()
        with patch("backend_b.identity.datetime") as dt:
            from datetime import datetime, timezone
            dt.now.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)
            self.assertEqual(c.get("/api/v1/works").status_code, 200)
            result = c.get("/api/v1/works")
        self.assertEqual(result.status_code, 429)
        self.assertEqual(result.headers["Retry-After"], "60")

    def test_shared_mapping_and_file_hashes(self):
        from backend_b.joint import verify_inputs, file_hash
        from etl_b.sources import load_manifest
        sources = [write_source(self.dir, name, [], simulated=False, work_type=name)
                   for name in ("paper", "project", "award", "patent")]
        raw = {"scope": "demo", "version": 1, "sources": sources, "dataset_version": "test"}
        common = self.dir / "manifest.json"
        common.write_text(json.dumps(raw), encoding="utf8")
        expected = file_hash(common)
        mapped = self.dir / "manifest-b.json"
        mapped.write_text(json.dumps(dict(raw, converted_from_manifest_sha256=expected)), encoding="utf8")
        manifest = load_manifest(mapped)
        verify_inputs(manifest, common, expected)
        with self.assertRaises(ValueError):
            verify_inputs(manifest, common, "a" * 64)
        manifest.sources[0].path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verify_inputs(manifest, common, expected)

    def test_pending_release_protects_downgrade(self):
        from backend_b.db import migrate
        from backend_b.joint import install_gate
        from psycopg.errors import RaiseException
        self.ingest(2)
        install_gate(self.db)
        self.stage()
        with self.assertRaises(RaiseException):
            migrate(self.dsn, down=True, cloud_only=True)
        with open_db(self.dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) n FROM b_search_job WHERE pending").fetchone()["n"], 1)

    def test_four_type_reconciliation_is_separate_from_scale(self):
        """Four synthetic unit fixtures exercising the real-only metadata path, never a scale result."""
        from backend_b.joint import file_hash, formal_report, install_gate, reconcile_source
        from backend_b.catalog import upstream_release
        from backend_b.import_etl import iter_works
        from backend_b.joint import gate_token, outbox_checkpoint
        examples = {
            "paper": dict(doi="10.5555/demo"),
            "project": dict(funder="fixture", funder_award_id="1"),
            "patent": dict(publication_number="EP1234567A1"),
            "award": dict(notice_id="fixture", category="test", award_year=2020, award_no="1"),
        }
        sources = [write_source(self.dir, k, [paper(k, "Test " + k, **v)], simulated=False, work_type=k)
                   for k, v in examples.items()]
        raw = dict(scope="fixture", version=1, sources=sources, dataset_version="test")
        common = self.dir / "manifest.json"
        common.write_text(json.dumps(raw), encoding="utf8")
        mapped = self.dir / "manifest-b.json"
        mapped.write_text(json.dumps(dict(raw, converted_from_manifest_sha256=file_hash(common))), encoding="utf8")
        frozen = common, file_hash(common), file_hash(mapped)
        install_gate(self.db)
        self.assertEqual(self.run_all(mapped)[1], "SUCCEEDED")
        source = self.sched.conn
        row, token = upstream_release(source)
        with open_db(self.dsn) as db:
            rid, real, simulated = publish(db, iter_works(source, row), stamp(), "real:" + gate_token(source) + token,
                                           checkpoint=outbox_checkpoint(source, row))
            self.assertEqual((real, simulated), (4, 0))
            # Stub the index receipt for this source-side unit test. Real CSS is covered separately.
            db.execute("UPDATE b_search_job SET indexed_at=now(),pending=false WHERE release_id=%s", (rid,))
            db.execute("UPDATE release SET active=true WHERE id=%s", (rid,))
            version = available_version(db)
            self.assertEqual(reconcile_source(db, self.db, version, *frozen)["types"], dict.fromkeys(examples, 1))
            with self.assertRaises(ValueError):
                formal_report(db, self.db, version, *frozen)
            db.execute("UPDATE work SET id='other' WHERE payload->>'type'='patent'")
            with self.assertRaises(ValueError):
                reconcile_source(db, self.db, version, *frozen)

    def test_rollback_and_delete_revoke_the_right_snapshot(self):
        from backend_b.joint import install_gate, gate_token
        self.ingest(2)
        install_gate(self.db)
        source = self.sched.conn
        before = gate_token(source)
        source.execute("BEGIN")
        source.execute("UPDATE observation SET withdrawn=1")
        self.assertNotEqual(gate_token(source), before)
        source.rollback()
        self.assertEqual(gate_token(source), before)
        source.execute("UPDATE work SET public_fields='[]'")
        changed = gate_token(source)
        self.assertNotEqual(changed, before)
        source.execute("DELETE FROM observation")
        self.assertNotEqual(gate_token(source), changed)

    def test_failed_frozen_source_check_precedes_publication(self):
        from backend_b.joint import consume, install_gate
        install_gate(self.db)
        self.ingest(2)
        with self.assertRaises(ValueError), open_db(self.dsn) as db:
            consume(db, self.db, formal=True)
        with open_db(self.dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) n FROM release").fetchone()["n"], 0)

    def ingest(self, n):
        src = write_source(self.dir, "sample", [paper(f"id-{i}", f"Graph {i}", f"10.1234/t{i}") for i in range(n)])
        manifest = write_manifest(self.dir, [src], version=n)
        self.assertEqual(self.run_all(manifest, key=f"job-{n}")[1], "SUCCEEDED")

    def stage(self):
        from backend_b.joint import consume
        with open_db(self.dsn) as db:
            return consume(db, self.db, real_only=False)

    def test_wrong_epoch_or_missing_outbox_cannot_publish(self):
        from backend_b.joint import install_gate
        self.ingest(2)
        install_gate(self.db)
        install_gate(self.db)
        self.sched.conn.execute("UPDATE outbox SET epoch=999")
        with self.assertRaises(ValueError):
            self.stage()
        self.sched.conn.execute("UPDATE outbox SET epoch=version_id")
        self.sched.conn.execute("DELETE FROM outbox WHERE id=1")
        with self.assertRaises(ValueError):
            self.stage()

    @unittest.skipUnless(os.getenv("SOFF_TEST_ES_PORT"), "Loopback Elasticsearch required")
    def test_consumption_replay_failure_recovery_and_withdrawal(self):
        from backend_b.joint import install_gate
        install_gate(self.db)
        css = test_cloud.local_search()
        self.addCleanup(test_cloud.clean_local, css)
        self.ingest(2)
        first = self.stage()
        self.assertEqual(self.stage(), first)
        app = create_app(self.dsn, "http://localhost", demo=True, etl_path=self.db, search_client=css)
        guard = app.extensions["source_guard"]
        self.addCleanup(guard.close)
        client = app.test_client()

        def sync():
            with open_db(self.dsn) as db:
                return css.sync(db, guard, min_real=0)

        self.assertEqual(client.get("/ready").status_code, 503)
        self.assertEqual(sync(), first[0])
        self.assertEqual(self.stage(), first)
        page = client.get("/api/v1/works").json
        self.assertEqual(page["total"], 2)
        self.ingest(3)
        second = self.stage()
        before = css.targets()
        with patch.object(css, "send_batch", return_value=None), self.assertRaises(Problem):
            sync()
        self.assertEqual(css.targets(), before)
        with open_db(self.dsn) as db:
            self.assertEqual(available_version(db)["id"], first[0])
        self.assertEqual(client.get("/api/v1/works").json["total"], 2)
        self.assertEqual(sync(), second[0])
        self.assertEqual(client.get("/api/v1/works", query_string={
            "query_context": page["query_context"]}).status_code, 409)
        self.assertEqual(client.get("/api/v1/works").json["total"], 3)
        wid = page["items"][0]["work_id"]
        detail = "/api/v1/works/" + wid
        stats = "/api/v1/statistics/distributions?dimension=type"
        from backend_b import catalog
        original = catalog.one

        def withdraw_during_read(*args):
            value = original(*args)
            self.sched.conn.execute("UPDATE work SET active=0 WHERE work_id=?", (wid,))
            return value

        with patch.object(catalog, "one", side_effect=withdraw_during_read):
            self.assertEqual(client.get(detail).status_code, 503)
        for url in (detail, "/api/v1/works", stats, "/ready"):
            self.assertEqual(client.get(url).status_code, 503)
        third = self.stage()
        self.assertEqual(sync(), third[0])
        self.assertEqual(client.get(detail).status_code, 404)
        self.assertEqual(client.get(stats).json["denominator"], 2)
        self.assertEqual(client.get("/api/v1/works").json["total"], 2)
        self.assertEqual(self.stage(), third)
        with open_db(self.dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) n FROM release").fetchone()["n"], 3)
