import hashlib
import json
import math
import secrets
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from etl.catalog import CatalogUnavailable, PublishedCatalog
from etl import real_catalog


TYPES = {"paper", "patent", "project", "award"}
SORTS = {"relevance", "year_desc", "year_asc"}


def now():
    return datetime.now(timezone.utc).isoformat()


def norm(value):
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    value = " ".join(value.split())
    return value.casefold()


def tokens(value):
    return [item for item in norm(value).split(" ") if item]


class ServiceError(ValueError):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


def search_params(query, work_type, year_from, year_to, page, page_size, sort):
    if sort not in SORTS or work_type not in (None, *TYPES):
        raise ServiceError("INVALID_INPUT", "筛选或排序值无效")
    try:
        page, page_size = int(page), int(page_size)
    except (TypeError, ValueError):
        raise ServiceError("INVALID_INPUT", "分页参数无效")
    if page < 1 or not 1 <= page_size <= 100:
        raise ServiceError("INVALID_INPUT", "分页范围无效")
    query = query or ""
    if max(len(query), len(norm(query))) > 200:
        raise ServiceError("INVALID_INPUT", "检索词过长")
    try:
        low = int(year_from) if year_from is not None else 1000
        high = int(year_to) if year_to is not None else 9999
    except (ValueError, TypeError) as exc:
        raise ServiceError("INVALID_INPUT", "年份无效") from exc
    if not 1000 <= low <= high <= 9999:
        raise ServiceError("INVALID_INPUT", "年份范围无效")
    return page, page_size, query, low, high


