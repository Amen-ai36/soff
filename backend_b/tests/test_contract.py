"""Response checks against an external copy of the joint OpenAPI baseline."""
import json
import os
import unittest
from pathlib import Path

from backend_b.app import create_app
from backend_b.catalog import publish
from backend_b.db import open_db, stamp
from backend_b.tests import test_cloud


@unittest.skipUnless(os.environ.get("SOFF_OPENAPI") and os.environ.get("SOFF_TEST_DATABASE_URL"),
                     "Configure a disposable PostgreSQL database and main's OpenAPI JSON.")
class ContractTests(unittest.TestCase):
    def test_public_reads(self):
        from jsonschema import Draft7Validator
        schema = json.loads(Path(os.environ["SOFF_OPENAPI"]).read_text(encoding="utf8"))
        self.assertEqual(schema["info"]["version"], "0.3.0-joint-baseline")

        def nullable(node):
            if isinstance(node, dict):
                if node.pop("nullable", False) and "type" in node:
                    node["type"] = [node["type"], "null"]
                for child in node.values():
                    nullable(child)
            elif isinstance(node, list):
                for child in node:
                    nullable(child)

        nullable(schema)
        db_case = test_cloud.CloudTests()
        self.addCleanup(db_case.doCleanups)
        db_case.setUp()
        with open_db(db_case.dsn) as db:
            publish(db, db_case.items, stamp(), scholar_names=db_case.names)
        c = create_app(db_case.dsn, "http://localhost", demo=True).test_client()
        for path, sample in {
            "/works": "/works?q=graph", "/works/{work_id}": "/works/W01",
            "/scholars": "/scholars", "/scholars/{scholar_id}": "/scholars/A01",
            "/scholars/{scholar_id}/portal": "/scholars/A01/portal",
            "/scholars/{scholar_id}/portal/works": "/scholars/A01/portal/works?category=paper",
            "/statistics/distributions": "/statistics/distributions?dimension=type",
            "/statistics/hotspots": "/statistics/hotspots",
            "/statistics/cooperations": "/statistics/cooperations",
        }.items():
            with self.subTest(path=path):
                response = c.get("/api/v1" + sample)
                self.assertEqual(response.status_code, 200)
                target = schema["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
                Draft7Validator({"components": schema["components"], **target}).validate(response.json)
