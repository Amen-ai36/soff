from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import subprocess

here = Path(__file__).resolve().parent


class StaticFixture(SimpleHTTPRequestHandler):
    """browser.mjs exercises the mock identities, never the real API."""
    def do_GET(self):
        if self.path != "/src/config.js":
            return super().do_GET()
        body = b"export const config = { mode: 'mock' }"
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


with ThreadingHTTPServer(
    ("127.0.0.1", 0),
    partial(StaticFixture, directory=str(here.parent / "frontend")),
) as server:
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        subprocess.run(
            [
                "node",
                str(here / "browser.mjs"),
                f"http://127.0.0.1:{server.server_port}/",
            ],
            check=True,
        )
    finally:
        server.shutdown()
