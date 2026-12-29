import argparse
import getpass
import json
import os
import sqlite3
from contextlib import closing, nullcontext
from pathlib import Path

import psycopg

from waitress import serve
from etl_b.sources import SourceError

from .app import create_app
from .catalog import SourceGuard, available_version, fixture_items, publish
from .cloud import database_url, evidence_client, preflight, search_client
from .joint import consume, formal_report, install_gate, require_scale
from .claims import expire_evidence
from .db import Problem, migrate, open_db, stamp
from .identity import add_user
from .import_etl import stream


def proxy_options(cloud):
    """Only enable behind a local, exclusive Nginx which replaces the inbound client header."""
    mode = os.getenv("SOFF_LOCAL_NGINX", "0")
    if mode == "0":
        return {}
    if mode != "1" or not cloud:
        raise ValueError("Trusted client address requires the dedicated cloud proxy.")
    return {"trusted_proxy": "127.0.0.1", "trusted_proxy_count": 1,
            "trusted_proxy_headers": {"x-forwarded-for"}, "clear_untrusted_proxy_headers": True}


def frozen_input():
    return os.environ["SOFF_SHARED_MANIFEST"], os.environ["SOFF_SHARED_SHA256"], os.environ["SOFF_B_SHA256"]


def main():
    parser = argparse.ArgumentParser(prog="python -m backend_b")
    commands = parser.add_subparsers(dest="command", required=True)
    migration = commands.add_parser("migrate")
    migration.add_argument("--down", action="store_true")
    migration.add_argument("--cloud-only", action="store_true", help="Roll back migrations 003 and 002")
    commands.add_parser("init-etl-gate")
    user = commands.add_parser("create-user")
    user.add_argument("username")
    user.add_argument("--role", choices=["user", "admin"], default="user")
    commands.add_parser("seed-demo")
    imported = commands.add_parser("publish-etl")
    imported.add_argument("path", nargs="?", default=os.getenv("SOFF_ETL_DB"))
    imported.add_argument("--real-only", action="store_true")
    imported.add_argument("--batch-size", type=int, default=1000)
    sync = commands.add_parser("sync-css")
    sync.add_argument("--rebuild", action="store_true")
    check = commands.add_parser("check-cloud")
    check.add_argument("--formal", action="store_true")
    imported.add_argument("--formal", action="store_true")
    commands.add_parser("preflight")
    commands.add_parser("cleanup")
    server = commands.add_parser("serve")
    server.add_argument("--demo", action="store_true")
    server.add_argument("--formal", action="store_true")
    server.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()
    if args.command == "preflight":
        checks = preflight()
        print(json.dumps(checks))
        if not all(checks.values()):
            raise SystemExit(1)
        return
    if args.command == "init-etl-gate":
        if os.getenv("APP_GROUP", "b") != "b":
            parser.error("A dedicated B ETL copy is required.")
        install_gate(os.environ["SOFF_ETL_DB"])
        print("B ETL gate initialized.")
        return
    dsn = database_url()
    cloud = bool(os.environ.get("APP_GROUP"))
    if getattr(args, "formal", False) and not cloud:
        parser.error("Formal checks require the B cloud configuration.")
    if cloud and (args.command == "seed-demo" or getattr(args, "demo", False)):
        parser.error("No demo data in the cloud environment.")
    if args.command in ("sync-css", "check-cloud"):
        if (args.command == "sync-css" or args.formal) and not os.getenv("SOFF_CSS_SLOT"):
            parser.error("Select a dedicated B deployment slot before indexing or formal verification.")
        css = search_client()
        if not css:
            parser.error("Set the B cloud environment for CSS.")
        with open_db(dsn) as db, closing(SourceGuard(os.getenv("SOFF_ETL_DB"))) as guard:
            if args.command == "sync-css":
                rid = css.sync(db, guard, rebuild=args.rebuild)
                result = {"data_version": rid, "indexed": True}
            else:
                version = available_version(db)
                guard.check(version["upstream_token"] or "")
                require_scale(version, args.formal)
                css.check(db, version)
                css.reconcile(db, version["css_index"], version)
                result = {"data_version": version["id"], "real": version["real_count"],
                          "simulated": version["simulated_count"], "ids_match": True, "formal": args.formal}
                if args.formal:
                    result.update(formal_report(db, os.environ["SOFF_ETL_DB"], version, *frozen_input()))
                guard.check(version["upstream_token"])
                if available_version(db)["id"] != version["id"]:
                    raise ValueError("Release changed during reconciliation.")
        print(json.dumps(result))
        return
    if args.command == "migrate":
        if args.cloud_only and not args.down:
            parser.error("--cloud-only requires --down.")
        if cloud and args.down and not args.cloud_only:
            parser.error("A full destructive rollback is disabled in cloud mode.")
        if args.down and input("Type ROLLBACK to remove the selected schema objects: ") != "ROLLBACK":
            return
        migrate(dsn, args.down, cloud_only=args.cloud_only)
        print("Migration complete.")
        return
    if args.command == "serve":
        if args.formal and not os.getenv("SOFF_CSS_SLOT"):
            parser.error("Select the verified deployment slot.")
        origin = os.getenv("SOFF_WEB_ORIGIN", "http://127.0.0.1:5173" if args.demo else "")
        app = create_app(dsn, origin, demo=args.demo, etl_path=os.getenv("SOFF_ETL_DB"),
                         scanner=os.getenv("SOFF_EVIDENCE_SCANNER"),
                         sources_path=os.getenv("SOFF_ETL_SOURCES"), search_client=search_client(),
                         evidence_store=evidence_client() if cloud else None, formal=args.formal)
        with closing(app.extensions["source_guard"]):
            if cloud:
                # Verify the initial snapshot before opening the listener. Warm this same process.
                with open_db(dsn) as db:
                    current = available_version(db)
                    app.extensions["source_guard"].check(current["upstream_token"] or "", serving=True)
                    require_scale(current, args.formal)
                    if args.formal:
                        formal_report(db, os.environ["SOFF_ETL_DB"], current, *frozen_input())
                        app.config["FROZEN_RELEASE"] = current["id"]
                    if db.execute("SELECT 1 FROM evidence WHERE payload IS NOT NULL LIMIT 1").fetchone():
                        raise ValueError("Legacy local proof must be migrated before serving.")
                    app.extensions["css"].check(db, current)
            serve(app, host="127.0.0.1", port=args.port, threads=8, max_request_body_size=11 * 1024 * 1024,
                  **proxy_options(cloud))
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
            print(f"Expired evidence: {expire_evidence(db, evidence_client() if cloud else None)}")
            db.execute("DELETE FROM session WHERE seen_at < now()-interval '30 minutes' "
                       "OR created_at < now()-interval '12 hours'")
            db.execute("DELETE FROM rate_bucket WHERE minute < floor(extract(epoch FROM now())/60)-2")
            db.execute("DELETE FROM idempotency WHERE created_at < now()-interval '24 hours'")
        return
    if args.command == "seed-demo":
        fixture_path = Path(__file__).resolve().parents[1] / "frontend/src/api/mock/member08-fixture.json"
        items, names = fixture_items(json.loads(fixture_path.read_text(encoding="utf-8")))
        source = nullcontext((items, stamp(), None))
    else:
        if not args.path:
            parser.error("Set SOFF_ETL_DB or pass an ETL SQLite database path.")
        if cloud and not args.real_only:
            parser.error("Cloud imports require --real-only.")
        if cloud:
            if Path(args.path).resolve() != Path(os.environ["SOFF_ETL_DB"]).resolve():
                parser.error("Use the configured ETL source.")
            with open_db(dsn) as db:
                rid, real, simulated = consume(db, args.path, formal=args.formal, batch_size=args.batch_size,
                                               frozen=frozen_input() if args.formal else None)
            print(json.dumps({"data_version": rid, "real": real, "simulated": simulated,
                              "requires_css_check": True}))
            return
        source, names = stream(args.path), None
    with open_db(dsn) as db:
        db.execute("SELECT pg_advisory_xact_lock(8202)")
        with source as (items, updated, token):
            real_only = getattr(args, "real_only", False)
            if real_only:
                items = (w for w in items if not w["simulated"])
                token = "real:" + token
            rid, real, simulated = publish(db, items, updated, token, names,
                                           batch_size=getattr(args, "batch_size", 1000),
                                           min_real=10000 if real_only else 0)
        if token:
            with closing(SourceGuard(args.path)) as guard:
                guard.check(token)
    print(json.dumps({"data_version": rid, "real": real, "simulated": simulated}))


if __name__ == "__main__":
    try:
        main()
    except (Problem, SourceError, psycopg.Error, sqlite3.Error, OSError, ValueError, KeyError) as error:
        # Connection errors may include usernames or private addresses.
        raise SystemExit(f"{type(error).__name__}: operation failed. Check configuration, access and release state.") from None
