"""SPEC-M8-JOINT and SPEC-INTEGRATION-01: publication and frozen-input checks."""
import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import zip_longest
from pathlib import Path

from etl_b.sources import load_manifest

from .catalog import TYPES, SourceGuard, publish, to_stamp, upstream_db, upstream_release
from .import_etl import iter_works


def ordered_digest(rows):
    # A 91630b1, scripts/joint_audit.py: hash ordered source triples, not internal work IDs.
    digest = hashlib.sha256()
    prior = None
    count = 0
    for row in rows:
        key = row[:2]
        if prior is not None and key <= prior:
            raise ValueError("Duplicate or unordered source identity.")
        prior = key
        count += 1
        digest.update((json.dumps(tuple(row), separators=(",", ":")) + "\n").encode())
    return count, digest.hexdigest()


def verify_source_set(source, release, lock):
    # This frozen version has exactly one real source per published work. Restrict
    # the join to the selected snapshot so historical versions cannot mask omissions.
    size = lock["real"]
    if (release["status"] != "active" or release["group_code"] != "b"
            or release["input_hash"] != lock["b_manifest_fingerprint"]
            or release["rule_version"] != lock["rules"]["b"]
            or release["canonical_real"] != size or release["canonical_simulated"]):
        raise ValueError("Unexpected frozen release metadata.")
    params = (release["id"],)
    coverage = source.execute("""
        SELECT count(*), count(DISTINCT o.work_id) FROM snapshot s
        LEFT JOIN observation o ON o.work_id=s.work_id AND o.disposition='valid' AND o.withdrawn=0
        WHERE s.version_id=?
    """, params).fetchone()
    if tuple(coverage) != (size, size):
        raise ValueError("Expected exactly one active source per frozen work.")
    rows = source.execute("""
        SELECT o.source,o.source_record_id,o.work_type FROM observation o
        JOIN snapshot s USING(work_id) JOIN work w USING(work_id)
        WHERE s.version_id=? AND o.disposition='valid' AND o.withdrawn=0 AND o.simulated=0
          AND w.simulated=0 AND w.active=1 AND w.work_type=o.work_type
        ORDER BY o.source,o.source_record_id
    """, params)
    if ordered_digest(rows) != (size, lock["ordered_source_sha256"]):
        raise ValueError("Frozen source identity or type mismatch.")


def install_gate(path):
    # Explicit operation on an existing private B ETL copy, never create a blank source.
    uri = Path(path).resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.executescript(Path(__file__).with_name("migrations").joinpath("etl_gate.sql").read_text("utf8"))
        gate_token(db)


def gate_token(db):
    row = db.execute("SELECT identity,epoch FROM b_public_gate WHERE singleton=1").fetchone()
    triggers = db.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger' AND name IN "
                          "('b_work_changed','b_work_removed','b_observation_lost','b_observation_removed')").fetchone()
    if not row or triggers[0] != 4:
        raise ValueError("Incomplete publication guard.")
    return f"v3:{row[0]}:{row[1]}:"


def require_scale(version, formal=False):
    if version["real_count"] < (1_000_000 if formal else 10_000) or version["simulated_count"]:
        raise ValueError("The release does not satisfy the selected scale.")


def outbox_checkpoint(source, release):
    if release["group_code"] != "b":
        raise ValueError("Wrong ETL group.")
    version = release["id"]
    snapshots = source.execute("SELECT work_id FROM snapshot WHERE version_id=? ORDER BY work_id", (version,))
    events = source.execute("SELECT id,work_id,op,epoch FROM outbox WHERE version_id=? ORDER BY work_id", (version,))
    count = last = 0
    for item, event in zip_longest(snapshots, events):
        if (not item or not event or item["work_id"] != event["work_id"]
                or event["epoch"] != version or event["op"] != "upsert"):
            raise ValueError("The B outbox does not match the snapshot.")
        count += 1
        last = max(last, event["id"])
    if count != release["canonical_real"] + release["canonical_simulated"]:
        raise ValueError("Incomplete outbox.")
    return release["input_hash"], release["code"], count, last


