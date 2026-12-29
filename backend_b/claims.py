import io
import re
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

from PIL import Image
from psycopg.types.json import Jsonb
from pypdf import PdfReader
from etl_b.obs import ObsError

from .catalog import one, page_args
from .db import Problem, conflict, fingerprint, identifier, idem, invalid, missing, only, open_db, stamp, text_field, version_field

MAX_EVIDENCE = 10 * 1024 * 1024
MEDIA_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg"}
STATUSES = ("PENDING", "APPROVED", "REJECTED")


def media_type(content):
    try:
        if content.startswith(b"%PDF-"):
            document = PdfReader(io.BytesIO(content), strict=True)
            if document.is_encrypted or not document.pages:
                raise ValueError("empty or encrypted document")
            return "application/pdf"
        with Image.open(io.BytesIO(content), formats=list(MEDIA_TYPES)) as image:
            if image.width * image.height > 20_000_000:
                raise ValueError("image exceeds pixel limit")
            kind = MEDIA_TYPES[image.format]
            image.verify()
        with Image.open(io.BytesIO(content), formats=list(MEDIA_TYPES)) as image:
            image.load()
        return kind
    except Exception as exc:
        raise invalid("file", "Upload a readable PDF, JPEG, or PNG.") from exc


def scan(content, scanner, allow_demo):
    if not scanner:
        if allow_demo:
            return
        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "File scanning is unavailable.")
    with tempfile.TemporaryDirectory(prefix="soff-evidence-") as folder:
        path = Path(folder, "material")
        path.write_bytes(content)
        try:
            status = subprocess.run([scanner, "--no-summary", str(path)], timeout=30, check=False,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "File scanning is unavailable.") from exc
        if status == 1:
            raise invalid("file", "The file was rejected by the scanner.")
        if status != 0:
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "File scanning is unavailable.")


def evidence_json(row):
    return {"evidence_id": row["id"], "valid": row["available"],
            "processing_state": "READY" if row["available"] else "EXPIRED", "failure_reason": None,
            "media_type": row["media_type"], "created_at": stamp(row["created_at"])}


def object_io(store, method, eid, *args):
    if not store or store.prefix != "dev/b/evidence/" or not re.fullmatch(r"ev_[0-9a-f]{32}", eid):
        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Evidence storage unavailable.")
    try:
        return getattr(store, method)(store.prefix + eid, *args)
    except (ObsError, OSError) as exc:
        if method == "delete_object" and getattr(exc, "status", None) == 404:
            return
        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Evidence storage unavailable.") from None


def expire_evidence(db, store=None):
    # A receipt survives failed PUTs and aborted or uncertain commits. Never race a hold.
    if store:
        abandoned = db.execute("DELETE FROM b_object_receipt r WHERE created_at < now()-interval '24 hours' "
                               "AND NOT EXISTS (SELECT 1 FROM evidence e WHERE e.id=r.id) "
                               "RETURNING id").fetchall()
        for row in abandoned:
            object_io(store, "delete_object", row["id"])
    rows = db.execute(
        "SELECT id,object_digest FROM evidence e WHERE hold_reason IS NULL "
        "AND (payload IS NOT NULL OR object_digest IS NOT NULL) AND ("
        "(e.created_at < now()-interval '30 days' AND NOT EXISTS"
        " (SELECT 1 FROM claim_evidence x WHERE x.evidence_id=e.id)) OR ("
        " EXISTS (SELECT 1 FROM claim_evidence x WHERE x.evidence_id=e.id) AND NOT EXISTS"
        " (SELECT 1 FROM claim_evidence x JOIN claim c ON x.application_id=c.id WHERE x.evidence_id=e.id"
        " AND (c.decided_at IS NULL OR c.decided_at >= now()-interval '30 days')))) FOR UPDATE SKIP LOCKED"
    ).fetchall()
    for row in rows:
        if row["object_digest"]:
            object_io(store, "delete_object", row["id"])
        db.execute("UPDATE evidence SET payload=NULL,object_digest=NULL WHERE id=%s", (row["id"],))
    return len(rows)


