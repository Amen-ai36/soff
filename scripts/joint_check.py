"""Local dual-reader check and isolated native ETL runs. Put B checkout on PYTHONPATH."""
import json
import sqlite3
import sys
from tempfile import TemporaryDirectory
from contextlib import closing
from datetime import datetime, timezone
from itertools import islice, zip_longest
from pathlib import Path

from etl import sources as a
from etl.pipeline import Pipeline, RULE_VERSION
from scripts.joint_input import sha, save


# Keep the raw input and the derived B policy pinned even when a subset
# or an individual group is run separately.
REGISTERED = {
    "a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28":
        "3007c47dc8d6752235ebbcd4a255f32f8afa125cc656e5e5b8d05f3417e0779b",
    "4b0e5965a06055d817c768c4df1c46e08bbd4d8deb85eeae9dcd76b139aaad7b":
        "b17486103f796402c5c10744634eebc40d392e95243ccae1d0cf41d381b1991d",
    "db89d9b6c335325dd5179b1bdf28e1bda4e884da1853f5c3f061ba52c0ca3361":
        "a047e13e6617afbee21184689e00075333938ef79cf3543cbb91346de5e8f811",
}


def verify_pair(folder, generate=False):
    expected = REGISTERED.get(sha(folder / "manifest.json"))
    if not expected:
        raise ValueError("unregistered input manifest")
    if generate and not (folder / "manifest-b.json").exists():
        convert(folder)
    if sha(folder / "manifest-b.json") != expected:
        raise ValueError("unexpected B policy")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def convert(folder):
    path = folder / "manifest.json"
    spec = json.loads(path.read_bytes())
    spec["converted_from_manifest_sha256"] = sha(path)
    spec["converted_files"] = []
    for s in spec["sources"]:
        spec["converted_files"].append({k: s[k] for k in ("path", "sha256")})
        for key in ("store_fields", "display_fields"):
            fields = s["policy"][key]
            if "publication_date" in fields:
                fields.append("year")
                if s["type"] == "award":
                    fields.append("award_year")
            if s["type"] == "patent":
                fields.remove("patent_office")
                fields.remove("publication_number")
                fields.append("patent")
    save(folder / "manifest-b.json", spec)


def compare(folder):
    from etl_b import sources as b
    from etl_b.config import Config
    start = now()
    verify_pair(folder, generate=True)
    left, right = folder / "manifest.json", folder / "manifest-b.json"
    Config.from_env(dict(APP_ENV="test", APP_GROUP="b", ETL_DB_PATH="isolated.sqlite",
                         ETL_DATASET_VERSION=json.loads(left.read_bytes())["dataset_version"],
                         ETL_MANIFEST_SHA256=sha(left))).verify_manifest(right, b.load_manifest(right))
    counts = {}
    for x, y, entry in zip(a.load_manifest(left).sources, b.load_manifest(right).sources,
                           json.loads(left.read_bytes())["sources"], strict=True):
        if x.id != y.id or x.path != y.path or x.sha256 != y.sha256 or x.is_simulated or y.is_simulated:
            raise ValueError(x.id)
        n = 0
        for n, (u, v) in enumerate(zip_longest(a.source_rows(x), b.source_rows(y)), 1):
            if not u or u != v or not u.get("id") or not u.get("title"):
                raise ValueError((x.id, n))
        if n != entry["records"]:
            raise ValueError(x.id)
        counts[x.id] = n
    return dict(start=start, end=now(), identical_rows=counts, total=sum(counts.values()),
                manifest_sha256=sha(left), b_manifest_sha256=sha(right))


def subset(folder, dest, size):
    if size not in (10000, 100000):
        raise ValueError(size)
    verify_pair(folder)
    dest.mkdir()
    spec = json.loads((folder / "manifest.json").read_bytes())
    remaining = size
    for s in spec["sources"]:
        target = dest / s["path"]
        if sha(folder / s["path"]) != s["sha256"]:
            raise ValueError("source changed")
        with (folder / s["path"]).open("rb") as source, target.open("xb") as f:
            count = 0
            for line in islice(source, remaining):
                f.write(line)
                count += 1
        remaining -= count
        s.update(records=count, sha256=sha(target))
    if remaining or not count:
        raise ValueError(size)
    spec.update(real=size, scope=spec["scope"]+"-"+str(size), parent_sha256=sha(folder / "manifest.json"))
    save(dest / "manifest.json", spec)
    return compare(dest)