def consume(db, path, *, real_only=True, formal=False, batch_size=1000, frozen=None):
    """Coalesce superseded full snapshots. The receipt and candidate commit together."""
    db.execute("SELECT pg_advisory_xact_lock(8202)")
    with closing(upstream_db(path)) as source:
        source.execute("BEGIN")
        release, fingerprint = upstream_release(source)
        if not release:
            raise ValueError("Expected exactly one active B snapshot.")
        checkpoint = outbox_checkpoint(source, release)
        token = gate_token(source) + fingerprint
        rows = iter_works(source, release)
        if real_only:
            rows = (row for row in rows if not row["simulated"])
            token = "real:" + token
        if formal and (not real_only or release["canonical_simulated"]):
            raise ValueError("The formal B input must be real only.")
        if formal:
            if not frozen:
                raise ValueError("A frozen manifest is required.")
            verify_source(source, release, *frozen)
        result = publish(db, rows, to_stamp(release["created_at"]), token,
                         batch_size=batch_size, min_real=(1_000_000 if formal else 10_000) if real_only else 0,
                         checkpoint=checkpoint)
        if formal and result[1] != release["canonical_real"]:
            raise ValueError("The frozen source count changed.")
        if formal:
            counts = db.execute("SELECT type_counts FROM b_search_job WHERE release_id=%s",
                                (result[0],)).fetchone()["type_counts"]
            if not counts or set(counts) != set(TYPES) or sum(counts.values()) != result[1]:
                raise ValueError("The candidate does not cover all four work types.")
    with closing(SourceGuard(path)) as guard:
        guard.check(token)
    return result


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_inputs(manifest, common, expected):
    if not expected or file_hash(common) != expected or manifest.converted_from_manifest_sha256 != expected:
        raise ValueError("The shared manifest is not the approved one.")
    raw = json.loads(Path(common).read_text(encoding="utf8"))
    originals = {(s["id"], s["type"], s["sha256"]) for s in raw["sources"]}
    mapped = {(s.id, s.work_type, s.sha256) for s in manifest.sources}
    if (not manifest.dataset_version or raw["dataset_version"] != manifest.dataset_version
            or originals != mapped or len(originals) != len(raw["sources"]) or len(mapped) != len(manifest.sources)
            or {s.work_type for s in manifest.sources} != set(TYPES)):
        raise ValueError("The joint mapping does not match the original sources.")
    for entry in raw["sources"]:
        if not entry.get("license_ref") or entry.get("approved") is not True or entry.get("is_simulated") is not False:
            raise ValueError("The original source is not approved.")
    for source in manifest.sources:
        if not source.approved or source.is_simulated or file_hash(source.path) != source.sha256:
            raise ValueError("A frozen source failed verification.")


def verify_source(source, row, common, expected, expected_b):
    task = source.execute("SELECT manifest_path,manifest_hash FROM task WHERE id=? AND status='SUCCEEDED'",
                          (row["task_id"],)).fetchone()
    if not task or not expected_b or file_hash(task["manifest_path"]) != expected_b:
        raise ValueError("The B manifest is not frozen.")
    manifest = load_manifest(task["manifest_path"])
    if not manifest.fingerprint == row["input_hash"] == task["manifest_hash"]:
        raise ValueError("The source metadata changed.")
    verify_inputs(manifest, common, expected)
    unexpected = source.execute(
        "SELECT 1 FROM observation o LEFT JOIN task t ON o.task_id=t.id WHERE o.disposition='valid' "
        "AND o.withdrawn=0 AND o.work_id IS NOT NULL AND (t.manifest_hash IS NULL OR t.manifest_hash<>?) LIMIT 1",
        (manifest.fingerprint,)).fetchone()
    if unexpected:
        raise ValueError("Mixed ETL manifests.")
    if manifest.dataset_version == "soff-scale-1m-v1":
        path = Path(__file__).resolve().parents[1] / "docs/deliverables/05-implementation/freeze-v1/freeze.json"
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != "fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec":
            raise ValueError("Changed freeze lock.")
        lock = json.loads(raw)
        if expected != lock["sha256"]["manifest.json"] or expected_b != lock["sha256"]["manifest-b.json"]:
            raise ValueError("Unexpected frozen manifests.")
        verify_source_set(source, row, lock)
    return manifest


def formal_report(db, path, version, common, expected, expected_b):
    """Supplement check-cloud's full CSS reconciliation. Never infer team approval."""
    require_scale(version, True)
    return reconcile_source(db, path, version, common, expected, expected_b)


def reconcile_source(db, path, version, common, expected, expected_b):
    rid = version["id"]
    job = db.execute("SELECT * FROM b_search_job WHERE release_id=%s AND NOT pending AND indexed_at IS NOT NULL",
                     (rid,)).fetchone()
    with closing(upstream_db(path)) as source:
        source.execute("BEGIN")
        active = source.execute("SELECT * FROM data_version WHERE status='active'").fetchmany(2)
        if len(active) != 1:
            raise ValueError("Expected exactly one active snapshot.")
        row = active[0]
        if (not job or not (version["upstream_token"] or "").startswith("real:" + gate_token(source))
                or outbox_checkpoint(source, row) != (job["input_hash"], job["source_version"],
                                                      job["event_count"], job["last_event"])
                or row["canonical_real"] != version["real_count"] or row["canonical_simulated"]):
            raise ValueError("The release is not bound to the active outbox.")
        manifest = verify_source(source, row, common, expected, expected_b)
        ids = source.execute("SELECT work_id FROM snapshot WHERE version_id=? ORDER BY work_id", (row["id"],))
        with db.cursor(name="b_frozen_ids") as rows:
            rows.execute('SELECT id FROM work WHERE release_id=%s ORDER BY id COLLATE "C"', (rid,))
            if any(not a or not b or a["work_id"] != b["id"] for a, b in zip_longest(ids, rows)):
                raise ValueError("The frozen public IDs differ.")
    counts = {r["kind"]: r["n"] for r in db.execute(
        "SELECT payload->>'type' AS kind,count(*) n FROM work WHERE release_id=%s GROUP BY 1", (rid,))}
    if set(counts) != set(TYPES) or counts != job["type_counts"] or sum(counts.values()) != version["real_count"]:
        raise ValueError("Missing work types or inconsistent totals.")
    return {"types": counts, "manifest_sha256": expected, "b_manifest_sha256": expected_b,
            "source_version": job["source_version"], "outbox_events": job["event_count"],
            "rule_version": row["rule_version"], "dataset": manifest.dataset_version}