def upload(db, aid, form, attachment, scanner, allow_demo, *, store=None, dsn=None):
    if not attachment or not attachment.filename or len(attachment.filename) > 255:
        raise invalid("file")
    content = attachment.stream.read(MAX_EVIDENCE + 1)
    if not 0 < len(content) <= MAX_EVIDENCE:
        raise invalid("file", "Maximum file size is 10 MiB.")
    kind = media_type(content)
    if attachment.mimetype not in (kind, "application/octet-stream"):
        raise invalid("file", "The declared media type and file contents disagree.")

    def persist():
        scan(content, scanner, allow_demo)
        eid = identifier("ev_")
        digest = None
        if store or not allow_demo:
            if not store:
                raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Private storage is required.")
            with open_db(dsn) as receipts:
                receipts.execute("INSERT INTO b_object_receipt(id) VALUES (%s)", (eid,))
            db.execute("DELETE FROM b_object_receipt WHERE id=%s", (eid,))
            digest = sha256(content).hexdigest()
            object_io(store, "put_object", eid, content, kind)
            if sha256(object_io(store, "get_object", eid)).hexdigest() != digest:
                raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Evidence verification failed.")
        row = db.execute("INSERT INTO evidence(id,owner,media_type,payload,object_digest) VALUES (%s,%s,%s,%s,%s) "
                         "RETURNING id,media_type,created_at,true AS available",
                         (eid, aid, kind, None if digest else content, digest)).fetchone()
        return evidence_json(row)

    return idem(db, aid, "evidence", {"request_key": form.get("request_key"),
                                     "digest": sha256(content).hexdigest(), "type": kind}, persist)


def evidence(db, aid, is_admin, eid, content=False, *, store=None, allow_local=False):
    columns = "e.id,e.media_type,e.created_at,(e.payload IS NOT NULL OR e.object_digest IS NOT NULL) AS available"
    if content:
        columns += ",e.payload,e.object_digest"
    row = db.execute(
        "SELECT " + columns + " FROM evidence e WHERE e.id=%s AND (e.owner=%s OR (%s AND EXISTS "
        "(SELECT 1 FROM claim_evidence x JOIN claim c ON c.id=x.application_id "
        "WHERE x.evidence_id=e.id AND (c.status='PENDING' OR c.reviewer=%s))))",
        (eid, aid, is_admin, aid)).fetchone()
    if not row:
        raise missing()
    if content and not row["available"]:
        raise missing()
    if content and row["object_digest"]:
        row["payload"] = object_io(store, "get_object", eid)
        if sha256(row["payload"]).hexdigest() != row["object_digest"]:
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Evidence verification failed.")
    elif content and not allow_local:
        raise missing()
    return row if content else evidence_json(row)


def audit(db, aid, op, rid, detail):
    db.execute("INSERT INTO audit(actor,operation,resource_id,detail) VALUES (%s,%s,%s,%s)", (aid, op, rid, Jsonb(detail)))


def claim_json(db, row, browser=False, version=None):
    refs = [r["evidence_id"] for r in db.execute(
        "SELECT evidence_id FROM claim_evidence WHERE application_id=%s ORDER BY evidence_id", (row["id"],))]
    values = {"scholar_id": row["scholar_id"], "status": row["status"], "version": row["version"],
              "submitted_at": stamp(row["submitted_at"]), "evidence_refs": refs}
    if browser:
        scholar = db.execute("SELECT payload FROM scholar WHERE release_id=%s AND id=%s",
                             (version["id"], row["scholar_id"])).fetchone()
        account = db.execute("SELECT username FROM account WHERE id=%s", (row["applicant"],)).fetchone()
        return {**values, "id": row["id"], "scholar_name": scholar["payload"]["name"] if scholar else row["scholar_id"],
                "applicant_id": row["applicant"], "applicant_name": account["username"], "statement": row["statement"],
                "reason": row["reason"], "previous_id": row["previous_id"],
                "decided_at": stamp(row["decided_at"]) if row["decided_at"] else None}
    return {**values, "application_id": row["id"], "review_reason": row["reason"],
            "previous_application_id": row["previous_id"]}


def list_claims(db, aid, args, browser, version, review=False):
    sql, params = ["SELECT * FROM claim WHERE true"], []
    if review:
        status = args.get("status")
        if status and status not in STATUSES:
            raise invalid("status")
        if status:
            sql.append("AND status=%s")
            params.append(status)
    else:
        sql.append("AND applicant=%s")
        params.append(aid)
    base = " ".join(sql)
    page, size = page_args(args)
    total = db.execute("SELECT count(*) n FROM (" + base + ") AS selected", params).fetchone()["n"]
    rows = db.execute(base + " ORDER BY submitted_at DESC, id LIMIT %s OFFSET %s",
                      [*params, size, (page - 1) * size])
    return {"items": [claim_json(db, row, browser, version) for row in rows], "total": total,
            "page": page, "page_size": size}


