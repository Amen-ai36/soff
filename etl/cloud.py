"""A-group deployment smoke run. SQLite is an isolated staging area only."""
import argparse
import gzip
import hashlib
import json
import os
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen

from .deployment import Deployment, SMOKE_SHA, Conflict
from .normalize import RULE_VERSION
from .pipeline import TaskError
from .sources import digest, json_text


def encoded(value):
    return json_text(value).encode("utf-8")


def candidate(job, task_id):
    row = job._row(task_id)
    if row["status"] != "SUCCEEDED":
        raise Conflict("staging incomplete")
    result = job.pipeline.quality_report(task_id)
    snapshot = result["published"]["snapshot_id"]
    report = job.pipeline.quality_report(snapshot)
    documents = [json.loads(item[0]) for item in job.db.execute("""
        SELECT projection FROM etl_snapshot_entry WHERE snapshot_id=? ORDER BY work_id
    """, (snapshot,))]
    totals = report["published"]
    if len(documents) != totals["simulated_count"] + totals["real_public_count"]:
        raise Conflict("snapshot count mismatch")
    counts = totals["counts"]
    valid = counts["NEW"] + counts["UPDATED"] + counts["UNCHANGED"]
    # The registered smoke fixture is a full import with no existing works or policy exclusions.
    unique = len(documents)
    report["disposition"] = dict(read=report["checkpoint"], valid=valid, quarantine=counts["FAILED"],
                                 filtered=0, review=counts["CONFLICT"], withdrawn=counts["DELETED"],
                                 new=unique, updated=0, unchanged=0, duplicate=valid - unique)
    if valid + counts["FAILED"] + counts["CONFLICT"] + counts["DELETED"] != report["checkpoint"]:
        raise Conflict("input disposition mismatch")
    checksum = digest(documents)
    version = digest(["a", row["scope"], row["version"], SMOKE_SHA, RULE_VERSION, checksum])
    return version, documents, report


def archive(job, task_id, put):
    version, documents, report = candidate(job, task_id)
    prefix = "dev/a/datasets/member-02/" + version + "/" + report["published"]["snapshot_id"] + "/"
    parts = []

    def save(name, data):
        key = prefix + name
        put(key, data)
        parts.append(dict(key=key, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))

    raw = job.path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SMOKE_SHA:
        raise Conflict("manifest changed before archive")
    save("raw/manifest.json", raw)
    for source in job.manifest.sources:
        raw = source.path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source.sha256:
            raise Conflict("source changed before archive")
        save("raw/" + source.path.name, raw)
    for batch in job.db.execute("SELECT * FROM etl_batch WHERE task_id=? ORDER BY first_row", (task_id,)):
        rows = job.db.execute("""
            SELECT row_no,source_id,data FROM etl_staged WHERE task_id=? AND row_no BETWEEN ? AND ? ORDER BY row_no
        """, (task_id, batch["first_row"], batch["last_row"]))
        payload = b"".join(encoded([r[0], r[1], json.loads(r[2])]) + b"\n" for r in rows)
        save(f'batches/{batch["first_row"]:06d}.jsonl.gz', gzip.compress(payload, mtime=0))
    save("backup/snapshot.json.gz", gzip.compress(encoded(documents), mtime=0))
    save("quality.json", encoded(report))
    captured = job.db.execute("SELECT published_at FROM etl_snapshot WHERE id=?",
                              (report["published"]["snapshot_id"],)).fetchone()[0]
    receipt = dict(dataset=job.dataset, manifest_sha256=SMOKE_SHA, rule=RULE_VERSION, candidate_hash=version,
                   parts=parts, scope=job.manifest.scope, captured_at=captured)
    put(prefix + "manifest.json", encoded(receipt))
    return receipt


def obs_archive(job, task_id):
    import base64
    from obs import ObsClient, PutObjectHeader

    endpoint = "https://obs.cn-north-4.myhuaweicloud.com"
    bucket = "soff-team15-data"
    if (job.env.get("OBS_ENDPOINT"), job.env.get("OBS_BUCKET"), job.env.get("OBS_PREFIX")) != (
            endpoint, bucket, "dev/a/"):
        raise TaskError("incorrect A-group OBS settings")
    client = ObsClient(server=endpoint, security_provider_policy="ECS", timeout=30,
                       ssl_verify="/etc/ssl/certs/ca-certificates.crt", max_redirect_count=0)

    def put(key, data):
        checksum = base64.b64encode(hashlib.md5(data).digest()).decode()
        for attempt in range(3):
            response = client.putContent(bucket, key, data, headers=PutObjectHeader(md5=checksum))
            if response.status == 200:
                return
            if response.status not in (429, 500, 502, 503, 504) or attempt == 2:
                raise TaskError(f"OBS PUT failed: {response.status}")
            time.sleep(2 ** attempt)

    try:
        return archive(job, task_id, put)
    finally:
        client.close()


