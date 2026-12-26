import hashlib
import json
from datetime import UTC, datetime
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
    return psycopg.connect(dsn, connect_timeout=4, row_factory=dict_row)


def stamp(value=None):
    return (value or datetime.now(UTC)).astimezone(UTC).isoformat().replace("+00:00", "Z")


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


def migrate(dsn, down=False):
    name = "001_down.sql" if down else "001_up.sql"
    with open_db(dsn) as db:
        db.execute("SELECT pg_advisory_xact_lock(8201)")
        db.execute("CREATE TABLE IF NOT EXISTS b_schema_migration(version integer PRIMARY KEY)")
        applied = db.execute("SELECT 1 FROM b_schema_migration WHERE version=1").fetchone()
        if down and applied or not down and not applied:
            db.execute(Path(__file__).with_name("migrations").joinpath(name).read_text(encoding="utf-8"))
            if down:
                db.execute("DELETE FROM b_schema_migration WHERE version=1")
            else:
                db.execute("INSERT INTO b_schema_migration VALUES (1)")
