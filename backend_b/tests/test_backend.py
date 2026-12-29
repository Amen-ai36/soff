import io
import json
import os
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend_b.app import create_app
from backend_b.catalog import fixture_items, publish
from backend_b.claims import expire_evidence
from backend_b.db import migrate, open_db, stamp
from backend_b.identity import add_user
from backend_b.import_etl import load
from etl_b.tasks import Scheduler
from etl_b.tests.helpers import paper, write_manifest, write_source

ORIGIN = "http://127.0.0.1:5173"
API = "/api/v1"
FIXTURE = Path(__file__).parents[2] / "frontend/src/api/mock/member08-fixture.json"


@unittest.skipUnless(os.environ.get("SOFF_TEST_DATABASE_URL"), "Provide a disposable PostgreSQL database.")
class BackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = os.environ["SOFF_TEST_DATABASE_URL"]
        schema = "b_test_" + secrets.token_hex(8)
        with open_db(base) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        cls.addClassCleanup(cls.drop_schema, base, schema)
        cls.dsn = make_conninfo(base, options="-csearch_path=" + schema)
        migrate(cls.dsn)
        migrate(cls.dsn)
        cls.password = secrets.token_urlsafe(20)
        with open_db(cls.dsn) as db:
            for user in ("owner", "other", "admin", "staff"):
                add_user(db, user, cls.password, "admin" if user in ("admin", "staff") else "user")
        cls.image = io.BytesIO()
        Image.new("RGB", (4, 4), "#225599").save(cls.image, "PNG")

    @classmethod
    def drop_schema(cls, base, schema):
        with open_db(base) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def setUp(self):
        self.app = create_app(self.dsn, ORIGIN, demo=True)
        self.app.testing = True
        self.app.logger.disabled = True
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.db_path = self.path / "test.sqlite3"
        with open_db(self.dsn) as db:
            db.execute("TRUNCATE audit, governance, display_selection, portal, claim_evidence, claim, evidence, "
                       "b_search_job, scholar, work, release, idempotency, rate_bucket, session")
        self.seed()

    def seed(self, mutate=lambda works: None):
        works, names = fixture_items(json.loads(FIXTURE.read_text(encoding="utf8")))
        mutate(works)
        with open_db(self.dsn) as db:
            return publish(db, works, stamp(), scholar_names=names)[0]

    def login(self, client, username, browser=False):
        prefix = "/b/session" if browser else "/auth/session"
        beginning = client.get(API + prefix)
        self.assertEqual(beginning.status_code, 200)
        cookie = beginning.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        response = self.write(client, "POST", prefix, {"username": username, "password": self.password},
                              beginning.json["csrf_token"], 200)
        self.assertNotEqual(response.headers["Set-Cookie"], cookie)
        return response.json["csrf_token"]

    def write(self, client, method, path, data, token, expected, origin=ORIGIN):
        result = client.open(API + path, method=method, json=data,
                             headers={"Origin": origin, "X-CSRF-Token": token})
        self.assertEqual(result.status_code, expected, result.get_data(as_text=True))
        return result

    def material(self, client, token, key="upload", payload=None, expected=202):
        image = self.image.getvalue() if payload is None else payload
        response = client.post(API + "/private/evidence",
                               data={"file": (io.BytesIO(image), "material.png"), "request_key": key},
                               headers={"Origin": ORIGIN, "X-CSRF-Token": token})
        self.assertEqual(response.status_code, expected, response.get_data(as_text=True))
        return response.json.get("evidence_id")

    def claim(self, client, token, sid="A01"):
        attachment = self.material(client, token)
        body = {"scholar_id": sid, "evidence_refs": [attachment], "request_key": "apply"}
        row = self.write(client, "POST", "/claims", body, token, 201).json
        return row["application_id"], attachment, body

    def reviewed(self, client, token, cid, decision="APPROVED", key="review"):
        data = {"decision": decision, "reason": "Reviewed sample evidence.", "expected_version": 1, "request_key": key}
        return self.write(client, "POST", f"/admin/claims/{cid}/reviews", data, token, 200).json

    def test_private_store_permissions_hold_expiry_integrity_and_replay(self):
        from unittest.mock import Mock
        from etl_b.obs import ObsError
        obs = Mock()
        obs.prefix = "dev/b/evidence/"
        app = create_app(self.dsn, ORIGIN, demo=True, evidence_store=obs)
        app.testing = True
        owner, other = app.test_client(), app.test_client()
        csrf = self.login(owner, "owner")
        self.login(other, "other")
        obs.put_object.side_effect = ObsError("DENIED", "internal")
        self.material(owner, csrf, expected=503)
        obs.put_object.side_effect = None
        obs.get_object.return_value = self.image.getvalue()
        eid = self.material(owner, csrf)
        self.assertEqual(self.material(owner, csrf), eid)
        self.assertEqual(obs.put_object.call_count, 2)
        path = API + "/private/evidence/" + eid + "/content"
        self.assertEqual(other.get(path).status_code, 404)
        self.assertEqual(owner.get(path).data, self.image.getvalue())
        obs.get_object.return_value = b"corruption"
        self.assertEqual(owner.get(path).status_code, 503)
        with open_db(self.dsn) as db:
            row = db.execute("SELECT * FROM evidence WHERE id=%s", (eid,)).fetchone()
            self.assertIsNone(row["payload"])
            self.assertEqual(len(row["object_digest"]), 64)
            db.execute("UPDATE evidence SET hold_reason='appeal',created_at=now()-interval '31 days'")
            self.assertEqual(expire_evidence(db, obs), 0)
            db.execute("UPDATE evidence SET hold_reason=NULL")
            self.assertEqual(expire_evidence(db, obs), 1)
            self.assertEqual(expire_evidence(db, obs), 0)
        obs.delete_object.assert_called_once_with(obs.prefix + eid)
        self.assertEqual(owner.get(path).status_code, 404)
        with open_db(self.dsn) as db:
            db.execute("UPDATE b_object_receipt SET created_at=now()-interval '25 hours'")
            self.assertEqual(expire_evidence(db, obs), 0)
            self.assertEqual(db.execute("SELECT count(*) n FROM b_object_receipt").fetchone()["n"], 0)
        self.assertEqual(obs.delete_object.call_count, 2)

    def test_public_search_rejects_unknown_parameters(self):
        c = self.app.test_client()
        for route, key in (("works", "unexpected"), ("works", "name"), ("scholars", "q")):
            with self.subTest(route=route, key=key):
                response = c.get(f"{API}/{route}?{key}=unexpected")
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json["code"], "INVALID_INPUT")
                self.assertEqual(response.json["field_errors"][0]["field"], key)
        self.assertEqual(c.get(API + "/works?type=paper&type=award").status_code, 200)

    def test_catalog_filters_pagination_shared_version_and_counts(self):
        c = self.app.test_client()
        first = c.get(API + "/works?q=Ｇｒａｐｈ&page_size=1").json
        self.assertEqual(first["items"][0]["work_id"], "W01")
        self.assertTrue(first["items"][0]["simulation"])
        page = c.get(API + "/works", query_string={"q": "graph", "page": 2, "page_size": 1,
                                                   "query_context": first["query_context"]})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json["data_version"], first["data_version"])
        stats = c.get(API + "/statistics/distributions?dimension=institution").json
        self.assertEqual(stats["data_version"], page.json["data_version"])
        self.assertEqual(stats["denominator"], 4)
        edge = c.get(API + "/statistics/cooperations?edge_limit=1").json["edges"][0]
        self.assertEqual(len(edge["supporting_work_ids"]), edge["weight"])
        self.assertEqual(c.get(API + "/works", query_string={"q": "a" * 201}).status_code, 400)
        self.assertEqual(c.get(API + "/works?year_from=2025&year_to=2020").status_code, 400)
        self.assertEqual(c.get(API + "/works?q=graph%20unmatched").json["total"], 0)
        changed = self.seed(lambda items: items[0].update(title="Updated Graph"))
        self.assertNotEqual(first["data_version"], changed)
        stale = c.get(API + "/works", query_string={"q": "graph", "query_context": first["query_context"]})
        self.assertEqual((stale.status_code, stale.json["code"]), (409, "QUERY_CONTEXT_EXPIRED"))
        self.assertEqual(c.get(API + "/works/W01").json["version"], 2)

    def test_login_rotation_csrf_logout_and_access(self):
        client = self.app.test_client()
        before = client.get(API + "/auth/session").json
        self.write(client, "POST", "/auth/session", {"username": "owner", "password": self.password},
                   before["csrf_token"], 403, origin="http://localhost:5173")
        signed = self.write(client, "POST", "/auth/session", {"username": "owner", "password": self.password},
                            before["csrf_token"], 200)
        token = signed.json["csrf_token"]
        self.assertNotEqual(before["csrf_token"], token)
        self.assertEqual(client.get(API + "/b/admin/claims").status_code, 403)
        self.write(client, "DELETE", "/auth/session", None, before["csrf_token"], 403)
        self.write(client, "DELETE", "/auth/session", None, token, 204)
        self.assertFalse(client.get(API + "/auth/session").json["authenticated"])

    def test_material_claim_review_portal_governance_and_retention(self):
        owner, other, admin = (self.app.test_client() for _ in range(3))
        owner_token, other_token, admin_token = (
            self.login(c, n) for c, n in ((owner, "owner"), (other, "other"), (admin, "admin")))
        self.material(owner, owner_token, "bad", b"not an image", 400)
        cid, eid, data = self.claim(owner, owner_token)
        self.assertEqual(self.material(owner, owner_token), eid)
        self.assertEqual(self.write(owner, "POST", "/claims", data, owner_token, 201).json["application_id"], cid)
        self.write(owner, "POST", "/claims", {**data, "request_key": "different"}, owner_token, 409)
        self.write(other, "POST", "/claims", data, other_token, 400)
        self.assertEqual(other.get(API + "/claims/" + cid).status_code, 404)
        self.assertEqual(other.get(API + "/private/evidence/" + eid).status_code, 404)
        self.assertEqual(admin.get(API + "/private/evidence/" + eid + "/content").data, self.image.getvalue())
        approved = self.reviewed(admin, admin_token, cid)
        self.assertEqual(self.reviewed(admin, admin_token, cid), approved)
        edit = {"biography": "Integration verified", "expected_version": 1, "request_key": "bio"}
        self.write(other, "PATCH", "/me/portals/A01", edit, other_token, 403)
        m = self.write(owner, "PATCH", "/me/portals/A01", edit, owner_token, 200).json
        p = owner.get(API + "/scholars/A01/portal").json
        self.assertTrue(p["is_claimed"])
        self.assertEqual(p["biography"], edit["biography"])
        self.write(owner, "PUT", "/me/portals/A01/display-selections/W01",
                   {"visible": False, "expected_version": m["version"], "request_key": "hide"}, owner_token, 200)
        self.assertNotIn("W01", [w["work_id"] for w in owner.get(API + "/scholars/A01/portal").json["paper"]["items"]])
        self.assertEqual(owner.get(API + "/works/W01").status_code, 200)
        proposed = self.write(owner, "POST", "/governance-requests", {
            "work_id": "W01", "expected_version": 1, "reason": "Correction",
            "proposed_changes": {"title": "Proposed title"}, "request_key": "gov"}, owner_token, 201).json
        self.assertEqual(other.get(API + "/governance-requests/" + proposed["request_id"]).status_code, 404)
        self.assertEqual(owner.get(API + "/works/W01").json["title"], "Graph")
        with open_db(self.dsn) as db:
            db.execute("UPDATE claim SET decided_at=now()-interval '31 days' WHERE id=%s", (cid,))
            self.assertEqual(expire_evidence(db), 1)
        self.assertEqual(owner.get(API + "/private/evidence/" + eid + "/content").status_code, 404)

    def test_concurrent_grant_allows_one_winner_and_disallows_self_review(self):
        owner, other, admin, staff = (self.app.test_client() for _ in range(4))
        ot, xt, at, st = [self.login(c, n) for c, n in
                          ((owner, "owner"), (other, "other"), (admin, "admin"), (staff, "staff"))]
        cids = [self.claim(owner, ot)[0], self.claim(other, xt)[0]]
        own, _, _ = self.claim(admin, at, "A02")
        body = {"decision": "APPROVED", "reason": "Verified", "expected_version": 1, "request_key": "a"}
        self.write(admin, "POST", f"/admin/claims/{own}/reviews", body, at, 403)

        def approve(entry):
            client, token, cid = entry
            return client.post(API + f"/admin/claims/{cid}/reviews", json=body,
                               headers={"Origin": ORIGIN, "X-CSRF-Token": token}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(approve, [(admin, at, cids[0]), (staff, st, cids[1])]))
        self.assertEqual(sorted(statuses), [200, 409])
        with open_db(self.dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) n FROM portal").fetchone()["n"], 1)
            self.assertEqual(db.execute("SELECT count(*) n FROM audit WHERE operation='claim.review'").fetchone()["n"], 1)

    def test_etl_task_stop_receipt_and_snapshot_withdrawal(self):
        source = write_source(self.path, "sample", [paper("id-1", "ETL test", "10.5555/test")])
        manifest = write_manifest(self.path, [source])
        source_configuration = self.path / "configs.json"
        source_configuration.write_text(json.dumps({"test": manifest.name}), encoding="utf8")
        sched = Scheduler(str(self.db_path))
        self.addCleanup(sched.close)
        app = create_app(self.dsn, ORIGIN, demo=True, etl_path=self.db_path, sources_path=source_configuration)
        app.testing = True
        self.addCleanup(app.extensions["source_guard"].close)
        c = app.test_client()
        csrf = self.login(c, "admin")
        data = {"source_configuration_id": "test", "work_types": ["paper"], "request_key": "create"}
        task = self.write(c, "POST", "/admin/collection-tasks", data, csrf, 202)
        tid = task.json["task_id"]
        stop = {"expected_version": 1, "request_key": "stop"}
        cmd = self.write(c, "POST", f"/admin/collection-tasks/{tid}/stop-requests", stop, csrf, 202)
        again = self.write(c, "POST", f"/admin/collection-tasks/{tid}/stop-requests", stop, csrf, 202)
        self.assertEqual(cmd.json, again.json)
        self.assertEqual(c.get(cmd.headers["Location"]).json, cmd.json)
        self.assertEqual(c.get(task.headers["Location"]).json["state"], "STOPPED")
        self.write(c, "POST", f"/admin/collection-tasks/{tid}/retry-requests", stop, csrf, 409)
        self.write(c, "POST", "/admin/collection-tasks", {**data, "previous_task_id": tid, "request_key": "new"}, csrf, 202)
        self.assertEqual(sched.work_once(), "SUCCEEDED")
        items, updated, token = load(self.db_path)
        self.assertEqual((len(items), items[0]["simulated"], items[0]["type"]), (1, True, "paper"))
        with open_db(self.dsn) as db:
            rid, real, fake = publish(db, items, updated, token)
            self.assertEqual((real, fake), (0, 1))
        self.assertEqual(c.get("/ready").json["data_version"], rid)
        returned = c.get(API + "/works").json["items"][0]
        self.assertEqual(returned["title"], "ETL test")
        self.assertEqual(returned["sources"][0]["source_id"], "sample")
        self.assertEqual(returned["sources"][0]["source_url"], "https://example.invalid/sample")
        sched.conn.execute("UPDATE work SET active=0")
        self.assertEqual(c.get(API + "/works").status_code, 503)
        items, updated, token = load(self.db_path)
        self.assertEqual(items, [])
        with open_db(self.dsn) as db:
            publish(db, items, updated, token)
        self.assertEqual(c.get(API + "/works").json["total"], 0)

    def test_publish_gate_and_secure_production_cookie(self):
        app = create_app(self.dsn, "https://example.invalid")
        client = app.test_client()
        self.assertEqual(client.get("/ready").status_code, 503)
        self.assertEqual(client.get(API + "/works").status_code, 503)
        response = client.get(API + "/auth/session", base_url="https://example.invalid")
        self.assertIn("Secure", response.headers["Set-Cookie"])

    def test_rollback_in_isolated_schema(self):
        base = os.environ["SOFF_TEST_DATABASE_URL"]
        schema = "b_down_" + secrets.token_hex(8)
        with open_db(base) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(self.drop_schema, base, schema)
        dsn = make_conninfo(base, options="-csearch_path=" + schema)
        migrate(dsn)
        migrate(dsn, down=True)
        with open_db(dsn) as db:
            self.assertIsNone(db.execute("SELECT to_regclass('release') AS found").fetchone()["found"])
        migrate(dsn)
        with open_db(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) n FROM release").fetchone()["n"], 0)


if __name__ == "__main__":
    unittest.main()
