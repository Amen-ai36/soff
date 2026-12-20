from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import subprocess

here = Path(__file__).resolve().parent
with ThreadingHTTPServer(
    ("127.0.0.1", 0),
    partial(SimpleHTTPRequestHandler, directory=str(here.parent / "frontend")),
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
