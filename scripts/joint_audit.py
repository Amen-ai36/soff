"""Reconcile public source IDs across two isolated, single-version SQLite runs."""
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from etl.cloud import smoke
from etl.deployment import Deployment, SMOKE_SHA
from scripts.joint_check import verify_pair
from scripts.joint_input import save, sha


def fixture(out):
    from etl_b.fixtures import convert, DEFAULT_SOURCE_DIR
    from etl_b.tasks import Scheduler
    out.mkdir()
    path = Path("etl/fixtures/manifest.json")
    env = dict(APP_ENV="development", APP_GROUP="a", ETL_DB_PATH=str(out/"a.sqlite"),
               ETL_DATASET_VERSION="soff-smoke-v1", ETL_MANIFEST_SHA256=SMOKE_SHA)
    with closing(Deployment(path, env)) as job:
        left = smoke(job, "check")
    converted = convert(DEFAULT_SOURCE_DIR, out / "converted")
    with closing(Scheduler(out / "b.sqlite")) as job:
        task = job.create("joint", converted, request_key="smoke", batch_size=3)
        if job.work_once() != "SUCCEEDED":
            raise RuntimeError("B smoke failed")
        right = job.get(task)["counts"]
        public = job.conn.execute("SELECT count(*) FROM snapshot").fetchone()[0]
        issues = [list(row) for row in job.conn.execute("""
            SELECT locator, reasons FROM quarantine UNION ALL
            SELECT source || '/' || source_record_id, reasons FROM observation WHERE disposition='review'
        """)]
    return dict(manifest_sha256=sha(path), a=left["disposition"], b=right,
                public_a=left["simulated"], public_b=public, b_exceptions=issues)


SQL = {
    "a": ("etl_snapshot_entry", """
        SELECT source_id, external_id, o.work_type FROM etl_observation o
        JOIN etl_snapshot_entry s USING(work_id)
        WHERE o.eligible=1 AND o.deleted=0 AND o.simulated=0 AND s.simulated=0
        AND o.work_type=s.work_type ORDER BY 1,2,3"""),
    "b": ("snapshot", """
        SELECT source, source_record_id, o.work_type FROM observation o
        JOIN snapshot s USING(work_id) JOIN work w USING(work_id)
        WHERE o.disposition='valid' AND o.withdrawn=0 AND o.simulated=0 AND w.simulated=0
        AND w.active=1 AND o.work_type=w.work_type ORDER BY 1,2,3""")
}


def ordered_digest(rows):
    h = hashlib.sha256()
    count = 0
    prior = None
    for row in rows:
        if prior == row[:2]:
            raise ValueError("duplicate source ID")
        prior = row[:2]
        count += 1
        h.update((json.dumps(row, separators=(",", ":"))+"\n").encode())
    return count, h.hexdigest()


def input_digest(folder, spec):
    # An independent input reference catches rows omitted by both pipelines.
    with closing(sqlite3.connect("")) as db:
        db.execute("CREATE TABLE raw(source TEXT, external_id TEXT, kind TEXT)")
        for entry in spec["sources"]:
            path = folder / entry["path"]
            if sha(path) != entry["sha256"]:
                raise ValueError(entry["id"])
            with path.open("rb") as lines:
                db.executemany("INSERT INTO raw VALUES(?,?,?)", (
                    (entry["id"], json.loads(line)["id"], entry["type"]) for line in lines))
        return ordered_digest(db.execute("SELECT * FROM raw ORDER BY 1,2,3"))


def audit_a(folder, root):
    verify_pair(folder)
    spec = json.loads((folder / "manifest.json").read_bytes())
    size, digest = input_digest(folder, spec)
    with closing(sqlite3.connect((root/"a.sqlite").resolve().as_uri()+"?mode=ro", uri=True)) as db:
        count, actual = ordered_digest(db.execute(SQL["a"][1]))
        types = dict(db.execute("SELECT work_type,count(*) FROM etl_snapshot_entry GROUP BY work_type"))
        valid, canonical = db.execute("""
            SELECT count(*),count(DISTINCT work_id) FROM etl_observation WHERE eligible=1 AND deleted=0
        """).fetchone()
        simulated = db.execute("SELECT count(*) FROM etl_snapshot_entry WHERE simulated=1").fetchone()[0]
    report = dict(raw=size, valid=valid, duplicate=valid-canonical, canonical=canonical,
                  public=sum(types.values()), real=count, simulated=simulated, by_type=types,
                  manifest_sha256=sha(folder/"manifest.json"), input_digest=digest, snapshot_digest=actual)
    if (digest != actual or count != size or canonical != size or simulated
            or types != {s["type"]: s["records"] for s in spec["sources"]}):
        raise ValueError(report)
    return report


def audit(folder, a_dir, b_dir):
    verify_pair(folder)
    spec = json.loads((folder / "manifest.json").read_bytes())
    expected = {s["type"]: s["records"] for s in spec["sources"]}
    size, digest = input_digest(folder, spec)
    result = dict(manifest_sha256=sha(folder/"manifest.json"), expected=expected,
                  input_rows=size, ordered_input_sha256=digest)
    for group, root in (("a", a_dir), ("b", b_dir)):
        table, query = SQL[group]
        run = json.loads((root / (group+".json")).read_bytes())
        path = folder / ("manifest.json" if group=="a" else "manifest-b.json")
        if run["manifest_sha256"] != sha(path) or run["result"]["status"] != "SUCCEEDED":
            raise ValueError(group)
        if not run["same_task"] or run["first_batch"] != 500:
            raise ValueError("checkpoint or idempotency mismatch")
        with closing(sqlite3.connect((root/(group+".sqlite")).resolve().as_uri()+"?mode=ro", uri=True)) as db:
            types = dict(db.execute("SELECT work_type,count(*) FROM "+table+
                                    (" JOIN work USING(work_id)" if group=="b" else "")+
                                    " GROUP BY work_type"))
            count, observed = ordered_digest(db.execute(query))
            result[group] = dict(public_by_type=types, real_source_ids=count,
                                 ordered_source_sha256=observed)
    result["same_source_set"] = digest == result["a"]["ordered_source_sha256"] == result["b"]["ordered_source_sha256"]
    result["complete"] = result["same_source_set"] and all(
        result[g]["public_by_type"] == expected and result[g]["real_source_ids"] == spec["real"] for g in "ab")
    return result


if __name__ == "__main__":
    output, *args = map(Path, sys.argv[1:])
    if len(args) == 2:
        report = audit_a(*args)
        save(output / "a-audit.json", report)
    else:
        report = audit(*args) if args else fixture(output)
        save(output / ("audit.json" if args else "smoke.json"), report)
    print(report)
    if len(args) == 3 and not report["complete"]:
        sys.exit(1)
