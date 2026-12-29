"""SPEC-M8-COURSE. Mount only behind the authenticated local course proxy."""
import hmac
import io
import json
import re
from http import HTTPStatus

_SESSION = "/api/v1/b/session"
_CATALOG = "/api/v1/b/catalog-status"
_DETAIL = re.compile(r"/api/v1/(?:b/)?works/[A-Za-z0-9_-]{1,96}")
_ALLOWED = re.compile(
    r"/api/v1/(?:b/(?:catalog-status|facets|session|stats/(?:types|institutions|fields|collaborations|hotspots))"
    r"|(?:b/)?works(?:/[A-Za-z0-9_-]{1,96})?|(?:b/)?scholars(?:/[A-Za-z0-9_-]{1,96}/portal)?"
    r"|statistics/distributions)"
)
_MAX_BYTES = 4 * 1024 * 1024
_ERRORS = {400: "INVALID_INPUT", 403: "FORBIDDEN", 404: "NOT_FOUND",
           409: "QUERY_CONTEXT_EXPIRED", 429: "RATE_LIMITED", 503: "DEPENDENCY_UNAVAILABLE"}


def _reply(start, code, payload=None, retry=None):
    if payload is None:
        payload = json.dumps({"code": _ERRORS[code], "message": HTTPStatus(code).phrase}).encode()
    headers = [("Content-Type", "application/json"), ("Content-Length", str(len(payload))),
               ("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff")]
    if code == 429 and retry:
        headers.append(("Retry-After", retry))
    start(f"{code} {HTTPStatus(code).phrase}", headers)
    return [payload]


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _collect(app, env):
    """Delay all outgoing bytes and headers until the second authorization check."""
    status = []

    def capture(line, headers, exc_info=None):
        if status or exc_info or not re.fullmatch(r"[1-5][0-9]{2} [ -~]+", line):
            raise ValueError
        status.append((int(line[:3]), headers))

    # No browser credentials, proxy token, forwarding headers or request body.
    clean = {k: v for k, v in env.items() if k.startswith("wsgi.") or k in (
        "REQUEST_METHOD", "SERVER_NAME", "SERVER_PORT", "SERVER_PROTOCOL", "REMOTE_ADDR",
        "SCRIPT_NAME", "PATH_INFO", "QUERY_STRING"
    )}
    clean.update({"wsgi.input": io.BytesIO(), "HTTP_ACCEPT": "application/json"})
    body = bytearray()
    response = app(clean, capture)
    try:
        for chunk in response:
            if not isinstance(chunk, bytes) or len(body) + len(chunk) > _MAX_BYTES:
                raise ValueError
            body.extend(chunk)
    finally:
        if hasattr(response, "close"):
            response.close()
    code, headers = status[0]
    mime = [v.split(";")[0].lower().strip() for k, v in headers if k.lower() == "content-type"]
    if code == 200 and mime != ["application/json"]:
        raise ValueError
    retry = next((v for k, v in headers if k.lower() == "retry-after"
                  and re.fullmatch(r"[1-9][0-9]{0,4}", v)), None)
    return code, bytes(body), retry


class CourseReader:
    """Inject the formal Flask app and a live, independent source/version guard."""

    def __init__(self, app, *, version, total, guard, proxy_token):
        if not (callable(app) and callable(guard) and isinstance(version, str) and version.strip()
                and app.config.get("FROZEN_RELEASE") == version
                and type(total) is int and total >= 1_000_000
                and isinstance(proxy_token, str) and re.fullmatch(r"[0-9a-f]{64}", proxy_token)):
            raise ValueError("Expected a verified formal B deployment and an independent guard.")
        self.app, self.guard = app, guard
        self.version, self.total, self._key = version, total, proxy_token

    def _check(self):
        if self.app.config.get("FROZEN_RELEASE") != self.version or self.guard(self.version) is not True:
            raise ValueError

    def _verify(self, path, payload):
        obj = json.loads(payload.decode("utf8"), object_pairs_hook=_unique)
        if not isinstance(obj, dict) or obj.get("data_version", self.version) != self.version:
            raise ValueError
        if path == _CATALOG:
            if (type(obj.get("real_count")) is not int or obj["real_count"] != self.total
                    or type(obj.get("simulation_count")) is not int or obj["simulation_count"] != 0):
                raise ValueError
        elif _DETAIL.fullmatch(path):
            # Work detail has no data_version in the current contract.
            key = "id" if path.startswith("/api/v1/b/") else "work_id"
            if obj.get(key) != path.rsplit("/", 1)[1]:
                raise ValueError
        elif obj.get("data_version") != self.version:
            raise ValueError

    def __call__(self, env, start_response):
        token = env.get("HTTP_X_SOFF_CHECK", "")
        path, query = env.get("PATH_INFO", ""), env.get("QUERY_STRING", "")
        if not (env.get("REMOTE_ADDR") in ("127.0.0.1", "::1")
                and isinstance(token, str) and token.isascii() and hmac.compare_digest(token, self._key)
                and env.get("REQUEST_METHOD") == "GET" and isinstance(path, str) and _ALLOWED.fullmatch(path)
                and env.get("CONTENT_LENGTH", "") in ("", "0") and not env.get("HTTP_TRANSFER_ENCODING")
                and isinstance(query, str) and len(query) <= 2048 and not re.search(r"[\x00-\x1f\x7f]", query)):
            return _reply(start_response, 403)
        try:
            self._check()
            if path == _SESSION:
                code, payload, retry = 200, b'{"user_id":null}', None
            else:
                code, payload, retry = _collect(self.app, env)
                if code == 200:
                    self._verify(path, payload)
                else:
                    code, payload = code if code in _ERRORS else 503, None
            self._check()
        except Exception:
            return _reply(start_response, 503)
        return _reply(start_response, code, payload, retry)
