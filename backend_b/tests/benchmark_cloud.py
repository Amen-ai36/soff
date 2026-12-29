"""Opt-in local scale check. No external endpoints or real data."""
import argparse
import json
import os
import secrets
import tempfile
import time
from contextlib import closing
from pathlib import Path

from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from backend_b.app import create_app
from backend_b.catalog import publish
from backend_b.db import migrate, open_db
from backend_b.import_etl import stream
from backend_b.joint import install_gate, consume
from backend_b.tests.test_cloud import clean_local, local_search
from etl_b.store import connect


def generate(path, count):
    # Direct synthetic ETL projection. Measure backend publication separately from ETL.
    with closing(connect(str(path))) as db, db:
        db.execute("BEGIN")
        db.execute("INSERT INTO data_version VALUES (1,'benchmark','active',0,?,1700000000,"
                   "'bench','b','sample',1,'synthetic','1','synthetic')", (count,))
        db.execute("INSERT INTO task (id,account_id,request_key,source_code,scope_hash,params_hash,"
                   "manifest_path,manifest_hash,rule_version,status,batch_size,created_at,updated_at) "
                   "VALUES('benchmark','test','test','sample','s','p','no-manifest','m','1','SUCCEEDED',1000,0,0)")
        for start in range(0, count, 1000):
            works = []
            snapshots = []
            for i in range(start, min(start + 1000, count)):
                wid = f"W{i:09d}"
                fields = {"title": f"Graph 合成样本 {i}", "year": 2000 + i % 25,
                          "authors": [{"scholar_id": f"S{i}", "name": f"Author {i}"},
                                      {"scholar_id": f"C{i % 1000}", "name": f"Partner {i % 1000}"}]}
                works.append((wid, json.dumps(fields), json.dumps(list(fields))))
                snapshots.append((wid, json.dumps({"work_id": wid, **fields})))
            db.executemany("INSERT INTO work(work_id,work_type,simulated,fields,public_fields) "
                           "VALUES(?,'paper',1,?,?)", works)
            db.executemany("INSERT INTO snapshot VALUES(1,?,?)", snapshots)
            db.executemany("INSERT INTO outbox(version_id,work_id,op,epoch) VALUES(1,?,'upsert',1)",
                           ((wid,) for wid, _ in snapshots))
            db.executemany("INSERT INTO observation(source,source_record_id,work_type,content_hash,disposition,"
                           "work_id,simulated,payload,task_id,rule_version) "
                           "VALUES('test',?,'paper','sample','valid',?,1,'{}','benchmark','1')",
                           ((wid, wid) for wid, _ in snapshots))
    print("Synthetic snapshot prepared", count, flush=True)


def measure(path, dsn, count, include_search, workload=None):
    import psutil
    process = psutil.Process()
    def report(stage, started):
        info = process.memory_info()
        print(json.dumps({"stage": stage, "simulated": count, "real": 0,
                          "seconds": round(time.perf_counter() - started, 3),
                          "python_peak_mib": round(getattr(info, "peak_wset", info.rss) / 1048576, 1)}), flush=True)
    migrate(dsn)
    t = time.perf_counter()
    install_gate(path)
    with open_db(dsn) as db:
        if include_search:
            rid, real, simulated = consume(db, path, real_only=False)
        else:
            with stream(path) as (rows, updated, token):
                rid, real, simulated = publish(db, rows, updated, token)
        assert (real, simulated) == (0, count)
        assert db.execute("SELECT count(*) n FROM scholar").fetchone()["n"] == count + min(count, 1000)
    report("publication", t)
    css = local_search() if include_search else None
    app = create_app(dsn, "http://localhost", demo=True, etl_path=path, search_client=css)
    try:
        if css:
            t = time.perf_counter()
            with open_db(dsn) as db:
                assert css.sync(db, app.extensions["source_guard"], min_real=0) == rid
            report("css-sync", t)
        client = app.test_client()
        t = time.perf_counter()
        assert client.get("/ready").json["data_version"] == rid
        report("cold-ready", t)
        for url, key in [("/api/v1/statistics/distributions?dimension=type", "denominator"),
                         ("/api/v1/works?q=graph&page_size=20", "total")]:
            if key == "total" and not css:
                continue
            for _ in range(3):
                t = time.perf_counter()
                result = client.get(url).json
                assert result[key] == count and result["data_version"] == rid
                report(key, t)
            if key == "total" and count > 10000:
                page = client.get(url + "&page=501&query_context=" + result["query_context"]).json
                assert page["total"] == count and len(page["items"]) == min(count - 10000, 20)
                print("deep-page OK", flush=True)
        if workload:
            workload(app, rid)
    finally:
        app.extensions["source_guard"].close()
        if css:
            clean_local(css)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, required=True)
    parser.add_argument("--css", action="store_true")
    parser.add_argument("--http-report", type=Path,
                        help="Run the local 100-query, 10-worker read test on a million simulated works")
    args = parser.parse_args()
    base = os.environ["SOFF_TEST_DATABASE_URL"]
    if conninfo_to_dict(base).get("host") != "127.0.0.1" or not 1 <= args.rows <= 1100000:
        parser.error("Use a disposable loopback database and 1 to 1100000 synthetic works.")
    workload = None
    if args.http_report:
        if not args.css or args.rows < 1000000 or args.http_report.exists():
            parser.error("The load test needs --css, at least a million works and a fresh report directory.")
        from threading import Thread
        from waitress import create_server
        from backend_b.tests.read_load import local_run

        def workload(app, rid):
            server = create_server(app, host="127.0.0.1", port=0, threads=8)
            worker = Thread(target=server.run, daemon=True)
            worker.start()
            try:
                report = local_run(f"http://127.0.0.1:{server.effective_port}", rid, args.rows, args.http_report)
                if not report["within_limits"]:
                    raise SystemExit("The local run did not meet all thresholds. Review the report.")
            finally:
                server.close()
    schema = "m8_scale_" + secrets.token_hex(8)
    with open_db(base) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        dsn = make_conninfo(base, options="-csearch_path=" + schema)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.sqlite3"
            generate(path, args.rows)
            measure(path, dsn, args.rows, args.css, workload)
    finally:
        with open_db(base) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    main()
