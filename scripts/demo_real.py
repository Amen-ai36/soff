"""Loopback, read-only presentation using the A frontend and API."""
import argparse
import sqlite3
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from contextlib import closing

from etl import real_catalog
from service.api import Handler

FRONT = Path(__file__).resolve().parents[1] / "docs/contributions/member-04/implementation/frontend"
STATIC = {"index.html", "styles.css", "src/config.js", "src/app.js", "src/views.js", "src/domain.js", "src/real.js"}


class Preview(Handler):
    def do_POST(self):
        self.send_error(405)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/api/v1/works", "/api/v1/statistics", "/health") or path.startswith("/api/v1/works/"):
            return super().do_GET()
        file = path.lstrip("/") or "index.html"
        if file not in STATIC:
            return self.send_error(404)
        if file == "src/config.js":
            data = "export const config={mode:'real',base:'/api/v1',scope:'dblp-real',readOnly:true}"
        else:
            data = (FRONT / file).read_text(encoding="utf-8")
            if file == "src/app.js":
                data = data.replace("OpenAlex", "DBLP").replace("真实公开样本", "真实公开论文")
        body = data.encode()
        mime = {".js": "text/javascript", ".html": "text/html", ".css": "text/css"}[Path(file).suffix]
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def server(path, port):
    path = path.resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not real_catalog.available(db, "dblp-real", False) or real_catalog.total(db) < 1:
            raise ValueError("Expected a completed DBLP catalog")
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Preview, db_path=path))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("db", type=Path)
    cli.add_argument("--port", type=int, default=8765)
    args = cli.parse_args()
    with server(args.db, args.port) as preview:
        print(f"http://127.0.0.1:{preview.server_port}/", flush=True)
        preview.serve_forever()