def claim_row(db, cid, aid=None, lock=False):
    sql, values = "SELECT * FROM claim WHERE id=%s", [cid]
    if aid is not None:
        sql += " AND applicant=%s"
        values.append(aid)
    if lock:
        sql += " FOR UPDATE"
    row = db.execute(sql, values).fetchone()
    if not row:
        raise missing()
    return row


def create_claim(db, aid, version, data, browser=False):
    only(data, "scholar_id evidence_refs request_key previous_application_id" + (" statement" if browser else ""))
    sid = text_field(data, "scholar_id")
    refs = data.get("evidence_refs")
    if (not isinstance(refs, list) or not 1 <= len(refs) <= 8
            or any(not isinstance(r, str) or len(r) > 128 or "\0" in r for r in refs)):
        raise invalid("evidence_refs")
    refs = sorted(set(refs))
    statement = text_field(data, "statement", 500, 0) if browser else ""
    previous = text_field(data, "previous_application_id") if data.get("previous_application_id") is not None else None
    data = {**data, "evidence_refs": refs}

    def create():
        one(db, "scholar", version, sid)
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("scholar:" + sid,))
        if db.execute("SELECT 1 FROM portal WHERE scholar_id=%s", (sid,)).fetchone():
            raise conflict("This portal already has a maintainer.")
        if previous:
            old = claim_row(db, previous, aid)
            if old["status"] != "REJECTED" or old["scholar_id"] != sid:
                raise invalid("previous_application_id")
        found = db.execute("SELECT id FROM evidence WHERE owner=%s AND id=ANY(%s) "
                           "AND (payload IS NOT NULL OR object_digest IS NOT NULL) FOR UPDATE",
                           (aid, refs)).fetchall()
        if len(found) != len(refs):
            raise invalid("evidence_refs", "Choose valid materials uploaded by this account.")
        row = db.execute("INSERT INTO claim(id,scholar_id,applicant,statement,previous_id,status) "
                         "VALUES (%s,%s,%s,%s,%s,'PENDING') ON CONFLICT DO NOTHING RETURNING *",
                         (identifier("claim_"), sid, aid, statement, previous)).fetchone()
        if not row:
            raise conflict("A pending claim already exists for this account and portal.")
        with db.cursor() as cur:
            cur.executemany("INSERT INTO claim_evidence VALUES (%s,%s)", [(row["id"], r) for r in refs])
        audit(db, aid, "claim.create", row["id"], {"scholar_id": sid})
        return claim_json(db, row, browser, version)

    suffix = ".browser" if browser else ""
    return idem(db, aid, "claim.create" + suffix, data, create)


def review_claim(db, aid, version, cid, data, browser=False):
    only(data, "decision reason expected_version request_key")
    decision = data.get("decision")
    if decision not in ("APPROVED", "REJECTED"):
        raise invalid("decision")
    reason = text_field(data, "reason", 1000)
    expected = version_field(data)

    def review():
        row = claim_row(db, cid, lock=True)
        if row["applicant"] == aid:
            raise Problem(403, "FORBIDDEN", "Reviewing your own application is prohibited.")
        if row["version"] != expected or row["status"] != "PENDING":
            raise conflict("The application changed. Refresh and review again.", "VERSION_CONFLICT")
        if decision == "APPROVED":
            sid = row["scholar_id"]
            one(db, "scholar", version, sid)
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("scholar:" + sid,))
            inserted = db.execute("INSERT INTO portal(scholar_id,owner,approved_claim) VALUES (%s,%s,%s) "
                                  "ON CONFLICT(scholar_id) DO NOTHING", (sid, row["applicant"], cid))
            if not inserted.rowcount:
                raise conflict("Another application already granted portal access.")
        row = db.execute("UPDATE claim SET status=%s,reason=%s,reviewer=%s,decided_at=now(),version=version+1 "
                         "WHERE id=%s RETURNING *", (decision, reason, aid, cid)).fetchone()
        audit(db, aid, "claim.review", cid, {"decision": decision, "reason": reason})
        return claim_json(db, row, browser, version)

    suffix = ".browser" if browser else ""
    return idem(db, aid, "claim.review" + suffix, {**data, "application_id": cid}, review)
