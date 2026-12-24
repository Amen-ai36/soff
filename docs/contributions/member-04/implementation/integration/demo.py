"""Loopback-only course integration. Use behind the dedicated local nginx site."""

import json, os, secrets, sys, time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl
from urllib.error import HTTPError

from catalog import upstream, Catalog, Problem, require, now, page, digest
from service.domain import Service, ServiceError
from etl.management import TaskManager
from etl.pipeline import TaskError

BASE = Path(os.environ["M4_STATE"])
DB = BASE / "demo.db"
STORE = BASE / "state.json"
ORIGINS = {
    "http://localhost:17404",
    "http://127.0.0.1:17404",
    "https://localhost:17443",
    "https://127.0.0.1:17443",
}
sessions = {}
limits = defaultdict(deque)
token = lambda: secrets.token_urlsafe(32)
ident = lambda: secrets.token_hex(12)


def load_state():
    """Migrate once. Never replace a valid SQLite snapshot with an old sidecar."""
    db = svc.db
    db.execute(
        Path(__file__).with_name("004_001_demo_state.sql").read_text(encoding="utf8")
    )
    row = db.execute("SELECT payload FROM m4_state WHERE singleton=1").fetchone()
    if row:
        data = json.loads(row[0])
    elif STORE.exists():
        data = json.loads(STORE.read_text(encoding="utf8"))
    else:
        data = {"profiles": {}, "feedback": {}, "keys": {}}
    required = ("profiles", "feedback", "keys")
    if not isinstance(data, dict) or any(
        not isinstance(data.get(k), dict) for k in required
    ):
        raise ValueError("演示状态格式异常，请核对原始备份")
    kept = {k: data[k] for k in required}
    if not row:
        db.execute(
            "INSERT INTO m4_state(singleton,payload) VALUES (1,?)", (json.dumps(kept),)
        )
    return kept


def save():
    # Service uses autocommit. SQLite commits the mutations and replay keys together.
    if (
        svc.db.execute(
            "UPDATE m4_state SET payload=? WHERE singleton=1", (json.dumps(state),)
        ).rowcount
        != 1
    ):
        raise RuntimeError("缺少状态记录")


def initialize():
    global svc, manager, state
    os.umask(0o077)
    BASE.mkdir(parents=True, exist_ok=True)
    svc = Service(str(DB))
    state = load_state()
    manager = TaskManager(str(DB), {"demo": "etl/fixtures/manifest.json"})
    sessions.clear()
    limits.clear()
    accounts = BASE / "demo-users.json"
    if not accounts.exists():
        # After a database-only restore there are no plaintext credentials.
        # Rotate just the two course identities without replacing referenced rows.
        credentials = {
            name: secrets.token_urlsafe(15) for name in ("reader", "reviewer")
        }
        svc.db.execute("BEGIN IMMEDIATE")
        try:
            for name, password in credentials.items():
                if not svc.db.execute(
                    "UPDATE svc_account SET password_hash=? WHERE id=?",
                    (svc._hash(password), name),
                ).rowcount:
                    svc.seed_account(
                        name, password, "admin" if name == "reviewer" else "user"
                    )
                svc.db.execute(
                    "UPDATE svc_session SET revoked=1 WHERE account_id=?", (name,)
                )
            svc.db.commit()
        except Exception:
            svc.db.rollback()
            raise
        tmp = accounts.with_suffix(".tmp")
        tmp.write_text(json.dumps(credentials))
        tmp.replace(accounts)


def view_claim(row):
    return dict(
        application_id=row["id"],
        scholar_id=row["portal_id"],
        status=row["status"],
        version=row["version"],
        submitted_at=row["created_at"],
        review_reason=row["reason"],
        previous_application_id=None,
        evidence_refs=["demo-proof"],
    )


def view_task(t):
    aliases = {
        "DRAFT": "PENDING",
        "QUEUED": "PENDING",
        "PARTIAL_SUCCESS": "FAILED",
        "CANCELLED": "STOPPED",
    }
    return dict(
        task_id=t["id"],
        state=aliases.get(t["status"], t["status"]),
        processed_count=t["checkpoint"],
        version=max(1, int(t["attempt"] or 0) + 1),
        failure_summary="请核对任务" if t["error"] else None,
        data_version=str(t["version"]) if t["published"] else None,
        updated_at=now(),
    )