def index_documents(env, version, documents):
    from urllib.parse import urlsplit

    host = env["ELASTICSEARCH_URL"].rstrip("/")
    address = urlsplit(host)
    if (address.scheme != "https" or not address.hostname or address.username or address.password
            or address.path or address.query or address.fragment or env["ELASTICSEARCH_INDEX_PREFIX"] != "soff-dev-a"):
        raise TaskError("invalid CSS endpoint or A-group prefix")
    index = "soff-dev-a-" + version

    def request(path, data=None, media="application/json"):
        headers = {"Content-Type": media}
        if env.get("CSS_AUTHORIZATION"):
            headers["Authorization"] = env["CSS_AUTHORIZATION"]
        with urlopen(Request(host + "/" + index + path, data=data, headers=headers), timeout=30) as response:
            return json.load(response)

    expected = {doc["work_id"]: doc for doc in documents}
    body = bytearray()
    for key, doc in expected.items():
        body.extend(encoded({"index": {"_id": key}}) + b"\n" + encoded(doc) + b"\n")
    response = request("/_bulk?refresh=wait_for", bytes(body), "application/x-ndjson")
    if response["errors"] or request("/_count")["count"] != len(expected):
        raise Conflict("CSS bulk or count mismatch")
    actual = request("/_mget", encoded({"ids": list(expected)}))["docs"]
    if {item["_id"]: item.get("_source") for item in actual} != expected:
        raise Conflict("CSS document mismatch")


def publish(job, task_id):
    version, documents, report = candidate(job, task_id)
    env = job.env
    if not all(env.get(key) for key in ("DATABASE_URL", "ELASTICSEARCH_URL", "ELASTICSEARCH_INDEX_PREFIX")):
        raise TaskError("missing RDS or CSS deployment configuration")
    if not env["DATABASE_URL"].startswith(("postgresql://", "postgres://")):
        raise TaskError("PostgreSQL connection required")
    import psycopg
    from psycopg.types.json import Jsonb

    with psycopg.connect(env["DATABASE_URL"], connect_timeout=10, sslmode="verify-full") as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute("SET LOCAL statement_timeout='30s'")
        db.execute(Path(__file__).with_name("003_postgres.sql").read_text(encoding="utf-8"))
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("soff-a-" + job.manifest.scope,))
        current = db.execute("""
            SELECT r.sequence_no, r.data_version FROM soff_a_etl.published p
            JOIN soff_a_etl.release r USING(data_version) WHERE p.scope=%s
        """, (job.manifest.scope,)).fetchone()
        if current and current[0] >= job.manifest.version and current[1] != version:
            raise Conflict("a different or newer version is already published")
        db.execute("""
            INSERT INTO soff_a_etl.release
            (data_version,dataset,scope,sequence_no,manifest_sha,rule_version,snapshot_sha,quality)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (data_version) DO NOTHING
        """, (version, job.dataset, job.manifest.scope, job.manifest.version, SMOKE_SHA, RULE_VERSION,
              digest(documents), Jsonb(report)))
        with db.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO soff_a_etl.work VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING
            """, [(version, d["work_id"], d["is_simulated"], Jsonb(d)) for d in documents])
        rows = db.execute("SELECT document FROM soff_a_etl.work WHERE data_version=%s ORDER BY work_id", (version,))
        stored = [row[0] for row in rows]
        if stored != documents:
            raise Conflict("RDS document mismatch")
        index_documents(env, version, stored)
        db.execute("""
            INSERT INTO soff_a_etl.published VALUES (%s,%s)
            ON CONFLICT (scope) DO UPDATE SET data_version=excluded.data_version
        """, (job.manifest.scope, version))
    return version


def smoke(job, mode):
    types = sorted({s.work_type for s in job.manifest.sources})
    first = job.create("deployment", "smoke-start", job.dataset, types)["task_id"]
    if job.get(first)["state"] == "PENDING":
        job.stage(first, stop_after_batches=1)
    stopped = job.get(first)
    if stopped["state"] != "STOPPED" or stopped["processed_count"] != 3:
        raise Conflict("unexpected stop point")
    try:
        job.action("deployment", "retry-old", first, "RETRY", stopped["version"])
    except Conflict:
        pass
    else:
        raise Conflict("stopped task unexpectedly retried")
    task_id = job.create("deployment", "smoke-continue", job.dataset, types, first)["task_id"]
    current = job.get(task_id)
    if mode == "publish" and current["state"] == "FAILED":
        job.action("deployment", "publish-retry-" + str(current["version"]), task_id, "RETRY", current["version"])
    job.stage(task_id)
    version, documents, report = candidate(job, task_id)
    result = dict(processed=report["checkpoint"], source_counts=report["input_rows_by_source"],
                  disposition=report["disposition"], task_id=task_id,
                  simulated=report["published"]["simulated_count"], real=report["published"]["real_public_count"],
                  checkpoint=3, candidate_hash=version, batches=report["committed_batches"])
    if (result["processed"], result["simulated"], result["real"], result["batches"]) != (8, 6, 0, 3):
        raise Conflict("frozen dataset counts differ")
    if report["disposition"]["duplicate"] != 1 or report["disposition"]["quarantine"] != 1:
        raise Conflict("unexpected duplicate or quarantine count")
    if mode == "archive":
        receipt = obs_archive(job, task_id)
        result["uploaded_objects"] = len(receipt["parts"]) + 1
        result["archive_manifest"] = receipt["parts"][0]["key"].removesuffix("raw/manifest.json") + "manifest.json"
    if mode == "publish":
        def deliver(current, identity):
            obs_archive(current, identity)
            return publish(current, identity)

        result["data_version"] = job.finalize(task_id, deliver)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "archive", "publish"])
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        with closing(Deployment(args.manifest)) as job:
            print(json.dumps(smoke(job, args.mode), sort_keys=True))
    except Exception as exc:
        detail = str(exc) if isinstance(exc, TaskError) else type(exc).__name__
        print("ETL deployment failed:", detail, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
