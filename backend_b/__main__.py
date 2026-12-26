import argparse
import getpass
import json
import os
from pathlib import Path

from waitress import serve

from .app import create_app
from .catalog import fixture_items, publish
from .claims import expire_evidence
from .db import migrate, open_db, stamp
from .identity import add_user
from .import_etl import load


def main():
    parser = argparse.ArgumentParser(prog="python -m backend_b")
    commands = parser.add_subparsers(dest="command", required=True)
    migration = commands.add_parser("migrate")
    migration.add_argument("--down", action="store_true")
    user = commands.add_parser("create-user")
    user.add_argument("username")
    user.add_argument("--role", choices=["user", "admin"], default="user")
    commands.add_parser("seed-demo")
    imported = commands.add_parser("publish-etl")
    imported.add_argument("path", nargs="?", default=os.getenv("SOFF_ETL_DB"))
    imported.add_argument("--real-only", action="store_true")
    commands.add_parser("cleanup")
    server = commands.add_parser("serve")
    server.add_argument("--demo", action="store_true")
    server.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()
    dsn = os.environ.get("SOFF_DATABASE_URL")
    if not dsn:
        parser.error("Set SOFF_DATABASE_URL for a dedicated PostgreSQL database.")
    if args.command == "migrate":
        if args.down and input("Type ROLLBACK to remove B backend data: ") != "ROLLBACK":
            return
        migrate(dsn, args.down)
        print("Migration complete.")
        return
    if args.command == "serve":
        origin = os.getenv("SOFF_WEB_ORIGIN", "http://127.0.0.1:5173" if args.demo else "")
        app = create_app(dsn, origin, demo=args.demo, etl_path=os.getenv("SOFF_ETL_DB"),
                         scanner=os.getenv("SOFF_EVIDENCE_SCANNER"),
                         sources_path=os.getenv("SOFF_ETL_SOURCES"))
        serve(app, host="127.0.0.1", port=args.port, threads=8, max_request_body_size=11 * 1024 * 1024)
        return
    if args.command == "create-user":
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Repeat password: "):
            parser.error("Passwords do not match.")
        with open_db(dsn) as db:
            print(add_user(db, args.username, password, args.role))
        return
    if args.command == "cleanup":
        with open_db(dsn) as db:
            print(f"Expired evidence: {expire_evidence(db)}")
            db.execute("DELETE FROM session WHERE seen_at < now()-interval '30 minutes' "
                       "OR created_at < now()-interval '12 hours'")
            db.execute("DELETE FROM rate_bucket WHERE minute < floor(extract(epoch FROM now())/60)-2")
            db.execute("DELETE FROM idempotency WHERE created_at < now()-interval '24 hours'")
        return
    if args.command == "seed-demo":
        fixture_path = Path(__file__).resolve().parents[1] / "frontend/src/api/mock/member08-fixture.json"
        items, names = fixture_items(json.loads(fixture_path.read_text(encoding="utf-8")))
        updated, token = stamp(), None
    else:
        if not args.path:
            parser.error("Set SOFF_ETL_DB or pass an ETL SQLite database path.")
        items, updated, token = load(args.path)
        if args.real_only:
            items = [work for work in items if not work["simulated"]]
            token = "real:" + token
        names = None
    with open_db(dsn) as db:
        rid, real, simulated = publish(db, items, updated, token, names)
    print(json.dumps({"data_version": rid, "real": real, "simulated": simulated}))


if __name__ == "__main__":
    main()
