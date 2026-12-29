"""SPEC-M8-CLOUD. Real services are opt-in, loopback ES, isolated database schema."""
import json
import os
import secrets
import unittest
from pathlib import Path

from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend_b.app import create_app
from backend_b.catalog import fixture_items, publish
from backend_b.db import migrate, open_db, stamp

ROOT = Path(__file__).resolve().parents[2]
MAPPING = ROOT / "docs/contributions/member-08/component-design/data/elasticsearch-mapping.json"


class MappingTests(unittest.TestCase):
    def test_preflight_does_not_print_or_connect_with_missing_credentials(self):
        from unittest.mock import patch
        from backend_b.cloud import preflight
        with patch("backend_b.db.open_db") as connect:
            checks = preflight({"APP_GROUP": "b", "PGUSER": "root"})
            connect.assert_not_called()
        self.assertTrue(checks["b_group"])
        self.assertFalse(checks["css_config"])
        self.assertFalse(checks["rds_tls_web_role"])
        self.assertTrue(all(type(v) is bool for v in checks.values()))

    def test_service_configuration(self):
        from backend_b.cloud import database_url, search_client
        from psycopg.conninfo import conninfo_to_dict
        from unittest.mock import patch
        env = {"APP_GROUP": "b", "PGHOST": "db.invalid", "PGPORT": "5432", "PGSSLMODE": "verify-full",
               "PGUSER": "reader", "PGDATABASE": "soff_b", "PGSSLROOTCERT": "ca.pem",
               "ELASTICSEARCH_URL": "https://search.invalid:9200", "ELASTICSEARCH_INDEX_PREFIX": "soff-dev-b",
               "ELASTICSEARCH_USERNAME": "reader", "ELASTICSEARCH_PASSWORD": secrets.token_urlsafe(),
               "SSL_CERT_FILE": "css.pem"}
        self.assertEqual(conninfo_to_dict(database_url(env))["dbname"], "soff_b")
        for key, value in (("APP_GROUP", "a"), ("PGUSER", "root"), ("PGDATABASE", "soff_a"),
                           ("PGDATABASE", "soff_b_sample"), ("PGSSLMODE", "require"),
                           ("PGSSLROOTCERT", ""), ("PGCONNECT_TIMEOUT", "0")):
            with self.assertRaises(ValueError):
                database_url({**env, key: value})
        with patch("backend_b.css.ssl.create_default_context") as ctx:
            self.assertEqual(search_client(env).alias, "soff-dev-b-m8-current")
            ctx.assert_called_once_with(cafile="css.pem")
            self.assertEqual(search_client({**env, "SOFF_CSS_SLOT": "joint"}).alias, "soff-dev-b-m8-joint-current")
            with self.assertRaises(ValueError):
                search_client({**env, "SOFF_CSS_SLOT": "../bad"})
        for key, value in (("APP_GROUP", "a"), ("ELASTICSEARCH_USERNAME", "admin"),
                           ("ELASTICSEARCH_INDEX_PREFIX", "soff-dev-a"), ("ELASTICSEARCH_URL", "http://a.invalid")):
            with self.assertRaises(ValueError):
                search_client({**env, key: value})

    def test_css_710_keyword_mapping(self):
        props = json.loads(MAPPING.read_text(encoding="utf8"))["mappings"]["properties"]
        for field in ("title_norm", "keywords_norm", "abstract_norm"):
            self.assertEqual(props[field]["type"], "keyword")


