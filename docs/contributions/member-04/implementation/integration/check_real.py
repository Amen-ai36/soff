"""Exercise the actual A HTTP service with a fresh local-only database."""
from pathlib import Path
from contextlib import closing
from tempfile import TemporaryDirectory
from threading import Thread
import secrets
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))
from etl.management import TaskManager
from service.api import create_server
from service.domain import Service

with TemporaryDirectory() as temp:
    database = Path(temp) / "isolated.db"
    password = secrets.token_urlsafe(20)
    with closing(Service(database)) as service:
        service.seed_account("reader", password)
        service.seed_account("operator", password, role="admin")
    with closing(TaskManager(database, {"demo": ROOT / "etl/fixtures/manifest.json"})) as manager:
        with create_server(database, port=0, etl_manager=manager) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                subprocess.run(["node", str(HERE / "check_real.mjs"), str(server.server_port)],
                               input=password, text=True, check=True)
            finally:
                server.shutdown()
                thread.join()
