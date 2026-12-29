"""Opt-in, local disposable PostgreSQL cluster only. Creates random NOLOGIN roles."""
import io
import os
from pathlib import Path
import secrets
import unittest
from contextlib import closing
from unittest.mock import Mock

from PIL import Image
from psycopg import sql, errors
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from backend_b.app import create_app
from backend_b.catalog import SourceGuard
from backend_b.claims import expire_evidence
from backend_b.db import migrate, open_db
from backend_b.identity import add_user
from backend_b.joint import consume, install_gate
from backend_b.tests.test_cloud import clean_local, local_search
from etl_b.tests.helpers import EtlTestCase, paper, write_manifest, write_source


@unittest.skipUnless(os.getenv("SOFF_TEST_CREATE_ROLES") == "1" and os.getenv("SOFF_TEST_ES_PORT")
                     and os.getenv("SOFF_TEST_DATABASE_URL"),
                     "Requires an isolated local cluster and explicit role creation")
class RoleTests(EtlTestCase):
    def test_migration_and_separated_roles(self):
        super_dsn = os.environ["SOFF_TEST_DATABASE_URL"]
        config = conninfo_to_dict(super_dsn)
        if (config.get("host") != "127.0.0.1" or config.get("hostaddr", "127.0.0.1") != "127.0.0.1"
                or "service" in config or "options" in config or os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE")):
            self.fail("Only an explicit local test cluster is allowed.")
        schema = "m8_acl_" + secrets.token_hex(7)
        roles = {key: schema + "_" + key for key in ("owner", "web", "publisher", "indexer")}
        with open_db(super_dsn) as db:
            self.assertEqual(db.execute("SELECT host(inet_server_addr()) AS ip").fetchone()["ip"], "127.0.0.1")
            for role in roles.values():
                db.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
            db.execute(sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                sql.Identifier(schema), sql.Identifier(roles["owner"])))
            for role in roles.values():
                db.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(schema), sql.Identifier(role)))
        self.addCleanup(self.drop_roles, super_dsn, schema, roles)
        dsns = {key: make_conninfo(super_dsn, options=f"-csearch_path={schema} -crole={role}")
                for key, role in roles.items()}
        owner = dsns["owner"]
        migrate(owner)
        migrate(owner, down=True)
        migrate(owner)
        password = secrets.token_urlsafe(20)
        with open_db(owner) as db:
            add_user(db, "demo", password, "user")
            add_user(db, "reviewer", password, "admin")
            db.commit()
            db.autocommit = True
            script = (Path(__file__).parents[1] / "permissions.sql").read_text("utf-8")
            for key, role in roles.items():
                script = script.replace(':"' + key + '"', sql.Identifier(role).as_string(db))
            db.execute(script)
        for key, dsn in dsns.items():
            with open_db(dsn) as db:
                who = db.execute("SELECT current_user AS name,rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()
                self.assertEqual(who, {"name": roles[key], "rolsuper": False})
        paper_row = paper("id", "Release", "10.5555/demo", authors=[{"name": "Test Author"}])
        source = write_source(self.dir, "demo", [paper_row])
        self.assertEqual(self.run_all(write_manifest(self.dir, [source]))[1], "SUCCEEDED")
        install_gate(self.db)
        with open_db(dsns["publisher"]) as db:
            version = consume(db, self.db, real_only=False)[0]
        css = local_search()
        self.addCleanup(clean_local, css)
        with closing(SourceGuard(self.db)) as guard, open_db(dsns["indexer"]) as db:
            self.assertEqual(css.sync(db, guard, min_real=0), version)
        obs = Mock(prefix="dev/b/evidence/")
        app = create_app(dsns["web"], "http://localhost", demo=True, etl_path=self.db, search_client=css,
                         evidence_store=obs)
        self.addCleanup(app.extensions["source_guard"].close)
        app.testing = True
        c = app.test_client()
        self.assertEqual(c.get("/ready").json["data_version"], version)
        self.assertEqual(c.get("/api/v1/works?q=release").json["total"], 1)
        self.assertEqual(c.get("/api/v1/statistics/distributions?dimension=type").json["denominator"], 1)

        def login(client, username):
            url = "/api/v1/auth/session"
            headers = {"Origin": "http://localhost", "X-CSRF-Token": client.get(url).json["csrf_token"]}
            result = client.post(url, headers=headers, json={"username": username, "password": password})
            self.assertTrue(result.json["authenticated"])
            headers["X-CSRF-Token"] = result.json["csrf_token"]
            return headers

        headers = login(c, "demo")
        image = io.BytesIO()
        Image.new("RGB", (4, 4)).save(image, "PNG")
        obs.get_object.return_value = image.getvalue()
        image.seek(0)
        proof = c.post("/api/v1/private/evidence", headers=headers,
                       data={"file": (image, "example.png"), "request_key": "proof"})
        self.assertEqual(proof.status_code, 202)
        eid = proof.json["evidence_id"]
        sid = c.get("/api/v1/works").json["items"][0]["scholar_ids"][0]
        claim = c.post("/api/v1/claims", headers=headers,
                       json={"scholar_id": sid, "evidence_refs": [eid], "request_key": "claim"})
        self.assertEqual(claim.status_code, 201)
        reviewer = app.test_client()
        review_headers = login(reviewer, "reviewer")
        self.assertEqual(reviewer.get(f"/api/v1/private/evidence/{eid}/content").status_code, 200)
        review = reviewer.post(f"/api/v1/admin/claims/{claim.json['application_id']}/reviews",
                               headers=review_headers, json={"decision": "APPROVED", "reason": "Test",
                                                            "expected_version": 1, "request_key": "review"})
        self.assertEqual(review.status_code, 200)
        self.assertTrue(c.get(f"/api/v1/scholars/{sid}/portal").json["is_claimed"])
        with open_db(owner) as db:
            db.execute("UPDATE claim SET decided_at=now()-interval '31 days'")
        with open_db(dsns["web"]) as db:
            self.assertEqual(expire_evidence(db, obs), 1)
        obs.delete_object.assert_called_once_with(obs.prefix + eid)
        for key, statement in (("web", "UPDATE release SET active=false"),
                               ("web", "UPDATE b_search_job SET pending=true"),
                               ("web", "UPDATE evidence SET hold_reason=NULL"),
                               ("publisher", "SELECT * FROM evidence"),
                               ("publisher", "UPDATE release SET active=false"),
                               ("indexer", "SELECT * FROM account"),
                               ("indexer", "UPDATE work SET payload='{}'")):
            with self.subTest(role=key, statement=statement):
                with self.assertRaises(errors.InsufficientPrivilege), open_db(dsns[key]) as db:
                    db.execute(statement)
        migrate(owner, down=True, cloud_only=True)
        with open_db(owner) as db:
            self.assertEqual(db.execute("SELECT id FROM release WHERE active").fetchone()["id"], version)
            self.assertEqual(db.execute("SELECT count(*) n FROM work").fetchone()["n"], 1)
        migrate(owner)
        with open_db(owner) as db:
            self.assertEqual(db.execute("SELECT release_id FROM b_search_job").fetchone()["release_id"], version)

    @staticmethod
    def drop_roles(dsn, schema, roles):
        with open_db(dsn) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
            for role in roles.values():
                db.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
