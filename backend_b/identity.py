import os
import secrets
from datetime import timezone, datetime, timedelta

from flask import g, request
from werkzeug.security import check_password_hash, generate_password_hash

from .db import Problem, fingerprint, identifier, invalid, open_db, text_field

COOKIE = "b_session"
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe())


def session(db):
    token = request.cookies.get(COOKIE, "")
    g.session_token = token
    if not token or len(token) > 128:
        return None
    return db.execute(
        "SELECT s.*,a.role,a.username FROM session s LEFT JOIN account a ON s.account_id=a.id "
        "WHERE secret_hash=%s AND seen_at > now()-interval '30 minutes' "
        "AND s.created_at > now()-interval '12 hours'", (fingerprint(token),),
    ).fetchone()


def new_session(db, account=None):
    g.session_token = secrets.token_urlsafe(32)
    return db.execute("INSERT INTO session VALUES (%s,%s,%s,now(),now()) RETURNING *",
                      (fingerprint(g.session_token), account, secrets.token_urlsafe(32))).fetchone()


def actor(admin=False):
    if not g.session or not g.session["account_id"]:
        raise Problem(401, "UNAUTHENTICATED", "Sign in to continue.")
    if admin and g.session["role"] != "admin":
        raise Problem(403, "FORBIDDEN", "Administrator access is required.")
    return g.session["account_id"]


def check_write(origin):
    csrf = request.headers.get("X-CSRF-Token", "")
    if (request.headers.get("Origin") != origin or not g.session or not csrf.isascii()
            or not secrets.compare_digest(csrf, g.session["csrf_token"])):
        raise Problem(403, "FORBIDDEN", "Refresh the session and submit from the application origin.")


def rate_limits():
    limits = tuple(int(os.getenv("SOFF_RATE_" + name, default)) for name, default in
                   (("ANONYMOUS", 60), ("READ", 120), ("WRITE", 30)))
    if min(limits) < 1:
        raise ValueError("Rate limits must be positive.")
    return limits


def rate_limit(dsn, limits):
    aid = g.session["account_id"] if g.session else None
    write = request.method not in ("GET", "HEAD")
    category = "write" if write else "read"
    limit = limits[2 if write else 1 if aid else 0]
    now = datetime.now(timezone.utc)
    minute = int(now.timestamp()) // 60
    subject = "account:" + aid if aid else "ip:" + (request.remote_addr or "unknown")
    with open_db(dsn) as db:
        count = db.execute("INSERT INTO rate_bucket VALUES (%s,%s,%s,1) "
                           "ON CONFLICT(subject,category,minute) DO UPDATE SET hits=rate_bucket.hits+1 RETURNING hits",
                           (subject, category, minute)).fetchone()["hits"]
    if count > limit:
        g.retry_after = 60 - now.second
        raise Problem(429, "RATE_LIMITED", "Too many requests.")


def session_json(db, row, browser=False):
    signed_in = bool(row["account_id"])
    if browser:
        if not signed_in:
            return {"csrf_token": row["csrf_token"], "user_id": None}
        grants = db.execute("SELECT scholar_id FROM portal WHERE owner=%s ORDER BY scholar_id", (row["account_id"],))
        return {"csrf_token": row["csrf_token"], "user_id": row["account_id"], "display_name": row["username"],
                "roles": [row["role"]], "scholar_ids": [p["scholar_id"] for p in grants]}
    return {"authenticated": signed_in, "account_id": row["account_id"],
            "roles": [row["role"]] if signed_in else [], "csrf_token": row["csrf_token"]}


def cookie_response(response, token, secure):
    if token:
        response.set_cookie(COOKIE, token, secure=secure, httponly=True, samesite="Lax", path="/")
    else:
        response.delete_cookie(COOKIE, secure=secure, httponly=True, samesite="Lax", path="/")
    return response


def login(db, data):
    username, password = text_field(data, "username"), data.get("password")
    if not isinstance(password, str) or not 1 <= len(password) <= 256:
        raise invalid("password")
    account = db.execute("SELECT * FROM account WHERE username=%s", (username,)).fetchone()
    if not check_password_hash(account["password_hash"] if account else DUMMY_HASH, password) or not account:
        raise Problem(401, "UNAUTHENTICATED", "The username or password is incorrect.")
    deleted = db.execute("DELETE FROM session WHERE secret_hash=%s", (fingerprint(g.session_token),))
    if not deleted.rowcount:
        raise Problem(403, "FORBIDDEN", "Refresh the session and try again.")
    row = new_session(db, account["id"])
    return {**row, "role": account["role"], "username": username}


def refresh_session(db):
    if g.session and g.session["seen_at"] < datetime.now(timezone.utc) - timedelta(minutes=1):
        db.execute("UPDATE session SET seen_at=now() WHERE secret_hash=%s", (fingerprint(g.session_token),))


def add_user(db, username, password, role):
    if not 12 <= len(password) <= 256:
        raise ValueError("Use a password of 12–256 characters.")
    username = text_field({"username": username}, "username")
    row = db.execute("INSERT INTO account VALUES (%s,%s,%s,%s) ON CONFLICT(username) DO NOTHING RETURNING id",
                     (identifier("acct_"), username, generate_password_hash(password), role)).fetchone()
    if not row:
        raise ValueError("Username already exists.")
    return row["id"]
