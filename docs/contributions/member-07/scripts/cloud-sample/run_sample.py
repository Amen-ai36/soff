"""Member-7 small-sample validation runner (not part of the repo).

Runs member-8 backend_b migrate + publish-etl against the B-group RDS sample database
using the 1,000-work ETL sample built from the 1M Crossref database.
Python 3.10 compatibility shim: datetime.UTC was added in 3.11.
"""
import datetime
if not hasattr(datetime, "UTC"):
    datetime.UTC = datetime.timezone.utc

import json
import os
import sys

BASE = "/opt/soff-m7-20261226"
CS = BASE + "/cloud-sample"
sys.path.insert(0, CS + "/code")
sys.path.insert(0, CS + "/py-lib")
sys.path.insert(0, BASE)

import psycopg

DBNAME = "soff_b_sample"
ETL = os.environ.get("SOFF_ETL_SAMPLE", BASE + "/var/sample-1000/etl.sqlite3")


def read_env(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


ENV = read_env("/etc/soff-cloud/soff-b.env")


def dsn(dbname=DBNAME):
    return psycopg.conninfo.make_conninfo(
        host=ENV["PGHOST"], port=int(ENV["PGPORT"]), user="root",
        password=os.environ["SOFF_DB_PASSWORD"], dbname=dbname,
        sslmode=ENV.get("PGSSLMODE", "verify-full"),
        sslrootcert=ENV["PGSSLROOTCERT"],
        connect_timeout=int(ENV.get("PGCONNECT_TIMEOUT", "5")),
    )


cmd = sys.argv[1]

if cmd == "create-db":
    with psycopg.connect(dsn("postgres"), autocommit=True) as c:
        row = c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DBNAME,)).fetchone()
        if not row:
            c.execute("CREATE DATABASE " + DBNAME)
            print(json.dumps({"database": DBNAME, "created": True}))
        else:
            print(json.dumps({"database": DBNAME, "created": False}))
elif cmd == "migrate":
    from backend_b.db import migrate
    migrate(dsn())
    with psycopg.connect(dsn(), autocommit=True) as c:
        n = c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
        v = c.execute("SELECT version FROM b_schema_migration").fetchall()
    print(json.dumps({"migrated": True, "public_tables": n, "b_schema_migration": [r[0] for r in v]}))
elif cmd == "publish":
    from backend_b.db import open_db
    from backend_b.import_etl import load
    from backend_b.catalog import publish
    items, updated, token = load(ETL)
    items = [w for w in items if not w["simulated"]]
    token = "real:" + token
    with open_db(dsn()) as db:
        rid, real, simulated = publish(db, items, updated, token)
    print(json.dumps({"data_version": rid, "real": real, "simulated": simulated, "items_loaded": len(items),
                      "updated": updated, "token_prefix": token[:12]}))
elif cmd == "publish-sim":
    from backend_b.db import open_db
    from backend_b.import_etl import load
    from backend_b.catalog import publish
    items, updated, token = load(BASE + "/var/sample-smoke/etl.sqlite3")
    with open_db(dsn()) as db:
        rid, real, simulated = publish(db, items, updated, token)
    print(json.dumps({"data_version": rid, "real": real, "simulated": simulated, "items_loaded": len(items),
                      "updated": updated, "token_prefix": token[:12]}))
elif cmd == "reconcile":
    import sqlite3
    from backend_b.db import open_db
    con = sqlite3.connect("file:" + ETL + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    dv = con.execute("SELECT * FROM data_version WHERE status='active'").fetchone()
    task = con.execute("SELECT id, status, stage, checkpoint, batch_no, counts, data_version_code FROM task").fetchone()
    expected = [r[0] for r in con.execute(
        "SELECT s.work_id FROM snapshot s JOIN work w ON w.work_id=s.work_id "
        "WHERE s.version_id=? AND w.active=1 ORDER BY s.work_id", (dv["id"],))]
    with open_db(dsn()) as db:
        rels = db.execute("SELECT id, upstream_token, published_at, real_count, simulated_count, active FROM release ORDER BY published_at").fetchall()
        rel = [r for r in rels if r["active"]][0]
        ids = [r["id"] for r in db.execute("SELECT id FROM work WHERE release_id=%s ORDER BY id", (rel["id"],))]
        scholars = db.execute("SELECT count(*) n FROM scholar WHERE release_id=%s", (rel["id"],)).fetchone()["n"]
        tables = db.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()
    print(json.dumps({
        "etl": {"task": task["id"], "status": task["status"], "stage": task["stage"], "checkpoint": task["checkpoint"],
                "batch_no": task["batch_no"], "data_version": dv["code"],
                "canonical_real": dv["canonical_real"], "canonical_simulated": dv["canonical_simulated"],
                "active_works": len(expected)},
        "db": {"release_rows": len(rels), "release_id": rel["id"], "real_count": rel["real_count"],
               "simulated_count": rel["simulated_count"], "work_rows": len(ids), "scholar_rows": scholars,
               "upstream_token_prefix": (rel["upstream_token"] or "")[:12]},
        "ids": {"equal": ids == expected, "missing_in_db": len(set(expected) - set(ids)),
                "extra_in_db": len(set(ids) - set(expected)), "first": ids[0] if ids else None,
                "last": ids[-1] if ids else None},
    }))
elif cmd == "migrate-down":
    from backend_b.db import migrate
    migrate(dsn(), down=True)
    print(json.dumps({"down": True}))
else:
    print("unknown command", cmd)
    sys.exit(2)
