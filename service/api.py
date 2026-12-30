import json
import os
import re
import sqlite3
from contextlib import closing, nullcontext
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from etl.management import TaskManager

from .scholars import catalog, public_read
from .cloud import cloud_reader
from .dblp_distribution import read_distribution
from .domain import Service, ServiceError, TYPES
from .etl_admin import handle_etl_admin, is_etl_admin_path


def distribution(service, query, dblp=None):
    cloud = os.getenv("SOFF_DBLP_CLOUD") == "1"
    lists = {"type", "institution_ids", "field_ids"}
    allowed = lists | {"dimension", "year_from", "year_to", "simulated", "query_context", "data_version"}
    if cloud:
        allowed = (allowed - {"institution_ids", "field_ids"}) | {"scope"}
    if set(query) - allowed or query.get("dimension") != ["type"]:
        raise ServiceError("INVALID_INPUT", "当前只支持成果类型分布")
    for name, values in query.items():
        if (any(not v.strip() for v in values) or len(set(values)) != len(values)
                or (name not in lists and len(values) != 1)
                or (name in lists and any(len(v) > 64 for v in values))):
            raise ServiceError("INVALID_INPUT", "筛选参数无效")
    def single(name, default=None):
        return query.get(name, [default])[0]
    def year(name):
        value = single(name)
        if value is not None and not re.fullmatch("[1-9][0-9]{3}", value):
            raise ServiceError("INVALID_INPUT", "年份无效")
        return int(value) if value else None
    low, high = year("year_from"), year("year_to")
    simulation = single("simulated", "false")
    if (simulation not in ("true", "false") or set(query.get("type", ())) - TYPES
            or (low and high and low > high)):
        raise ServiceError("INVALID_INPUT", "筛选参数无效")
    filters = (sorted(query.get("type", ())), low, high,
               sorted(query.get("institution_ids", ())), sorted(query.get("field_ids", ())))
    if cloud:
        if single("scope", "dblp-real") != "dblp-real" or simulation != "false":
            raise ServiceError("INVALID_INPUT", "云端统计仅支持 DBLP 真实批次")
        if not dblp:
            raise ServiceError("DEPENDENCY_UNAVAILABLE", "未配置云端统计目录")
        try:
            with catalog(dblp) as directory:
                return read_distribution(directory, cloud_reader, filters,
                                         single("query_context"), single("data_version"))
        except ServiceError:
            raise
        except (sqlite3.Error, OSError, KeyError, AttributeError, ValueError, TypeError, RuntimeError) as exc:
            raise ServiceError("DEPENDENCY_UNAVAILABLE", "统计发布数据不可用") from exc
    return service.distribution(os.getenv("SOFF_STATS_SCOPE", "demo"), simulation == "true",
                                filters, single("query_context"), single("data_version"))


