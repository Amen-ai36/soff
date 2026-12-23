import json
from contextlib import closing, nullcontext
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from etl.management import TaskManager

from .domain import Service, ServiceError
from .etl_admin import handle_etl_admin, is_etl_admin_path


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, db_path, etl_manager=None, **kwargs):
        # Handler instances execute in separate HTTP worker threads.
        self.etl_manager = etl_manager
        with closing(Service(db_path, initialize=False)) as self.service:
            super().__init__(*args, **kwargs)

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length) or b"{}")

    def _token(self):
        return self.headers.get("Authorization", "").removeprefix("Bearer ").strip()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/v1/admin/collection-tasks"):
            self.path = self.path.replace("/api/v1/admin/collection-tasks", "/internal/etl/tasks", 1)
            return handle_etl_admin(self)
        if is_etl_admin_path(parsed.path):
            return handle_etl_admin(self)
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/health":
                return self._send(200, {"status": "ok"})
            if parsed.path == "/api/v1/works":
                def one(name, default=None): return query.get(name, [default])[0]
                return self._send(200, self.service.search(scope=one("scope", "demo"), query=one("q", ""), work_type=one("type"),
                    year_from=one("year_from"), year_to=one("year_to"), page=one("page", 1),
                    page_size=one("page_size", 20), sort=one("sort", "relevance"),
                    simulated=one("simulated", "true").lower() == "true"))
            if parsed.path.startswith("/api/v1/works/"):
                work_id = parsed.path.removeprefix("/api/v1/works/")
                return self._send(200, self.service.work_detail(
                    work_id, scope=query.get("scope", ["demo"])[0], simulated=query.get("simulated", ["true"])[0].lower() == "true"))
            if parsed.path == "/api/v1/statistics":
                return self._send(200, self.service.statistics(scope=query.get("scope", ["demo"])[0], simulated=query.get("simulated", ["true"])[0].lower() == "true"))
            if parsed.path == "/api/v1/me/claims":
                return self._send(200, {"items": self.service.list_claims(self._token()), "total": len(self.service.list_claims(self._token()))})
            if parsed.path.startswith("/api/v1/claims/"):
                return self._send(200, self.service.claim(parsed.path.rsplit("/", 1)[1], self._token()))
            if parsed.path.startswith("/api/v1/portals/"):
                return self._send(200, self.service.portal(parsed.path.split("/")[4]))
            if parsed.path == "/api/v1/statistics/cooperations":
                return self._send(200, {"data_version": "empty", "next_cursor": "", "nodes": [], "edges": []})
            raise ServiceError("NOT_FOUND", "资源不存在")
        except ServiceError as exc:
            return self._send({"UNAUTHENTICATED": 401, "FORBIDDEN": 403, "NOT_FOUND": 404,
                               "INVALID_INPUT": 400, "CONFLICT": 409, "DEPENDENCY_UNAVAILABLE": 503}.get(exc.category, 500),
                              {"category": exc.category, "message": str(exc)})

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith("/api/v1/admin/collection-tasks"):
            self.path = self.path.replace("/api/v1/admin/collection-tasks", "/internal/etl/tasks", 1)
            return handle_etl_admin(self)
        if is_etl_admin_path(path):
            return handle_etl_admin(self)
        try:
            body = self._body()
            if self.path == "/api/v1/sessions":
                return self._send(200, {"token": self.service.login(body.get("account_id", ""), body.get("password", ""))})
            if path == "/api/v1/sessions/logout":
                self.service.logout(self._token())
                return self._send(204, {})
            if path == "/api/v1/claims":
                return self._send(201, self.service.create_claim(self._token(), body.get("portal_id") or body.get("scholar_id"),
                    body.get("evidence_ref") or (body.get("evidence_refs") or [None])[0], body.get("statement", "本人申请公开门户")))
            if path.startswith("/api/v1/admin/claims/") and path.endswith("/reviews"):
                claim_id = path.split("/")[5]
                return self._send(200, self.service.decide_claim(self._token(), claim_id, body.get("decision"), body.get("reason", "")))
            if path.startswith("/api/v1/portals/") and path.endswith("/profile"):
                portal_id = path.split("/")[4]
                return self._send(200, self.service.update_portal(self._token(), portal_id, body.get("biography"), body.get("interests"), body.get("expected_version")))
            if self.path == "/api/v1/claims":
                result = self.service.create_claim(self._token(), body.get("portal_id"), body.get("evidence_ref"), body.get("statement"))
                return self._send(201, result)
            if self.path.startswith("/api/v1/claims/") and self.path.endswith("/decision"):
                claim_id = self.path.split("/")[4]
                result = self.service.decide_claim(self._token(), claim_id, body.get("decision"), body.get("reason", ""))
                return self._send(200, result)
            raise ServiceError("NOT_FOUND", "资源不存在")
        except ServiceError as exc:
            return self._send({"UNAUTHENTICATED": 401, "FORBIDDEN": 403, "NOT_FOUND": 404,
                               "INVALID_INPUT": 400, "CONFLICT": 409}.get(exc.category, 500),
                              {"category": exc.category, "message": str(exc)})


def create_server(db_path, host="127.0.0.1", port=8080, *, etl_manager=None):
    with closing(Service(db_path)):
        pass
    handler = partial(Handler, db_path=db_path, etl_manager=etl_manager)
    return ThreadingHTTPServer((host, port), handler)


def serve(db_path, host="127.0.0.1", port=8080, *, manifests=None):
    manager_context = closing(TaskManager(db_path, manifests)) if manifests else nullcontext()
    with manager_context as manager, create_server(db_path, host, port, etl_manager=manager) as server:
        server.serve_forever()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--etl-manifest", action="append", default=[], metavar="ID=PATH")
    args = parser.parse_args()
    manifests = {}
    for value in args.etl_manifest:
        name, separator, path = value.partition("=")
        if not separator or not name or not path or name in manifests:
            parser.error("--etl-manifest expects a unique ID=PATH")
        manifests[name] = path
    serve(args.db, port=args.port, manifests=manifests)