def claim_rows(s):
    # Only the isolated copy of the A service is used. Keep authorization in Service.
    principal = svc.principal(s["token"])
    rows = svc.db.execute(
        "SELECT id FROM svc_claim WHERE account_id=? OR ? ORDER BY rowid DESC",
        (principal["id"], principal["role"] == "admin"),
    )
    return [svc.claim(row[0], s["token"]) for row in rows]


def owner(sid):
    row = svc.db.execute(
        "SELECT account_id FROM svc_grant WHERE portal_id=?", (sid,)
    ).fetchone()
    return row[0] if row else None


def read(p, q, s):
    if p == ["demo", "published"]:
        term = q.get("q", "")
        n = int(q.get("page", 1))
        require(1 <= n <= 1000000 and len(term) <= 200)
        data = upstream(
            "works", {"q": term, "page": n, "page_size": 10, "scope": "openalex-sample"}, simulated=False
        )
        require(all(r.get("is_simulated") is False for r in data["items"]), 503)
        return dict(
            total=data["total"],
            items=[
                dict(
                    title=r.get("title"),
                    type=r["type"],
                    source=r.get("source_id"),
                    year=r.get("year"),
                    doi=r.get("doi"),
                )
                for r in data["items"]
            ],
        )
    if p == ["demo", "institutions"]:
        return Catalog().names
    if p[0] in ("works", "scholars", "statistics"):
        c = Catalog()
        if len(p) == 1 and p[0] in ("works", "scholars"):
            return c.search(p[0], q)
        if p == ["statistics", "distributions"]:
            return c.distribution(q)
        if p == ["statistics", "cooperations"]:
            return c.cooperations(q)
        if len(p) == 2 and p[0] == "works" and p[1] in c.by_id:
            return c.by_id[p[1]]
        if len(p) >= 2 and p[0] == "scholars" and p[1] in c.people:
            sid = p[1]
            if len(p) == 2:
                return c.people[sid]
            if p[2] == "portal":
                profile = state["profiles"].get(
                    sid, {"version": 1, "biography": None, "interests": []}
                )

                def category(kind):
                    rows = [
                        r
                        for r in c.works
                        if sid in r["scholar_ids"] and r["type"] == kind
                    ]
                    return {
                        **page(rows, q),
                        **c.meta(
                            kind,
                            {key: val for key, val in q.items() if key != "category"},
                        ),
                    }

                if len(p) == 4 and p[3] == "works":
                    return category(q["category"])
                return dict(
                    scholar=c.people[sid],
                    is_claimed=bool(owner(sid)),
                    **profile,
                    **{k: category(k) for k in ("paper", "award", "project", "patent")},
                    data_version=c.version,
                    updated_at=c.time
                )
        raise Problem(404, "记录不可用")
    require(s["user"], 401)
    if p == ["me", "claims"]:
        return page(
            [view_claim(r) for r in claim_rows(s) if r["account_id"] == s["user"]], q
        )
    if len(p) == 2 and p[0] == "claims":
        return view_claim(svc.claim(p[1], s["token"]))
    if len(p) == 2 and p[0] == "governance-requests":
        item = state["feedback"].get(p[1])
        require(item and item["owner"] == s["user"], 404)
        return item["result"]
    require(s["admin"], 403)
    if p == ["demo", "reviews"]:
        return dict(items=[view_claim(r) for r in claim_rows(s)])
    if p == ["demo", "snapshot"]:
        snapshot = svc.catalog.read("demo", simulated=True)
        if snapshot is None:
            return {"ready": False}
        result = svc.search(simulated=True, page_size=5)
        stats = svc.statistics(simulated=True)
        after = svc.catalog.read("demo", simulated=True)
        require(
            after
            and snapshot.id == after.id
            and result["total"] == sum(stats["by_type"].values()),
            409,
        )
        return dict(
            ready=True,
            version=snapshot.id,
            total=result["total"],
            count=sum(stats["by_type"].values()),
            titles=[r.get("title") or "无标题" for r in result["items"]],
        )
    if p == ["demo", "tasks"]:
        return dict(items=[view_task(t) for t in manager.list()["items"]])
    if len(p) == 3 and p[:2] == ["admin", "collection-tasks"]:
        return view_task(manager.inspect(p[2]))
    raise Problem(404, "未提供该接口")


