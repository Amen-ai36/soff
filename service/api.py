import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .domain import Service, ServiceError


class Handler(BaseHTTPRequestHandler):
    service = None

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
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/health":
                return self._send(200, {"status": "ok"})
            if parsed.path == "/api/v1/works":
                def one(name, default=None): return query.get(name, [default])[0]
                return self._send(200, self.service.search(query=one("q", ""), work_type=one("type"),
                    year_from=one("year_from"), year_to=one("year_to"), page=one("page", 1),
                    page_size=one("page_size", 20), sort=one("sort", "relevance"),
                    simulated=one("simulated", "true").lower() == "true"))
            if parsed.path == "/api/v1/statistics":
                return self._send(200, self.service.statistics(simulated=query.get("simulated", ["true"])[0].lower() == "true"))
            raise ServiceError("NOT_FOUND", "资源不存在")
        except ServiceError as exc:
            return self._send({"UNAUTHENTICATED": 401, "FORBIDDEN": 403, "NOT_FOUND": 404,
                               "INVALID_INPUT": 400, "CONFLICT": 409}.get(exc.category, 500),
                              {"category": exc.category, "message": str(exc)})

    def do_POST(self):
        try:
            body = self._body()
            if self.path == "/api/v1/sessions":
                return self._send(200, {"token": self.service.login(body.get("account_id", ""), body.get("password", ""))})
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


def serve(db_path, host="127.0.0.1", port=8080):
    Handler.service = Service(db_path)
    server = ThreadingHTTPServer((host, port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    serve(args.db, port=args.port)
