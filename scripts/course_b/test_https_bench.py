"""Offline only. Every network connection is a test double."""
import base64
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import secrets
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch

from . import bench as b, https_bench as h
from .test_bench import fixture, profile, STATS

ORIGIN = "https://course.example.invalid"


class TestHTTPS(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)/"run"
        self.settings = fixture(Path(tmp.name))
        self.profile = profile(self.settings)
        self.rel = self.profile.release
        self.username = secrets.token_hex(8)
        self.password = secrets.token_hex(16)
        self.basic = "Basic " + base64.b64encode((self.username+":"+self.password).encode()).decode()
        self.https = self.replace(h.http.client, "HTTPSConnection")
        self.http = self.replace(h.http.client, "HTTPConnection", side_effect=AssertionError)
        self.replace(h.socket, "create_connection", side_effect=AssertionError)
        self.ctx = Mock(check_hostname=True, verify_mode=ssl.CERT_REQUIRED, keylog_filename=None)
        self.tls = self.replace(h.ssl, "create_default_context", return_value=self.ctx)
        self.conn = self.https.return_value
        self.conn.sock.server_hostname = ORIGIN[8:]
        self.conn.sock.version.return_value = "TLSv1.3"
        self.conn.sock.getpeercert.return_value = {"subjectAltName": (("DNS", ORIGIN[8:]),)}
        self.resp = self.conn.getresponse.return_value
        self.resp.getheader.side_effect = {"WWW-Authenticate": 'Basic realm="course"'}.get
        self.resp.headers.get_content_type.return_value = "application/json"
        self.resp.status, self.resp.length = 401, 0
        env = patch.dict(os.environ, {"SSLKEYLOGFILE": ""})
        env.start()
        self.addCleanup(env.stop)

    def replace(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def make(self):
        return h._Client(self.profile, ORIGIN, self.username, self.password)

    def call(self, **overrides):
        args = dict(**self.settings, output=self.out, origin=ORIGIN, username=self.username,
                    password=self.password, allow_network=True)
        return h.run(**{**args, **overrides})

    def test_default_is_offline(self):
        for flag in (None, 1, "yes", False):
            with self.assertRaises(b.Stop):
                self.call(allow_network=flag)
        with self.assertRaises(b.Stop):
            h.run(**self.settings, output=self.out, origin=ORIGIN, username=self.username,
                  password=self.password)
        self.https.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_reject_untrusted_origin_or_existing_directory(self):
        for origin in ("http://demo.invalid", "https://demo.invalid/", "https://demo.invalid:1234",
                       "https://bad@demo.invalid", "https://demo.invalid?wrong", "https://demo.invalid#h",
                       "https://demo.invalid/api", "https://localhost", "https://a..b", "https://demo.invalid\\"):
            with self.assertRaises(b.Stop):
                self.call(origin=origin)
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            self.call()
        self.https.assert_not_called()

    def test_scope_and_anonymous_first(self):
        c = self.make()
        for path in (b.STATUS, b.FIRST):
            with self.assertRaises(b.Stop):
                c.read(path)
        self.https.assert_not_called()
        c.read(b.STATUS, anonymous=True)
        self.assertNotIn("Authorization", self.conn.request.call_args.kwargs["headers"])
        self.https.assert_called_once_with(ORIGIN[8:], 443, timeout=8, context=self.ctx)
        self.tls.assert_called_once_with(ssl.Purpose.SERVER_AUTH)
        self.resp.status, self.resp.read.return_value = 200, b'{"ok":true}'
        self.assertEqual(c.read(b.FIRST), {"ok": True})
        self.assertTrue(self.conn.request.call_args.kwargs["headers"]["Authorization"] == self.basic)
        self.assertEqual(self.conn.request.call_args.args, ("GET", "/b-course"+b.FIRST))
        for path in ("//other", "/api/v1/../", "/api/v1/works/../admin", "/api/v1/private",
                     "/api/v1/works?q=unverified", "/api/v1/b/session"):
            with self.assertRaises(b.Stop):
                c.read(path)
        self.assertEqual(self.https.call_count, 2)
        self.http.assert_not_called()

    def test_invalid_tls_settings_and_password(self):
        for value in ("", None, "非ASCII", "a\nb"):
            with self.assertRaises(b.Stop):
                h._Client(self.profile, ORIGIN, self.username, value)
        with patch.dict(os.environ, {"SSLKEYLOGFILE":"disabled-by-test"}), self.assertRaises(ValueError):
            self.make()
        self.ctx.check_hostname = False
        with self.assertRaises(ValueError):
            self.make()
        self.ctx.check_hostname = True
        self.ctx.verify_mode = ssl.CERT_NONE
        with self.assertRaises(ValueError):
            self.make()
        self.https.assert_not_called()

    def test_certificate_mismatch(self):
        self.conn.sock.server_hostname = "other.invalid"
        with self.assertRaisesRegex(b.Stop, "certificate"):
            self.make().read(b.STATUS, anonymous=True)
        self.conn.request.assert_not_called()
        self.conn.connect.side_effect = ssl.SSLCertVerificationError()
        with self.assertRaisesRegex(b.Stop, "tls_failed"):
            self.make().read(b.STATUS, anonymous=True)
        self.conn.request.assert_not_called()

    def test_redirect_anonymous_bypass_and_missing_challenge(self):
        for code in (200, 301, 302, 403, 429, 503):
            self.resp.status = code
            with self.assertRaises(b.Stop):
                self.make().read(b.STATUS, anonymous=True)
        self.resp.status, self.resp.getheader.side_effect = 401, {}.get
        with self.assertRaises(b.Stop):
            self.make().read(b.STATUS, anonymous=True)
        self.assertEqual(self.https.call_count, 7)
        self.assertFalse(any("Authorization" in c.kwargs["headers"] for c in self.conn.request.call_args_list))

    def test_authenticated_error_stops(self):
        for status in (302, 401, 429, 500, 503):
            c = self.make()
            self.resp.status = 401
            c.read(b.STATUS, anonymous=True)
            self.resp.status = status
            with self.assertRaises(b.Stop):
                c.read(b.STATUS)
            self.assertTrue(c.closed.is_set())
        self.assertEqual(self.https.call_count, 10)

    def test_early_stop_report_safe(self):
        self.conn.getresponse.side_effect = [self.resp, TimeoutError(self.password)]
        with redirect_stdout(io.StringIO()) as so, redirect_stderr(io.StringIO()) as se:
            result = self.call()
        self.assertTrue(result["anonymous_401_verified"])
        self.assertFalse(result["https_verified"])
        self.assertEqual(result["failure"]["reason"], "timeout")
        self.assertEqual(self.https.call_count, 2)
        self.assertEqual(so.getvalue()+se.getvalue(), "")
        output = "".join(p.read_text() for p in self.out.iterdir())
        self.assertFalse(any(x in output for x in (self.password, self.basic, ORIGIN[8:], self.username, "loopback")))

    def test_wrong_release_fails_before_measurement(self):
        self.conn.getresponse.side_effect = [self.resp, self.json_response(
            dict(real_count=self.rel["real"], simulation_count=0)), self.json_response(
            dict(data_version="old"))]
        with patch.object(h.time, "sleep"):
            result = self.call()
        self.assertFalse(result["passed"])
        self.assertEqual(result["failure"]["reason"], "wrong_version")
        self.assertEqual(result["requests"], 0)
        self.assertEqual(self.https.call_count, 3)

    @staticmethod
    def json_response(obj):
        response = Mock(status=200, length=0)
        response.getheader.return_value = None
        response.headers.get_content_type.return_value = "application/json"
        response.read.return_value = json.dumps(obj).encode()
        return response

    def test_malformed_response_and_no_cookie(self):
        for body in (b"[]", b"{", b'{"same":1,"same":2}', b" "*(b.MAX_BYTES+1)):
            c = self.make()
            self.resp.status = 401
            c.read(b.STATUS, anonymous=True)
            self.resp.status, self.resp.read.return_value = 200, body
            with self.assertRaises(b.Stop):
                c.read(b.STATS)
        self.resp.getheader.side_effect = {"Set-Cookie": "rejected"}.get
        with self.assertRaises(b.Stop):
            self.make().read(b.STATUS, anonymous=True)

    def test_no_wave_after_incomplete_run(self):
        with patch.object(b, "measure", return_value={"passed":False}), patch.object(h, "_burst") as wave:
            result = self.call(include_wave=True)
        wave.assert_not_called()
        self.assertFalse(result["passed"])

    def test_single_wave_after_success_and_cooldown(self):
        self.conn.getresponse.side_effect = [self.resp]+[self.json_response(STATS) for _ in range(30)]
        with patch.object(b, "measure", return_value=dict(passed=True, precheck=True, postcheck=True)), \
                patch.object(h.time, "sleep") as sleep:
            result = self.call(include_wave=True)
        sleep.assert_called_once_with(65)
        self.assertTrue(result["passed"])
        self.assertEqual(result["wave"]["samples"], 30)
        self.assertEqual(self.https.call_count, 31)
        self.assertTrue(all(c.args == ("GET", h.PREFIX+b.STATS) for c in self.conn.request.call_args_list[1:]))
        self.assertEqual(len((self.out/"wave/samples.jsonl").read_text().splitlines()), 30)


if __name__ == "__main__":
    unittest.main()
