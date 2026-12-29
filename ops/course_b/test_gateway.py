"""SPEC-M8-COURSE. Offline WSGI and Nginx template contract tests."""
import json
from pathlib import Path
import re
import secrets
import unittest
from unittest.mock import Mock
from wsgiref.util import setup_testing_defaults

from gateway import CourseReader, _MAX_BYTES


class App:
    def __init__(self):
        self.config = {"FROZEN_RELEASE": "fixture"}
        self.status = "200 OK"
        self.headers = [("Content-Type", "application/json; charset=utf-8")]
        self.body = b'{"data_version":"fixture","items":[]}'
        self.calls = []

    def __call__(self, env, start):
        self.calls.append(env)
        start(self.status, self.headers)
        return [self.body]


class Gateway(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.guard = Mock(return_value=True)
        self.secret = secrets.token_hex(32)
        self.params = dict(guard=self.guard, version="fixture", total=1_000_069, proxy_token=self.secret)
        self.read = CourseReader(self.app, **self.params)

    def ask(self, path="/api/v1/b/works", **change):
        env = {}
        setup_testing_defaults(env)
        env.update(REMOTE_ADDR="127.0.0.1", HTTP_X_SOFF_CHECK=self.secret, PATH_INFO=path)
        env.update(change)
        start = Mock()
        raw = b"".join(self.read(env, start))
        start.assert_called_once()
        status, headers = start.call_args.args
        self.headers = dict(headers)
        self.assertEqual(int(self.headers["Content-Length"]), len(raw))
        self.assertIn("no-store", self.headers["Cache-Control"])
        self.result = json.loads(raw)
        return int(status[:3])

    def test_config_requires_pinned_app(self):
        for change in (dict(version="stale"), dict(guard=None), dict(total=1000), dict(proxy_token="")):
            with self.subTest(keys=list(change)), self.assertRaises(ValueError):
                CourseReader(self.app, **{**self.params, **change})

    def test_restricted_transport(self):
        for change in (dict(REMOTE_ADDR="external"), dict(HTTP_X_SOFF_CHECK=""), dict(HTTP_X_SOFF_CHECK="错"),
                       dict(HTTP_X_SOFF_CHECK=secrets.token_hex(32)), dict(REQUEST_METHOD="HEAD"),
                       dict(REQUEST_METHOD="POST"), dict(CONTENT_LENGTH="1"),
                       dict(HTTP_TRANSFER_ENCODING="chunked"), dict(QUERY_STRING="x"*2049)):
            self.assertEqual(self.ask(**change), 403)
        self.assertFalse(self.app.calls)
        self.guard.assert_not_called()

    def test_anonymous_session_has_no_side_effects(self):
        self.assertEqual(self.ask("/api/v1/b/session"), 200)
        self.assertEqual(self.result, {"user_id": None})
        self.assertFalse(self.app.calls)
        self.assertEqual(self.guard.call_count, 2)
        self.assertNotIn("Set-Cookie", self.headers)

    def test_no_credentials_either_direction(self):
        self.app.headers.extend([("Set-Cookie", "test"), ("Location", "test"),
                                 ("X-Accel-Redirect", "test"), ("WWW-Authenticate", "test")])
        self.assertEqual(self.ask(HTTP_COOKIE="test", HTTP_AUTHORIZATION="test",
                                  HTTP_X_FORWARDED_FOR="test", QUERY_STRING="q=test"), 200)
        env = self.app.calls[0]
        self.assertEqual(env["QUERY_STRING"], "q=test")
        self.assertEqual([k for k in env if k.startswith("HTTP_")], ["HTTP_ACCEPT"])
        self.assertEqual(env["wsgi.input"].read(), b"")
        self.assertFalse(any(k in self.headers for k, _ in self.app.headers[1:]))
        self.assertEqual(self.guard.call_count, 2)
        self.guard.assert_called_with("fixture")

    def test_blocked_before_dispatch(self):
        self.guard.return_value = None
        self.assertEqual(self.ask(), 503)
        self.assertFalse(self.app.calls)

    def test_withdrawn_before_first_byte(self):
        self.guard.side_effect = [True, False]
        self.assertEqual(self.ask(), 503)
        self.assertNotIn("items", self.result)

    def test_delayed_response_and_version_switch(self):
        def app(env, start):
            start("200 OK", self.app.headers)
            yield self.app.body
            self.app.config["FROZEN_RELEASE"] = "other"
        app.config = self.app.config
        self.read = CourseReader(app, **self.params)
        self.assertEqual(self.ask(), 503)
        self.assertNotIn("items", self.result)

    def test_unavailable(self):
        self.guard.side_effect = RuntimeError("private")
        self.assertEqual(self.ask("/api/v1/b/session"), 503)
        self.assertNotIn("private", str(self.result))

    def test_invalid_response(self):
        for body in (b"", b"[]", b"{}", b'{"data_version":"other"}',
                     b'{"data_version":"wrong","data_version":"fixture"}', b"x" * (_MAX_BYTES+1)):
            self.app.body = body
            self.assertEqual(self.ask(), 503)
        self.app.body = b'{"data_version":"fixture"}'
        self.app.headers = [("Content-Type", "text/html")]
        self.assertEqual(self.ask(), 503)

    def test_status_and_detail(self):
        self.app.body = b'{"real_count":1000069,"simulation_count":0}'
        self.assertEqual(self.ask("/api/v1/b/catalog-status"), 200)
        self.app.body = b'{"real_count":1000,"simulation_count":0}'
        self.assertEqual(self.ask("/api/v1/b/catalog-status"), 503)
        self.app.body = b'{"work_id":"W01"}'
        self.assertEqual(self.ask("/api/v1/works/W01"), 200)
        self.assertEqual(self.ask("/api/v1/works/W02"), 503)
        self.app.body = b'{"id":"W01"}'
        self.assertEqual(self.ask("/api/v1/b/works/W01"), 200)

    def test_error_redaction_and_limits(self):
        self.app.body = b"private"
        self.app.headers.append(("Retry-After", "20"))
        self.app.status = "429 Too Many Requests"
        self.assertEqual(self.ask(), 429)
        self.assertEqual(self.headers["Retry-After"], "20")
        self.assertNotIn("private", str(self.result))
        self.app.status = "302 Found"
        self.assertEqual(self.ask(), 503)

    def test_template_and_routes(self):
        template = Path(__file__).with_name("nginx-b-course.inc.example").read_text("utf8")
        rule = re.search(r'if \(\$uri !~ "([^"]+)"\)', template)[1]
        for directive in ("proxy_pass_request_headers off;", "proxy_pass_request_body off;",
                          "proxy_hide_header Set-Cookie;", "auth_basic_user_file <ABSOLUTE_COURSE_HTPASSWD>;",
                          "include <ABSOLUTE_PROXY_HEADER_INCLUDE>;", "satisfy all;",
                          "proxy_pass http://127.0.0.1:<LOOPBACK_PORT>/api/;"):
            self.assertIn(directive, template)
        for suffix in ("b/works", "b/facets", "b/stats/types", "b/stats/collaborations",
                       "statistics/distributions", "works", "scholars", "b/scholars/A01/portal"):
            self.assertRegex("/b-course/api/v1/" + suffix, rule)
            self.assertEqual(self.ask("/api/v1/" + suffix), 200)
        for path in ("/health", "/ready", "/api/v1/auth/session", "/api/v1/b/me/claims",
                     "/api/v1/b/admin/claims", "/api/v1/private/evidence/X", "/api/v1/claims/C1",
                     "/api/v1/b/works/../admin", "/api/v1/b/works/%2f", "/api/v1/b/works/"):
            self.assertNotRegex("/b-course" + path, rule)
            self.assertEqual(self.ask(path), 403)


if __name__ == "__main__":
    unittest.main()
