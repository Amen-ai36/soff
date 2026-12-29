import hashlib
import json
import time
from datetime import timezone, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class Problem(Exception):
    def __init__(self, status, code, message, field=None):
        super().__init__(message)
        self.status, self.code, self.field = status, code, field


def invalid(field, message="Check the supplied value."):
    return Problem(400, "INVALID_INPUT", message, field)


def missing():
    return Problem(404, "NOT_FOUND", "The resource could not be found.")


def conflict(message, code="CONFLICT"):
    return Problem(409, code, message)


def open_db(dsn):
    # Retry connection establishment only. Never replay a transaction.
    timeout = psycopg.conninfo.conninfo_to_dict(dsn).get("connect_timeout", 4)
    for attempt in range(2):
        try:
            return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=timeout)
        except psycopg.OperationalError as exc:
            if attempt or exc.sqlstate:
                raise
            time.sleep(0.15)


def stamp(value=None):
    return (value or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def identifier(prefix):
    return prefix + uuid4().hex


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def text_field(data, name, maximum=128, minimum=1):
    value = data.get(name)
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum or "\0" in value:
        raise invalid(name)
    return value.strip()


def version_field(data):
    value = data.get("expected_version")
    if type(value) is not int or not 1 <= value < 2**63:
        raise invalid("expected_version")
    return value


def only(data, allowed):
    extra = sorted(data.keys() - set(allowed.split()))
    if extra:
        raise invalid(extra[0], "Unexpected field.")


def idem(db, actor, operation, data, action):
    key = text_field(data, "request_key")
    digest = fingerprint({k: v for k, v in data.items() if k != "request_key"})
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
               (json.dumps([actor, operation, key]),))
    db.execute("DELETE FROM idempotency WHERE actor=%s AND operation=%s AND request_key=%s "
               "AND created_at <= now() - interval '24 hours'", (actor, operation, key))
    prior = db.execute("SELECT fingerprint,response FROM idempotency "
                       "WHERE actor=%s AND operation=%s AND request_key=%s", (actor, operation, key)).fetchone()
    if prior:
        if prior["fingerprint"] != digest:
            raise conflict("This request key was used for different data.", "IDEMPOTENCY_CONFLICT")
        return prior["response"]
    result = action()
    db.execute("INSERT INTO idempotency(actor,operation,request_key,fingerprint,response) VALUES (%s,%s,%s,%s,%s)",
               (actor, operation, key, digest, Jsonb(result)))
    return result


def migrate(dsn, down=False, *, cloud_only=False):
    root = Path(__file__).with_name("migrations")
    with open_db(dsn) as db:
        db.execute("SELECT pg_advisory_xact_lock(8201)")
        db.execute("CREATE TABLE IF NOT EXISTS b_schema_migration(version integer PRIMARY KEY)")
        applied = {r["version"] for r in db.execute("SELECT version FROM b_schema_migration")}
        for version in ((3, 2, 1) if down else (1, 2, 3)):
            if (cloud_only and version == 1) or (version in applied) != down:
                continue
            name = f"{version:03}_{'down' if down else 'up'}.sql"
            db.execute((root / name).read_text(encoding="utf-8"))
            if version == 2 and not down:
                from .catalog import normalized, batches
                with db.cursor(name="b_backfill") as rows:
                    rows.execute("SELECT release_id,id,payload->>'name' AS name FROM scholar WHERE name_norm IS NULL")
                    for batch in batches(rows):
                        with db.cursor() as cur:
                            cur.executemany("UPDATE scholar SET name_norm=%s WHERE release_id=%s AND id=%s",
                                            [(normalized(r["name"]), r["release_id"], r["id"]) for r in batch])
            if down:
                db.execute("DELETE FROM b_schema_migration WHERE version=%s", (version,))
            else:
                db.execute("INSERT INTO b_schema_migration VALUES (%s)", (version,))