def write(p, b, s, method):
    user = s["user"]
    if method == "PATCH" and len(p) == 3 and p[:2] == ["me", "portals"]:
        sid = p[2]
        require(owner(sid) == user, 403)
        version = state["profiles"].get(sid, {}).get("version", 1)
        require(b["expected_version"] == version, 409)
        bio, fields = b["biography"], b["interests"]
        require(
            isinstance(bio, str)
            and len(bio) <= 1000
            and isinstance(fields, list)
            and all(isinstance(v, str) for v in fields)
        )
        state["profiles"][sid] = dict(
            biography=bio, interests=fields, version=version + 1
        )
        return 200, dict(
            resource_id=sid,
            version=version + 1,
            saved=True,
            projection_status="PUBLISHED",
            updated_at=now(),
        )
    require(method == "POST", 405)
    if p == ["claims"]:
        require(not s["admin"], 403)
        sid = b["scholar_id"]
        require(sid in Catalog().people and b["evidence_refs"] == ["demo-proof"])
        require(not owner(sid), 409)
        r = svc.create_claim(s["token"], sid, "demo-proof", "课程演示认领")
        return 201, view_claim(r)
    if p == ["governance-requests"]:
        w = Catalog().by_id.get(b["work_id"])
        require(w and b["reason"].strip() and b["proposed_changes"]["title"].strip())
        require(w["version"] == b["expected_version"], 409)
        result = dict(
            request_id=ident(),
            work_id=w["work_id"],
            state="RECEIVED",
            version=1,
            created_at=now(),
        )
        state["feedback"][result["request_id"]] = dict(
            owner=user, input=b, result=result
        )
        return 201, result
    require(s["admin"], 403)
    if len(p) == 4 and p[:2] == ["admin", "claims"] and p[3] == "reviews":
        row = svc.claim(p[2], s["token"])
        require(row["account_id"] != user, 403)
        require(row["version"] == b["expected_version"], 409)
        r = svc.decide_claim(s["token"], p[2], b["decision"], b["reason"])
        return 200, view_claim(r)
    if p == ["admin", "collection-tasks"]:
        require(
            b["source_configuration_id"] == "demo"
            and set(b["work_types"]) == {"paper", "project", "patent", "award"}
        )
        if b.get("previous_task_id"):
            tid = b["previous_task_id"]
            require(manager.inspect(tid)["status"] == "STOPPED", 409)
            return 202, view_task(manager.launch(tid, resume=True))
        t = manager.create("demo", request_key=b["request_key"], batch_size=1)
        return 202, view_task(manager.launch(t["id"]))
    if len(p) == 4 and p[:2] == ["admin", "collection-tasks"]:
        tid = p[2]
        t = view_task(manager.inspect(tid))
        require(b["expected_version"] == t["version"], 409)
        if p[3] == "stop-requests":
            manager.stop(tid)
            intent = "STOP"
        elif p[3] == "retry-requests":
            require(t["state"] in ("RETRY_WAIT", "FAILED"), 409)
            require(manager.launch(tid)["execution_accepted"], 409)
            intent = "RETRY"
        else:
            raise Problem(404, "无此操作")
        return 202, dict(
            command_id=ident(),
            task_id=tid,
            intent=intent,
            command_state="ACCEPTED",
            version=t["version"],
            updated_at=now(),
        )
    raise Problem(404, "未提供该接口")