@unittest.skipUnless(os.environ.get("SOFF_TEST_DATABASE_URL"), "Needs a disposable PostgreSQL database")
class CloudTests(unittest.TestCase):
    def setUp(self):
        base = os.environ["SOFF_TEST_DATABASE_URL"]
        schema = "m8_cloud_" + secrets.token_hex(6)
        with open_db(base) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(self.drop, base, schema)
        self.dsn = make_conninfo(base, options="-csearch_path=" + schema)
        migrate(self.dsn)
        fixture = ROOT / "frontend/src/api/mock/member08-fixture.json"
        self.items, self.names = fixture_items(json.loads(fixture.read_text(encoding="utf8")))

    @staticmethod
    def drop(base, schema):
        with open_db(base) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def test_single_pass(self):
        with open_db(self.dsn) as db:
            rid, real, simulated = publish(db, iter(self.items), stamp(), "sample", self.names)
            self.assertEqual((real, simulated), (0, 4))
            self.assertEqual(db.execute("SELECT count(*) n FROM work").fetchone()["n"], 4)
            self.assertEqual(publish(db, iter(()), stamp(), "sample"), (rid, 0, 4))

    def test_sql_filters_facets_and_scholars(self):
        with open_db(self.dsn) as db:
            publish(db, self.items, stamp())
        c = create_app(self.dsn, "http://localhost", demo=True).test_client()
        self.assertEqual(c.get("/api/v1/works?page=2").status_code, 400)
        self.assertEqual(c.get("/api/v1/scholars?page=2").status_code, 400)
        self.assertEqual(c.get("/api/v1/b/scholars?name=示例学者甲").json["items"][0]["id"], "A01")
        self.assertEqual(c.get("/api/v1/b/facets").json["fields"][0]["id"], "F01")
        self.assertEqual(c.get("/api/v1/b/stats/types").json["denominator"], 4)
        self.assertEqual(c.get("/api/v1/b/stats/fields?institution_ids=I01").json["denominator"], 2)
        hotspots = c.get("/api/v1/b/stats/hotspots").json
        self.assertEqual(hotspots["unknown_count"], 1)
        self.assertEqual(hotspots["years"][-1]["rows"][0]["delta"], 0)
        self.assertEqual(c.get("/api/v1/statistics/hotspots").json["items"][-1]["delta_previous_year"], 0)
        self.assertEqual(c.get("/api/v1/b/stats/collaborations").json["edges"][0]["weight"], 2)
        self.assertEqual(c.get("/api/v1/statistics/distributions?dimension=field&year_from=2999").json["groups"], [])

    def test_rollback_retains_release(self):
        with open_db(self.dsn) as db:
            rid = publish(db, self.items, stamp())[0]
        migrate(self.dsn, down=True, cloud_only=True)
        with open_db(self.dsn) as db:
            self.assertEqual(db.execute("SELECT id FROM release WHERE active").fetchone()["id"], rid)
            self.assertIsNone(db.execute("SELECT to_regclass('b_search_job') x").fetchone()["x"])
        migrate(self.dsn)
        with open_db(self.dsn) as db:
            self.assertEqual(db.execute("SELECT release_id FROM b_search_job").fetchone()["release_id"], rid)

    def test_failed_batch_does_not_supersede_active(self):
        import psycopg
        with open_db(self.dsn) as db:
            rid = publish(db, self.items, stamp(), batch_size=1)[0]
        with self.assertRaises(psycopg.errors.UniqueViolation), open_db(self.dsn) as db:
            publish(db, self.items * 2, stamp(), batch_size=2)
        with self.assertRaises(ValueError), open_db(self.dsn) as db:
            publish(db, iter([]), stamp(), "real:empty", min_real=10000)
        with open_db(self.dsn) as db:
            self.assertEqual(db.execute("SELECT id FROM release").fetchall(), [{"id": rid}])

    @unittest.skipUnless(os.environ.get("SOFF_TEST_ES_PORT"), "Local Elasticsearch not configured")
    def test_elasticsearch_710(self):
        from unittest.mock import patch
        from backend_b.db import Problem
        css = local_search()
        self.addCleanup(clean_local, css)
        self.items[1]["abstract"] = "字" * 7999 + "边界*?\\全角"
        self.items[2]["title"] = "ＡＢＣ中文"
        self.items[2]["year"] = None
        with open_db(self.dsn) as db:
            rid = publish(db, self.items, stamp(), batch_size=2)[0]
        def client(search):
            app = create_app(self.dsn, "http://localhost", demo=True, search_client=search)
            app.testing = True
            c = app.test_client()
            c.environ_base["REMOTE_ADDR"] = "127.0.0.2" if search else "127.0.0.3"
            return c
        plain, cloud = client(None), client(css)
        self.assertEqual(cloud.get("/ready").status_code, 503)
        with open_db(self.dsn) as db:
            self.assertEqual(css.sync(db, None, batch_size=2), rid)
        self.assertEqual(cloud.get("/ready").json["data_version"], rid)
        with open_db(self.dsn) as db:
            self.assertEqual(css.sync(db, None), rid)
        for q in ("graph", "ABC中", "中文", "字边界*?\\全", "*", "?", "graph edge",
                  "Ｇｒａｐｈ", "nothing", "", "图", "Graph Graph"):
            for order in ("relevance", "year_asc", "year_desc"):
                args = {"q": q, "sort": order}
                a = plain.get("/api/v1/works", query_string=args)
                b = cloud.get("/api/v1/works", query_string=args)
                self.assertEqual(a.status_code, 200, a.json)
                self.assertEqual(a.json, b.json, args)
        for args in ({"type": "paper", "year_from": "2020"}, {"institution_ids": "I01"},
                     {"field_ids": "F01"}, {"year_to": "2023"}):
            self.assertEqual(plain.get("/api/v1/works", query_string=args).json,
                             cloud.get("/api/v1/works", query_string=args).json)
        from backend_b.catalog import available_version
        with open_db(self.dsn) as db:
            version = available_version(db)
            css.check(db, version)
            css.reconcile(db, version["css_index"], version)
        first = cloud.get("/api/v1/works?page_size=1").json
        next_page = cloud.get("/api/v1/works?page_size=1&page=2&query_context=" + first["query_context"])
        self.assertNotEqual(first["items"][0]["work_id"], next_page.json["items"][0]["work_id"])
        before = css.targets()
        with open_db(self.dsn) as db:
            publish(db, self.items[1:], stamp())
        self.assertEqual(cloud.get("/ready").status_code, 503)
        with patch.object(css, "send_batch", return_value=None):
            with self.assertRaises(Problem), open_db(self.dsn) as db:
                css.sync(db, None)
        self.assertEqual(css.targets(), before)
        with patch.object(css, "send_batch", side_effect=Problem(503, "TEST", "failure")):
            with self.assertRaises(Problem), open_db(self.dsn) as db:
                css.sync(db, None)
        self.assertEqual(css.targets(), before)
        with open_db(self.dsn) as db:
            css.sync(db, None)
        self.assertNotEqual(css.targets(), before)
        self.assertEqual(cloud.get("/api/v1/works").json["total"], 3)
        css.request("PUT", css.targets()[0] + "/_settings", {"index.blocks.write": False})
        css.request("DELETE", css.targets()[0] + "/_doc/W02?refresh=true")
        self.assertEqual(cloud.get("/api/v1/works").status_code, 503)


def local_search():
    import http.client
    from backend_b.css import SearchClient

    class Local(SearchClient):
        def __init__(self):
            self.prefix = "m8-test-" + secrets.token_hex(8) + "-"
            self.alias = self.prefix + "current"
            self.headers = {}

        def connect(self):
            return http.client.HTTPConnection("127.0.0.1", int(os.environ["SOFF_TEST_ES_PORT"]), timeout=30)

    return Local()


def clean_local(css):
    import re
    for name in css.request("GET", css.prefix + "idx_*/_alias", absent=True):
        if re.fullmatch(re.escape(css.prefix) + "idx_[0-9a-f]{32}", name):
            css.request("DELETE", name)
