"""Publish the frozen A DBLP read model. Run as python -m scripts.publish_dblp."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time
from urllib.error import HTTPError

from service.cloud import Index, connect


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def send(index, rows):
    expected = {key: dict(work_id=key, doi=doi, folded=folded, year=year)
                for key, external, doi, title, folded, year, authors in rows}
    lines = []
    for key, doc in expected.items():
        lines.extend([json.dumps({"index": {"_id": key}}), json.dumps(doc, ensure_ascii=False)])
    response = index.request("/_bulk", ("\n".join(lines) + "\n").encode(), timeout=30)
    check(not response["errors"], "bulk rejected")
    docs = index.request("/_mget", {"ids": list(expected)}, timeout=30)["docs"]
    check({d["_id"]: d.get("_source") for d in docs} == expected, "CSS content mismatch")


def stage(db, src, version, report, index, sample):
    from psycopg.types.json import Jsonb

    with db.transaction():
        db.execute("""INSERT INTO soff_a_read.batch(version,report,total)
                      VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (version, Jsonb(report), report["real"]))
        saved, verified = db.execute("SELECT report,verified FROM soff_a_read.batch WHERE version=%s",
                                     (version,)).fetchone()
        check(saved == report and not verified, "different or sealed release")
    try:
        index.request("", {"mappings": {"dynamic": "strict", "properties": {
            "work_id": {"type": "keyword"}, "year": {"type": "integer"},
            "doi": {"type": "keyword"}, "folded": {"type": "keyword"}}}}, method="PUT", timeout=30)
    except HTTPError as exc:
        if exc.code != 400 or json.load(exc)["error"]["type"] != "resource_already_exists_exception":
            raise
    count = 0
    cursor = src.execute("SELECT work_id,external_id,doi,title,folded,year,authors FROM paper")
    while rows := cursor.fetchmany(100 if sample else 2500):
        ids = [row[0] for row in rows]
        with db.transaction():
            existing = {row[0] for row in db.execute(
                "SELECT work_id FROM soff_a_read.paper WHERE version=%s AND work_id=ANY(%s)", (version, ids))}
            with db.cursor().copy("COPY soff_a_read.paper FROM STDIN") as copy:
                for row in rows:
                    if row[0] not in existing:
                        copy.write_row((version, *row))
            stored = db.execute("""SELECT work_id,external_id,doi,title,folded,year,authors
                                   FROM soff_a_read.paper WHERE version=%s AND work_id=ANY(%s)""",
                                (version, ids)).fetchall()
            check(sorted(stored) == sorted(rows), "RDS content mismatch")
        send(index, rows)
        count += len(rows)
        if sample or count % 50000 == 0:
            print("verified", count, flush=True)
        if sample:
            break
    for _ in range(15):
        if index.request("/_count")["count"] == count:
            break
        time.sleep(1)
    else:
        raise RuntimeError("CSS count mismatch")
    with db.transaction():
        total = db.execute("SELECT count(*) FROM soff_a_read.paper WHERE version=%s", (version,)).fetchone()[0]
        check(total == count, "RDS count mismatch")
        if sample:
            return
        check(total == report["real"], "source count mismatch")
        db.execute("UPDATE soff_a_read.batch SET verified=true WHERE version=%s", (version,))
        db.execute("INSERT INTO soff_a_read.current_batch VALUES ('dblp-real',%s)", (version,))
        print("matched", version, total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("papers", type=Path)
    parser.add_argument("--sample", action="store_true", help="first 100 only, never publish")
    args = parser.parse_args()
    with closing(sqlite3.connect(args.papers.resolve().as_uri() + "?mode=ro", uri=True)) as src, connect() as db:
        db.autocommit = True
        db.execute(Path(__file__).resolve().parents[1].joinpath("service/007_cloud.sql").read_text(encoding="utf8"))
        check(db.execute("SELECT pg_try_advisory_lock(hashtext('soff_a_read'))").fetchone()[0], "busy")
        report = json.loads(src.execute("SELECT report FROM real_release").fetchone()[0])
        check(report["scope"] == "dblp-real" and report["simulated"] == 0 and report["real"] >= 100, "bad source")
        version = report["scope"] + "-" + report["prefix_sha256"][:16]
        stage(db, src, version, report, Index(version), args.sample)


if __name__ == "__main__":
    main()