def test(folder, out, group):
    verify_pair(folder)
    start = now()
    db = out / (group+".sqlite")
    if db.exists():
        raise FileExistsError(db)
    if group == "a":
        with closing(Pipeline(db)) as pipe:
            path = folder / "manifest.json"
            tid = pipe.create(path, "joint", 500)
            first = pipe.run(tid, stop_after_batches=1)
            pipe.run(tid, resume=True)
            result = pipe.quality_report(tid)
            same = tid == pipe.create(path, "joint", 500)
    else:
        from etl_b.tasks import Scheduler, RULE_VERSION as B_RULE
        with closing(Scheduler(db)) as pipe:
            path = folder / "manifest-b.json"
            tid = pipe.create("joint", path, request_key="joint", batch_size=500)
            pipe.work_once(stop_after_batches=1)
            first = pipe.get(tid)
            pipe.work_once()
            result = {k:v for k,v in pipe.get(tid).items() if k in ("status","counts","processed_count")}
            same = tid == pipe.create("joint", path, request_key="joint", batch_size=500)
    return dict(start=start, end=now(), rule=RULE_VERSION if group=="a" else B_RULE,
                manifest_sha256=sha(path), initial_status=first["status"],
                first_batch=first.get("processed_count",first["checkpoint"]), same_task=same, result=result)


def replay(folder, out):
    """Re-run a finished small batch in disposable copies and reject a corrupted input."""
    from etl_b import sources as b
    from etl_b.tasks import Scheduler
    verify_pair(folder)
    size = json.loads((folder / "manifest.json").read_bytes())["real"]
    report = {}
    with TemporaryDirectory() as tmp:
        for group, reader in (("a", a), ("b", b)):
            path = folder / ("manifest.json" if group == "a" else "manifest-b.json")
            source = out / (group + ".sqlite")
            copy = Path(tmp) / source.name
            with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro", uri=True)) as src, \
                    closing(sqlite3.connect(copy)) as dst:
                src.backup(dst)
            if group == "a":
                with closing(Pipeline(copy)) as pipe:
                    result = pipe.run(pipe.create(path, "joint-replay", 500))
                    unchanged = result["published"]["counts"]["UNCHANGED"]
                    public = result["published"]["real_public_count"]
            else:
                with closing(Scheduler(copy)) as pipe:
                    tid = pipe.create("joint", path, request_key="joint-replay", batch_size=500)
                    pipe.work_once()
                    result = pipe.get(tid)
                    unchanged = result["counts"]["unchanged"]
                    public = pipe.conn.execute("SELECT count(*) FROM work WHERE active=1").fetchone()[0]
            if result["status"] != "SUCCEEDED" or unchanged != size or public != size:
                raise ValueError("replay mismatch")
            bad = Path(tmp) / path.name
            bad.write_bytes(path.read_bytes())
            first = reader.load_manifest(bad).sources[0]
            first.path.write_bytes(b"{}\n")
            try:
                next(reader.source_rows(first))
            except reader.SourceError as error:
                if error.code != "SOURCE_CONTRACT_MISMATCH":
                    raise
            else:
                raise ValueError("corrupted file accepted")
            report[group] = dict(unchanged=unchanged, public=public, rejected_corruption=True)
    return report


if __name__ == "__main__":
    folder, out = map(Path, sys.argv[1:3])
    mode = sys.argv[3]
    out.mkdir(exist_ok=True)
    if mode == "compare":
        report = compare(folder)
    elif mode == "subset":
        report = subset(folder, out / "input", int(sys.argv[4]))
    elif mode == "replay":
        report = replay(folder, out)
    elif mode in ("a", "b"):
        report = test(folder, out, mode)
    else:
        raise ValueError(mode)
    save(out / (mode+".json"), report)
    print(report)
    if mode in ("a", "b") and (report["result"]["status"] != "SUCCEEDED"
                              or not report["same_task"] or report["first_batch"] != 500):
        sys.exit(1)
