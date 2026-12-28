"""SPEC-M2-REAL-001. Read-only comparison against a frozen DBLP release."""
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path

from service.cloud import Index, connect


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def audit(path, limit=None):
    if (limit is not None and not 1 <= limit <= 1_000_000):
        raise ValueError("invalid sample size")
    start = time.monotonic()
    src = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    report = json.loads(src.execute("SELECT report FROM real_release").fetchone()[0])
    version = "dblp-real-" + report["prefix_sha256"][:16]
    index = Index(version)
    total = report["real"]
    require(total == 1000000 and report["simulated"] == 0, "expected frozen real million")
    require(src.execute("SELECT count(*) FROM paper").fetchone()[0] == total, "source count")
    with connect() as db:
        def verify():
            db.execute("SET TRANSACTION READ ONLY")
            row = db.execute("""SELECT version,total,report FROM soff_a_read.current_batch
                JOIN soff_a_read.batch USING(version) WHERE scope='dblp-real' AND verified""").fetchone()
            require(row == (version, total, report), "release changed")
            actual = db.execute("SELECT count(*) FROM soff_a_read.paper WHERE version=%s", (version,))
            require(actual.fetchone()[0] == total == index.request("/_count")["count"], "total mismatch")
            db.commit()

        verify()
        digest = hashlib.sha256()
        count = 0
        fields = "work_id,external_id,doi,title,folded,year,authors"
        cursor = src.execute("SELECT " + fields + " FROM paper ORDER BY rowid")
        while rows := cursor.fetchmany(min(2000, (limit or total) - count)):
            ids = [r[0] for r in rows]
            db.execute("SET TRANSACTION READ ONLY")
            actual = db.execute("SELECT " + fields + " FROM soff_a_read.paper WHERE version=%s AND work_id=ANY(%s)",
                                (version, ids)).fetchall()
            db.commit()
            require(sorted(actual) == sorted(rows), "RDS mismatch")
            docs = index.request("/_mget", {"ids": ids}, timeout=30)["docs"]
            expected = {r[0]: dict(work_id=r[0], doi=r[2], folded=r[4], year=r[5]) for r in rows}
            require(len(docs) == len(rows) and {d["_id"]: d.get("_source") for d in docs} == expected,
                    "CSS mismatch")
            for key in ids:
                digest.update((key + "\n").encode())
            count += len(ids)
            if count in (10000, 100000, 500000, 1000000) or count == limit:
                print(count, round(time.monotonic()-start, 2), flush=True)
            if count == (limit or total):
                break
        verify()
        require(count == (limit or total), "incomplete")
        if count == total:
            require(digest.hexdigest() == "8c18c2374a3672d5ccc39ef0bef6b36da7f4fa6f9e827c314b72cfc659c0fe72",
                    "original local ID digest mismatch")
        print(json.dumps(dict(version=version, checked=count, id_sha256=digest.hexdigest(),
                              seconds=round(time.monotonic()-start, 2))))


if __name__ == "__main__":
    audit(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else None)