class Service:
    def __init__(self, db_path, *, catalog=None, initialize=True, connection=None):
        if connection is not None:
            # The request owns this read-only, release-checked DBLP connection.
            self.db = connection
            return
        self.catalog = catalog if catalog is not None else PublishedCatalog(db_path)
        self.db = sqlite3.connect(db_path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        if not initialize:
            return
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS svc_account(
          id TEXT PRIMARY KEY, password_hash TEXT NOT NULL, role TEXT NOT NULL,
          enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)));
        CREATE TABLE IF NOT EXISTS svc_session(
          token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES svc_account,
          expires_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS svc_claim(
          id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES svc_account,
          portal_id TEXT NOT NULL, evidence_ref TEXT NOT NULL, statement TEXT NOT NULL,
          status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED')),
          version INTEGER NOT NULL DEFAULT 1, reason TEXT, created_at TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS svc_pending_claim ON svc_claim(account_id,portal_id)
          WHERE status='PENDING';
        CREATE TABLE IF NOT EXISTS svc_grant(
          portal_id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES svc_account,
          claim_id TEXT NOT NULL UNIQUE REFERENCES svc_claim);
        CREATE TABLE IF NOT EXISTS svc_portal(
          portal_id TEXT PRIMARY KEY, account_id TEXT NOT NULL UNIQUE REFERENCES svc_account,
          biography TEXT NOT NULL DEFAULT '', interests_json TEXT NOT NULL DEFAULT '[]',
          version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL);
        """)

        self.db.executescript(Path(__file__).with_name("006_portal.sql").read_text(encoding="utf-8"))

    def close(self):
        self.db.close()

    def seed_account(self, account_id, password, role="user"):
        self.db.execute("INSERT OR REPLACE INTO svc_account(id,password_hash,role) VALUES(?,?,?)",
                        (account_id, self._hash(password), role))

    @staticmethod
    def _hash(password):
        return hashlib.sha256(password.encode("utf-8")).hexdigest()

    def login(self, account_id, password):
        row = self.db.execute("SELECT * FROM svc_account WHERE id=? AND enabled=1", (account_id,)).fetchone()
        if row is None or not secrets.compare_digest(row["password_hash"], self._hash(password)):
            raise ServiceError("UNAUTHENTICATED", "凭据无效")
        token = secrets.token_urlsafe(24)
        self.db.execute("INSERT INTO svc_session VALUES(?,?,datetime('now','+1 day'),0)",
                        (hashlib.sha256(token.encode()).hexdigest(), account_id))
        return token

    def principal(self, token):
        if not token:
            raise ServiceError("UNAUTHENTICATED", "需要登录")
        digest = hashlib.sha256(token.encode()).hexdigest()
        row = self.db.execute("""SELECT a.* FROM svc_session s JOIN svc_account a ON a.id=s.account_id
          WHERE s.token_hash=? AND s.revoked=0 AND a.enabled=1 AND s.expires_at>datetime('now')""", (digest,)).fetchone()
        if row is None:
            raise ServiceError("UNAUTHENTICATED", "会话无效")
        return row

    def logout(self, token):
        if token:
            self.db.execute("UPDATE svc_session SET revoked=1 WHERE token_hash=?",
                            (hashlib.sha256(token.encode()).hexdigest(),))

    def _published(self, scope, simulated=True):
        # The standalone catalog never falls back to synthetic or other scopes.
        if real_catalog.available(self.db, real_catalog.SCOPE, False):
            return []
        try:
            snapshot = self.catalog.read(scope, simulated=simulated)
        except CatalogUnavailable as exc:
            raise ServiceError("DEPENDENCY_UNAVAILABLE", str(exc)) from exc
        if snapshot is None:
            return []
        result = []
        for work in snapshot.works:
            value = dict(work)
            publication = value.get("publication_date")
            if "year" not in value and isinstance(publication, str) and publication[:4].isdigit():
                value["year"] = int(publication[:4])
            if "organization_ids" not in value and "authors" in value:
                value["organization_ids"] = sorted({
                    organization["institution_id"]
                    for author in value["authors"] or []
                    for organization in author.get("institutions", [])
                })
            result.append(value)
        return result

    @staticmethod
    def _score(row, query):
        wanted = set(tokens(query))
        if not wanted:
            return 0, False
        title, keywords, abstract = (norm(row.get(key, "")) for key in ("title", "keywords", "abstract"))
        if not all(any(token in field for field in (title, keywords, abstract)) for token in wanted):
            return None, False
        score = 5 * sum(token in title for token in wanted)
        score += 3 * sum(token in keywords for token in wanted)
        score += sum(token in abstract for token in wanted)
        return score, norm(row.get("title")) == norm(query)

    def search(self, scope="demo", query="", work_type=None, year_from=None, year_to=None,
               page=1, page_size=20, sort="relevance", simulated=True):
        page, page_size, query, low, high = search_params(
            query, work_type, year_from, year_to, page, page_size, sort)
        if real_catalog.available(self.db, scope, simulated):
            try:
                return real_catalog.search(self.db, norm(query), work_type, year_from, year_to,
                                           page, page_size, sort)
            except (ValueError, OverflowError) as exc:
                raise ServiceError("INVALID_INPUT", "年份无效") from exc
        rows = []
        for row in self._published(scope, simulated):
            if work_type and row.get("type") != work_type:
                continue
            year = row.get("year")
            if year_from is not None and (year is None or int(year) < int(year_from)):
                continue
            if year_to is not None and (year is None or int(year) > int(year_to)):
                continue
            score, exact = self._score(row, query)
            if score is None:
                continue
            row["_score"], row["_exact"] = score, exact
            rows.append(row)
        if sort == "relevance":
            rows.sort(key=lambda r: (-int(r["_exact"]), -r["_score"], -(r.get("year") or -1), str(r["work_id"])))
        elif sort == "year_desc":
            rows.sort(key=lambda r: (-(r.get("year") or -1), str(r["work_id"])))
        else:
            rows.sort(key=lambda r: (r.get("year") is None, r.get("year") or 0, str(r["work_id"])))
        total = len(rows)
        start = (page - 1) * page_size
        for row in rows:
            row.pop("_score", None); row.pop("_exact", None)
        return {"items": rows[start:start + page_size], "total": total, "page": page,
                "page_size": page_size, "total_pages": max(1, math.ceil(total / page_size))}

    def work_detail(self, work_id, scope="demo", simulated=True):
        """SPEC-M3-DESIGN-001 detail read from the current public snapshot."""
        if not str(work_id or "").strip():
            raise ServiceError("INVALID_INPUT", "成果 ID 不能为空")
        if real_catalog.available(self.db, scope, simulated):
            result = real_catalog.detail(self.db, work_id)
            if not result:
                raise ServiceError("NOT_FOUND", "成果不存在")
            return result
        for row in self._published(scope, simulated):
            if row.get("work_id") == work_id:
                return row
        raise ServiceError("NOT_FOUND", "成果不存在")

    def statistics(self, scope="demo", simulated=True):
        if real_catalog.available(self.db, scope, simulated):
            count = real_catalog.total(self.db)
            return dict(total=count, by_type={k: count if k == "paper" else 0 for k in sorted(TYPES)},
                        organizations=[], fields=[], unknown_year_count=0)
        rows = self._published(scope, simulated)
        by_type = {kind: sum(row.get("type") == kind for row in rows) for kind in sorted(TYPES)}
        organizations = {}
        fields = {}
        for row in rows:
            for key, target in (("organization_ids", organizations), ("field_ids", fields)):
                for value in set(row.get(key) or []):
                    target[value] = target.get(value, 0) + 1
        return {"total": len(rows), "by_type": by_type,
                "organizations": sorted(organizations.items(), key=lambda x: (-x[1], x[0])),
                "fields": sorted(fields.items(), key=lambda x: (-x[1], x[0])),
                "unknown_year_count": sum(row.get("year") is None for row in rows)}

    def create_claim(self, token, portal_id, evidence_ref, statement):
        principal = self.principal(token)
        if not all(isinstance(v, str) and v.strip() for v in (portal_id, evidence_ref, statement)):
            raise ServiceError("INVALID_INPUT", "认领字段不能为空")
        claim_id = secrets.token_hex(12)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if self.db.execute("SELECT 1 FROM svc_grant WHERE portal_id=?", (portal_id,)).fetchone():
                raise ServiceError("CONFLICT", "门户已被认领")
            self.db.execute("INSERT INTO svc_claim VALUES(?,?,?,?,?,'PENDING',1,NULL,?)",
                            (claim_id, principal["id"], portal_id, evidence_ref, statement, now()))
            self.db.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            self.db.execute("ROLLBACK")
            raise ServiceError("CONFLICT", "同一用户已有待审申请") from exc
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return self.claim(claim_id, token)

    def list_claims(self, token, *, admin=False):
        principal = self.principal(token)
        query = "SELECT * FROM svc_claim"
        args = ()
        if admin and principal["role"] != "admin":
            raise ServiceError("FORBIDDEN", "需要管理员权限")
        if not admin:
            query += " WHERE account_id=?"
            args = (principal["id"],)
        return [dict(row) for row in self.db.execute(query + " ORDER BY created_at DESC", args)]

    def profile(self, portal_id):
        row = self.db.execute("""SELECT p.biography,p.interests_json,p.version,p.updated_at
            FROM svc_grant g JOIN svc_claim c ON c.id=g.claim_id AND c.status='APPROVED'
            AND c.account_id=g.account_id AND c.portal_id=g.portal_id
            LEFT JOIN svc_profile p ON p.portal_id=g.portal_id WHERE g.portal_id=?""", (portal_id,)).fetchone()
        return dict(portal_id=portal_id, is_claimed=row is not None,
                    biography=(row["biography"] or "") if row else "",
                    interests=json.loads(row["interests_json"] or "[]") if row else [],
                    version=(row["version"] or 1) if row else 1,
                    updated_at=row["updated_at"] if row else None)

    def portal(self, portal_id):
        profile = self.profile(portal_id)
        if not profile["is_claimed"] and not self.db.execute(
                "SELECT 1 FROM svc_claim WHERE portal_id=?", (portal_id,)).fetchone():
            raise ServiceError("NOT_FOUND", "门户不存在")
        return profile

    def update_portal(self, token, portal_id, biography, interests, version):
        if (type(version) is not int or version < 1 or not isinstance(biography, str)
                or len(biography) > 1000 or not isinstance(interests, list)
                or not all(isinstance(i, str) and i.strip() for i in interests)
                or len("、".join(interests)) > 300):
            raise ServiceError("INVALID_INPUT", "门户资料或版本无效")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            actor = self.principal(token)["id"]
            grant = self.db.execute("""SELECT 1 FROM svc_grant g JOIN svc_claim c ON g.claim_id=c.id
                AND c.account_id=g.account_id AND c.portal_id=g.portal_id AND c.status='APPROVED'
                WHERE g.portal_id=? AND g.account_id=?""", (portal_id, actor)).fetchone()
            if not grant:
                raise ServiceError("FORBIDDEN", "没有门户维护权限")
            if self.profile(portal_id)["version"] != version:
                raise ServiceError("CONFLICT", "门户版本已变化")
            stamp = now()
            self.db.execute("""INSERT INTO svc_profile VALUES(?,?,?,?,?)
                ON CONFLICT(portal_id) DO UPDATE SET biography=excluded.biography,
                interests_json=excluded.interests_json, version=excluded.version,updated_at=excluded.updated_at""",
                (portal_id, biography, json.dumps(interests, ensure_ascii=False), version+1, stamp))
            self.db.execute("INSERT INTO svc_profile_history VALUES(?,?,?,?)", (portal_id, version+1, actor, stamp))
            result = self.profile(portal_id)
            self.db.execute("COMMIT")
            return result
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def verify_evidence(self, owner, portal_id, reference):
        if not isinstance(reference, str) or not self.db.execute("""
                SELECT 1 FROM svc_verified_evidence WHERE ref=? AND owner=? AND portal_id=?
                AND datetime(valid_until)>datetime('now')""", (reference, owner, portal_id)).fetchone():
            raise ServiceError("FORBIDDEN", "缺少与该账号和门户匹配的有效证明")

    def claim(self, claim_id, token):
        principal = self.principal(token)
        row = self.db.execute("SELECT * FROM svc_claim WHERE id=?", (claim_id,)).fetchone()
        if row is None or (row["account_id"] != principal["id"] and principal["role"] != "admin"):
            raise ServiceError("NOT_FOUND", "申请不可访问")
        return dict(row)

    def decide_claim(self, token, claim_id, decision, reason, *, version=None, verified=False):
        principal = self.principal(token)
        if principal["role"] != "admin":
            raise ServiceError("FORBIDDEN", "需要管理员权限")
        if decision not in ("APPROVED", "REJECTED") or not isinstance(reason, str) or not reason.strip():
            raise ServiceError("INVALID_INPUT", "审核决定或理由无效")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT * FROM svc_claim WHERE id=?", (claim_id,)).fetchone()
            if not row:
                raise ServiceError("NOT_FOUND", "申请不存在")
            if row["account_id"] == principal["id"]:
                raise ServiceError("FORBIDDEN", "申请人不能审核本人申请")
            if row["status"] != "PENDING" or (version is not None and version != row["version"]):
                raise ServiceError("CONFLICT", "申请已处理或版本变化")
            self.db.execute("INSERT INTO svc_review VALUES(?,?,?)", (claim_id, principal["id"], now()))
            if decision == "APPROVED":
                if verified:
                    self.verify_evidence(row["account_id"], row["portal_id"], row["evidence_ref"])
                try:
                    self.db.execute("INSERT INTO svc_grant VALUES(?,?,?)", (row["portal_id"], row["account_id"], claim_id))
                except sqlite3.IntegrityError:
                    raise ServiceError("CONFLICT", "门户已被认领")
            self.db.execute("UPDATE svc_claim SET status=?,version=version+1,reason=? WHERE id=?",
                            (decision, reason, claim_id))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return dict(self.db.execute("SELECT * FROM svc_claim WHERE id=?", (claim_id,)).fetchone())