def persist(p, b, s, method, stamp):
    global state
    try:
        cache = state["keys"]
        for key in list(cache):
            if stamp - cache[key][0] > 86400:
                del cache[key]
        key = json.dumps([s["user"], method, p, b["request_key"]])
        if key in cache:
            _, prev, result = cache[key]
            require(prev == digest(b), 409)
            return result
        result = write(p, b, s, method)
        cache[key] = [stamp, digest(b), result]
        save()
        return result
    except Exception:
        # Discard dirty in-memory changes on validation, disk or serialization failure.
        state = load_state()
        raise


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def rotate(self, user=None, auth=None, admin=False):
        old = sessions.pop(self.sid, None)
        if old:
            svc.logout(old["token"])
        self.sid = token()
        sessions[self.sid] = dict(
            user=user,
            admin=admin,
            token=auth,
            csrf=token(),
            start=time.time(),
            last=time.time(),
        )

    def dispatch(self):
        url = urlsplit(self.path)
        require(url.path.startswith("/api/v1/"), 404)
        p = url.path[8:].split("/")
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        self.sid = cookies["m4sid"].value if "m4sid" in cookies else ""
        stamp = time.time()
        for sid, v in list(sessions.items()):
            if stamp - v["last"] > 1800 or stamp - v["start"] > 43200:
                svc.logout(v["token"])
                del sessions[sid]
        if self.sid not in sessions:
            self.rotate()
        s = sessions[self.sid]
        s["last"] = stamp
        method = self.command
        bucket = limits[(s["user"], method == "GET")]
        while bucket and bucket[0] < stamp - 60:
            bucket.popleft()
        require(
            len(bucket) < ((120 if s["user"] else 60) if method == "GET" else 30), 429
        )
        bucket.append(stamp)
        if method != "GET":
            origin = self.headers.get("Origin", "")
            require(
                origin in ORIGINS
                and urlsplit(origin).netloc == self.headers.get("Host"),
                403,
            )
            require(
                secrets.compare_digest(s["csrf"], self.headers.get("X-CSRF-Token", "")),
                403,
            )
            size = int(self.headers.get("Content-Length", "0"))
            require(0 <= size <= 16384, 413)
            b = json.loads(self.rfile.read(size)) if size else {}
            require(isinstance(b, dict))
        if p == ["auth", "session"]:
            if method == "DELETE":
                self.rotate()
                return 204, None
            if method == "POST":
                auth = svc.login(b["username"], b["password"])
                self.rotate(b["username"], auth, svc.principal(auth)["role"] == "admin")
                s = sessions[self.sid]
            require(method in ("GET", "POST"), 405)
            return 200, dict(
                authenticated=bool(s["user"]),
                account_id=s["user"],
                roles=(["admin"] if s["admin"] else ["user"]) if s["user"] else [],
                csrf_token=s["csrf"],
            )
        if method == "GET":
            return 200, read(p, dict(parse_qsl(url.query)), s)
        require(s["user"], 401)
        k = b["request_key"]
        require(isinstance(k, str) and 1 <= len(k) <= 128)
        return persist(p, b, s, method, stamp)

    def handle_api(self):
        self.sid = ""
        result = None
        try:
            status, result = self.dispatch()
        except Problem as e:
            status = e.status
        except ServiceError as e:
            status = {
                "CONFLICT": 409,
                "FORBIDDEN": 403,
                "UNAUTHENTICATED": 401,
                "NOT_FOUND": 404,
            }.get(e.category, 400)
        except HTTPError as e:
            status = 400 if e.code == 400 else 503
        except (ValueError, KeyError, AttributeError, TypeError, TaskError):
            status = 400
        except Exception as e:
            print(type(e).__name__, file=sys.stderr)
            status = 503
        if status >= 400:
            result = dict(
                code=str(status),
                message="请检查输入内容或刷新后重试。",
                trace_id=ident(),
                field_errors=[],
            )
        body = json.dumps(result).encode() if result is not None else b""
        self.send_response(status)
        if status == 429:
            self.send_header("Retry-After", "60")
        if self.sid in sessions:
            self.send_header(
                "Set-Cookie",
                "m4sid=" + self.sid + "; HttpOnly; Secure; SameSite=Lax; Path=/",
            )
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_DELETE = do_PATCH = handle_api


if __name__ == "__main__":
    initialize()
    with HTTPServer(("127.0.0.1", 18084), Handler) as server:
        try:
            server.serve_forever()
        finally:
            manager.close()
            svc.close()
