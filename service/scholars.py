"""Read-only DBLP projections for SPEC-M3-DBLP-001."""
import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from etl import real_catalog
from .domain import norm, ServiceError, TYPES


def integer(value, low=1, high=2**31-1):
    if not str(value).isascii() or not str(value).isdigit() or len(str(value)) > 10:
        raise ServiceError("INVALID_INPUT", "需要整数参数")
    result = int(value)
    if not low <= result <= high:
        raise ServiceError("INVALID_INPUT", "参数超出范围")
    return result


def readonly(path):
    return Path(path).resolve().as_uri() + "?mode=ro"


@contextmanager
def catalog(paths):
    if not paths:
        raise ServiceError("DEPENDENCY_UNAVAILABLE", "尚未配置署名索引")
    source, index = paths
    with closing(sqlite3.connect(readonly(source), uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ? AS people", (readonly(index),))
        db.execute("PRAGMA query_only=ON")
        info = db.execute("""SELECT r.report, i.people FROM real_release r
                             JOIN people.release_info i ON i.report=r.report""").fetchone()
        if not info:
            raise ServiceError("DEPENDENCY_UNAVAILABLE", "署名索引和成果批次不一致")
        yield Directory(db, json.loads(info["report"]), info["people"])


class Directory:
    def __init__(self, db, report, count):
        self.db = db
        self.report = report
        self.version = report["scope"] + "-" + report["prefix_sha256"][:16]
        self.timestamp = report["built_at"]
        self.count = count

    def context(self, supplied, *filters):
        key = json.dumps([self.version, self.timestamp, *filters])
        expected = hashlib.sha256(key.encode()).hexdigest()
        if supplied is not None and supplied != expected:
            raise ServiceError("CONFLICT", "数据版本或查询条件已变化，请刷新")
        return expected

    def page(self, rows, total, page, size, context):
        return dict(items=rows, page=page, page_size=size, total=total, data_version=self.version,
                    updated_at=self.timestamp, query_context=context)

    def scholar(self, sid):
        row = self.db.execute("SELECT rowid,name FROM identity WHERE sid=?", (sid,)).fetchone()
        if not row:
            raise ServiceError("NOT_FOUND", "未收录该学者")
        aliases = self.db.execute("SELECT name FROM spelling WHERE person=? AND name<>?", tuple(row))
        return dict(scholar_id=sid, name=row["name"], aliases=[r[0] for r in aliases],
                    institution_ids=[], field_ids=[], version=1)

    def search(self, name, page, size, supplied, restricted):
        text = norm(name)
        if max(len(name), len(text)) > 200:
            raise ServiceError("INVALID_INPUT", "姓名最多 200 个字符")
        context = self.context(supplied, "name", text, size, restricted)
        offset = (page - 1) * size
        if restricted:
            return self.page([], 0, page, size, context)
        if not text:
            count = self.count
            ids = self.db.execute("SELECT sid FROM identity ORDER BY sid LIMIT ? OFFSET ?", (size, offset))
        else:
            terms = sorted(set(text.split()))
            long = ['"' + t.replace('"', '""') + '"' for t in terms if len(t) >= 3]
            conditions, args = [], []
            if long:
                conditions.append("names MATCH ?")
                args.append(" AND ".join(long))
            for term in terms:
                if len(term) < 3:
                    conditions.append("instr(folded,?)>0")
                    args.append(term)
            where = " FROM names WHERE " + " AND ".join(conditions)
            count = self.db.execute("SELECT count(DISTINCT person)" + where, args).fetchone()[0]
            ids = self.db.execute("""
                SELECT sid FROM identity JOIN (SELECT person,max(folded=?) exact""" + where + """
                GROUP BY person) m ON identity.rowid=m.person
                ORDER BY exact DESC,sid LIMIT ? OFFSET ?""", (text, *args, size, offset))
        return self.page([self.scholar(r[0]) for r in ids], count, page, size, context)

    def work(self, row):
        observed = self.timestamp
        return dict(work_id=row["work_id"], type="paper", title=row["title"], doi=row["doi"], year=row["year"],
                    scholar_ids=list(dict.fromkeys(a[2] for a in json.loads(row["authors"]))),
                    institution_ids=[], field_ids=[], simulation=False, version=1, updated_at=observed,
                    sources=[dict(source_id="dblp", source_url="https://dblp.org/rec/" + row["external_id"],
                                  observed_at=observed, simulation=False)])

    def works(self, sid, category, page, size, supplied=None):
        if category not in TYPES:
            raise ServiceError("INVALID_INPUT", "成果分类无效")
        context = self.context(supplied, "portal", sid, category, size)
        if category != "paper":
            return self.page([], 0, page, size, context)
        rows = self.db.execute("""SELECT p.* FROM identity i JOIN signature s ON i.rowid=s.person
            JOIN paper p ON p.rowid=s.paper_id WHERE i.sid=? ORDER BY p.year DESC,p.work_id""", (sid,))
        start = (page - 1) * size
        items = []
        total = 0
        for total, row in enumerate(rows, 1):
            if start < total <= start + size:
                items.append(self.work(row))
        return self.page(items, total, page, size, context)

    def portal(self, svc, sid, size):
        scholar = self.scholar(sid)
        profile = svc.profile(sid)
        sections = {k: self.works(sid, k, 1, size) for k in sorted(TYPES)}
        return dict(scholar=scholar, is_claimed=profile["is_claimed"], biography=profile["biography"],
                    interests=profile["interests"], version=profile["version"], data_version=self.version,
                    updated_at=profile["updated_at"] or self.timestamp, **sections)

    def graph(self, query, one, restricted):
        limit = integer(one("edge_limit", 100), high=200)
        types = sorted(set(query.get("type", [])))
        if not set(types) <= TYPES:
            raise ServiceError("INVALID_INPUT", "成果类型无效")
        low = integer(one("year_from", 1000), 1000, 9999)
        high = integer(one("year_to", 9999), low, 9999)
        context = self.context(one("query_context"), "edges", low, high, types, restricted)
        a = b = 0
        cursor = one("cursor")
        if cursor:
            parts = cursor.split(".")
            if len(parts) != 3:
                raise ServiceError("INVALID_INPUT", "游标无效")
            if parts[0] != context:
                raise ServiceError("CONFLICT", "当前游标不适用于该查询")
            a, b = integer(parts[1]), integer(parts[2])
        rows = []
        if not restricted and (not types or "paper" in types):
            rows = self.db.execute("""SELECT a,b,group_concat(paper_id) FROM pair INDEXED BY supports
                WHERE (a,b)>(?,?) AND year BETWEEN ? AND ? GROUP BY a,b ORDER BY a,b LIMIT ?""",
                (a, b, low, high, limit + 1)).fetchall()
        nodes, edges = {}, []
        for a, b, ids in rows[:limit]:
            for person in (a, b):
                if person not in nodes:
                    nodes[person] = dict(self.db.execute(
                        "SELECT sid AS scholar_id,name FROM identity WHERE rowid=?", (person,)).fetchone())
            works = [r[0] for r in self.db.execute(
                "SELECT work_id FROM paper WHERE rowid IN (SELECT value FROM json_each(?)) ORDER BY work_id",
                ("[" + ids + "]",))]
            edges.append(dict(source_scholar_id=nodes[a]["scholar_id"], target_scholar_id=nodes[b]["scholar_id"],
                              supporting_work_ids=works, weight=len(works)))
        more = len(rows) > limit
        return dict(data_version=self.version, updated_at=self.timestamp, query_context=context,
                    counting_rule="每篇论文按不同署名编号的无序对计一次", nodes=list(nodes.values()),
                    edges=edges, truncated=more, next_cursor=f"{context}.{a}.{b}" if more else None)


def public_read(directory, service, path, query):
    def one(key, default=None):
        return query.get(key, [default])[0]

    if one("scope", real_catalog.SCOPE) != real_catalog.SCOPE or one("simulated", "false") != "false":
        raise ServiceError("INVALID_INPUT", "仅支持 DBLP 真实论文范围")
    restricted = {k: query[k] for k in ("institution_ids", "field_ids") if query.get(k)}
    if path == "statistics/cooperations":
        return directory.graph(query, one, restricted)
    parts = path.split("/")
    page = integer(one("page", 1))
    size = integer(one("page_size", 20), high=100)
    if parts == ["scholars"]:
        return directory.search(one("name", ""), page, size, one("query_context"), restricted)
    sid = parts[1]
    if len(parts) == 2:
        return directory.scholar(sid)
    if parts[2:] == ["portal"]:
        return directory.portal(service, sid, size)
    if parts[2:] == ["portal", "works"]:
        directory.scholar(sid)
        return directory.works(sid, one("category"), page, size, one("query_context"))
    raise ServiceError("NOT_FOUND", "资源不存在")