class Handler(BaseHTTPRequestHandler):
    timeout = 15
    disable_nagle_algorithm = True

    def __init__(self, *args, db_path, etl_manager=None, dblp=None, **kwargs):
        # Handler instances execute in separate HTTP worker threads.
        self.dblp = dblp
        self.etl_manager = etl_manager
        with closing(Service(db_path, initialize=False)) as self.service:
            super().__init__(*args, **kwargs)

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        # Reuse only bodyless reads with an explicit response length. Other
        # endpoints (including admin handlers) retain their HTTP/1.0 lifecycle.
        persistent = (status == 200 and self.command == "GET" and self.request_version == "HTTP/1.1"
                      and urlparse(self.path).path in ("/api/v1/statistics", "/api/v1/statistics/distributions")
                      and "Transfer-Encoding" not in self.headers and "Expect" not in self.headers
                      and self.headers.get_all("Content-Length") in (None, ["0"])
                      and all(value.strip().lower() == "keep-alive"
                              for value in self.headers.get_all("Connection", [])))
        if persistent:
            self.close_connection = False
            self.protocol_version = "HTTP/1.1"
        self.send_response(status)
        self.protocol_version = "HTTP/1.0"
        if not persistent:
            self.send_header("Connection", "close")
        if status == 204:
            self.end_headers()
            return
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= 65536:
            raise ValueError
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise ValueError
        return body

    def _token(self):
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        return token.strip() if scheme.lower() == "bearer" else ""

    def dispatch(self):
        parsed = urlparse(self.path)
        prefix = "/api/v1/admin/collection-tasks"
        if parsed.path == prefix or parsed.path.startswith(prefix + "/"):
            self.path = self.path.replace(prefix, "/internal/etl/tasks", 1)
            return handle_etl_admin(self)
        if is_etl_admin_path(parsed.path):
            return handle_etl_admin(self)
        try:
            if self.command == "GET":
                strict = parsed.path == "/api/v1/statistics/distributions"
                query = (parse_qs(parsed.query, keep_blank_values=True, errors="strict", strict_parsing=True)
                         if strict else parse_qs(parsed.query))
                payload = self.read(parsed.path, query)
                return self._send(200, payload)
            status, payload = self.write(parsed.path, self._body())
            return self._send(status, payload)
        except ServiceError as exc:
            status = {"UNAUTHENTICATED": 401, "FORBIDDEN": 403, "NOT_FOUND": 404,
                      "INVALID_INPUT": 400, "CONFLICT": 409, "DEPENDENCY_UNAVAILABLE": 503}
            return self._send(status[exc.category], {"category": exc.category, "message": str(exc)})
        except (sqlite3.Error, OSError):
            return self._send(503, {"category": "DEPENDENCY_UNAVAILABLE", "message": "存储暂不可用"})
        except (ValueError, TypeError, OverflowError):
            return self._send(400, {"category": "INVALID_INPUT", "message": "请求参数无效"})

    do_GET = do_POST = dispatch

    def read(self, path, query):
        def one(key, default=None):
            return query.get(key, [default])[0]

        if path == "/health":
            return {"status": "ok"}
        if path == "/ready":
            self.service.db.execute("SELECT 1 FROM svc_account LIMIT 1")
            if self.dblp:
                with catalog(self.dblp) as directory:
                    directory.db.execute("SELECT 1 FROM pair LIMIT 1")
                    if os.getenv("SOFF_DBLP_CLOUD") == "1":
                        with cloud_reader(directory) as reader:
                            reader.ready()
                    return {"status": "ok", "data_version": directory.version}
            return {"status": "ok"}
        if not path.startswith("/api/v1/"):
            raise ServiceError("NOT_FOUND", "资源不存在")
        route = path.removeprefix("/api/v1/")
        if route == "catalog":
            return {"dblp": bool(self.dblp)}
        if route == "statistics/distributions":
            return distribution(self.service, query, self.dblp)
        if route == "scholars" or route.startswith("scholars/") or route == "statistics/cooperations":
            with catalog(self.dblp) as directory:
                return public_read(directory, self.service, route, query)
        if route in ("works", "statistics") or route.startswith("works/"):
            scope = one("scope", "demo")
            simulation = one("simulated", "true").lower()
            if simulation not in ("true", "false"):
                raise ValueError
            simulated = simulation == "true"
            if self.dblp and scope == "dblp-real":
                with catalog(self.dblp) as directory:
                    if os.getenv("SOFF_DBLP_CLOUD") == "1":
                        if simulated:
                            raise ServiceError("INVALID_INPUT", "真实数据集需要 simulated=false")
                        with cloud_reader(directory, one("data_version")) as reader:
                            result = self.collection(reader, route, one, scope, simulated)
                            result.update(data_version=directory.version, updated_at=directory.timestamp)
                            return result
                    reader = Service(None, connection=directory.db)
                    result = self.collection(reader, route, one, scope, simulated)
                    if route in ("works", "statistics"):
                        result.update(data_version=directory.version, updated_at=directory.timestamp)
                    return result
            return self.collection(self.service, route, one, scope, simulated)
        if route in ("me/claims", "admin/claims"):
            items = self.service.list_claims(self._token(), admin=route == "admin/claims")
            return {"items": items, "total": len(items)}
        if re.fullmatch(r"claims/[^/]+", route):
            return self.service.claim(route.split("/")[1], self._token())
        if re.fullmatch(r"portals/[^/]+", route):
            return self.service.portal(route.split("/")[1])
        raise ServiceError("NOT_FOUND", "资源不存在")

    @staticmethod
    def collection(reader, route, one, scope, simulated):
        if route == "statistics":
            return reader.statistics(scope=scope, simulated=simulated)
        if route.startswith("works/"):
            return reader.work_detail(route.removeprefix("works/"), scope=scope, simulated=simulated)
        return reader.search(scope=scope, query=one("q", ""), work_type=one("type"),
                             year_from=one("year_from"), year_to=one("year_to"), page=one("page", 1),
                             page_size=one("page_size", 20), sort=one("sort", "relevance"), simulated=simulated)

    def write(self, path, body):
        token = self._token()
        if path == "/api/v1/sessions":
            if set(body) - {"account_id", "password"} or not all(isinstance(v, str) for v in body.values()):
                raise ValueError
            token = self.service.login(body.get("account_id", ""), body.get("password", ""))
            return 200, {"token": token, "role": self.service.principal(token)["role"]}
        if path == "/api/v1/sessions/logout":
            self.service.logout(token)
            return 204, None
        if path == "/api/v1/claims":
            principal = self.service.principal(token)
            sid = body.get("portal_id") or body.get("scholar_id")
            refs = body.get("evidence_refs", [])
            if not isinstance(refs, list) or len(refs) > 1 or not isinstance(sid, str):
                raise ValueError
            ref = body.get("evidence_ref") or (refs[0] if refs else None)
            if self.dblp:
                with catalog(self.dblp) as directory:
                    directory.scholar(sid)
                self.service.verify_evidence(principal["id"], sid, ref)
            return 201, self.service.create_claim(token, sid, ref, body.get("statement", "本人申请公开门户"))
        review = re.fullmatch(r"/api/v1/admin/claims/([^/]+)/reviews", path)
        legacy = re.fullmatch(r"/api/v1/claims/([^/]+)/decision", path)
        if review or legacy:
            version = body.get("expected_version")
            if self.dblp and type(version) is not int:
                raise ValueError
            return 200, self.service.decide_claim(token, (review or legacy)[1], body.get("decision"),
                                                  body.get("reason"), version=version, verified=bool(self.dblp))
        profile = re.fullmatch(r"/api/v1/portals/([^/]+)/profile", path)
        if profile:
            if set(body) - {"biography", "interests", "expected_version"}:
                raise ValueError
            return 200, self.service.update_portal(token, profile[1], body.get("biography"),
                                                   body.get("interests"), body.get("expected_version"))
        raise ServiceError("NOT_FOUND", "资源不存在")


class ServiceHTTPServer(ThreadingHTTPServer):
    # The default queue of five drops connections during a 10-client cold start.
    request_queue_size = 128


def create_server(db_path, host="127.0.0.1", port=8080, *, etl_manager=None, dblp=None):
    with closing(Service(db_path)):
        pass
    handler = partial(Handler, db_path=db_path, etl_manager=etl_manager, dblp=dblp)
    return ServiceHTTPServer((host, port), handler)


def serve(db_path, host="127.0.0.1", port=8080, *, manifests=None, dblp=None):
    manager_context = closing(TaskManager(db_path, manifests)) if manifests else nullcontext()
    with manager_context as manager, create_server(db_path, host, port, etl_manager=manager, dblp=dblp) as server:
        server.serve_forever()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--etl-manifest", action="append", default=[], metavar="ID=PATH")
    parser.add_argument("--dblp", nargs=2, metavar=("PAPERS", "INDEX"))
    args = parser.parse_args()
    manifests = {}
    for value in args.etl_manifest:
        name, separator, path = value.partition("=")
        if not separator or not name or not path or name in manifests:
            parser.error("--etl-manifest expects a unique ID=PATH")
        manifests[name] = path
    serve(args.db, port=args.port, manifests=manifests, dblp=args.dblp)
