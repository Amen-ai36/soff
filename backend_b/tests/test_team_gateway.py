"""Test the optional local Nginx mode and per-source quota. No external addresses are contacted."""
import os
import unittest
from http.client import HTTPConnection
from threading import Thread
from unittest.mock import patch
from waitress import create_server
from backend_b.__main__ import proxy_options
from backend_b.app import create_app
from backend_b.db import open_db, stamp
from backend_b.catalog import publish
from backend_b.tests import test_cloud


class GatewayTests(unittest.TestCase):
    def test_closed_by_default(self):
        with patch.dict(os.environ, {"SOFF_LOCAL_NGINX":"0"}):
            self.assertEqual(proxy_options(True), {})
        with patch.dict(os.environ, {"SOFF_LOCAL_NGINX":"1"}):
            with self.assertRaises(ValueError):
                proxy_options(False)
            self.assertEqual(proxy_options(True)["trusted_proxy"], "127.0.0.1")
        with patch.dict(os.environ, {"SOFF_LOCAL_NGINX":"*"}):
            with self.assertRaises(ValueError):
                proxy_options(True)

    @unittest.skipUnless(os.environ.get("SOFF_TEST_DATABASE_URL"), "Needs disposable database")
    def test_client_quota_behind_nginx(self):
        db_case=test_cloud.CloudTests()
        self.addCleanup(db_case.doCleanups)
        db_case.setUp()
        with open_db(db_case.dsn) as db:
            publish(db,db_case.items,stamp(),scholar_names=db_case.names)
        with patch.dict(os.environ, {"SOFF_LOCAL_NGINX":"1","SOFF_RATE_ANONYMOUS":"1"}):
            app=create_app(db_case.dsn,"http://localhost",demo=True)
            server=create_server(app,host="127.0.0.1",port=0,threads=2,**proxy_options(True))
        worker=Thread(target=server.run,daemon=True)
        worker.start()
        # Use a fixed clock for the minute bucket to avoid a minute-boundary race.
        from datetime import datetime, timezone
        try:
            with patch("backend_b.identity.datetime") as clock:
                clock.now.return_value=datetime(2026,12,29,12,0,3,tzinfo=timezone.utc)
                for ip, expected in [("192.0.2.10",200),("192.0.2.11",200),("192.0.2.10",429)]:
                    con=HTTPConnection("127.0.0.1",int(server.effective_port),timeout=10)
                    try:
                        con.request("GET","/api/v1/b/catalog-status",headers={"X-Forwarded-For":ip})
                        r=con.getresponse()
                        r.read()
                        self.assertEqual(r.status,expected)
                        if expected==429:
                            self.assertEqual(r.getheader("Retry-After"),"57")
                    finally:
                        con.close()
        finally:
            server.close()
            worker.join(3)
            app.extensions["source_guard"].close()
