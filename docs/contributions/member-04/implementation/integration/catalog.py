"""Read-only translation of the small published A-service fixture. No access to its tables."""

import hashlib
import itertools
import json
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from service.domain import norm


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


class Problem(Exception):
    def __init__(self, status, msg):
        self.status, self.msg = status, msg


def require(ok, status=400, msg="请检查输入。"):
    if not ok:
        raise Problem(status, msg)


def upstream(path, params, *, simulated=True):
    query = urllib.parse.urlencode(
        dict(params, simulated="true" if simulated else "false")
    )
    with urllib.request.urlopen(
        "http://127.0.0.1:8080/api/v1/" + path + "?" + query, timeout=4
    ) as response:
        return json.load(response)


def page(rows, q):
    n, size = int(q.get("page", 1)), int(q.get("page_size", 5))
    require(n >= 1 and 1 <= size <= 100)
    return dict(
        total=len(rows), page=n, page_size=size, items=rows[(n - 1) * size : n * size]
    )


class Catalog:
    def __init__(self):
        raw = upstream("works", {"page_size": 100})
        require(
            raw["total"] == len(raw["items"]) <= 100,
            503,
            "联调快照超出范围，请切换正式接口。",
        )
        self.version = "A-" + digest(raw["items"])
        self.time = now()
        self.by_id = {}
        self.people = {}
        self.names = {}
        for r in raw["items"]:
            require(r.get("is_simulated") is True, 503, "仅允许课程样例进入演示环境。")
            authors = {}
            for a in r.get("authors") or []:
                sid = a.get("scholar_id")
                if not sid:
                    continue
                authors[sid] = a["name"]
                person = self.people.setdefault(
                    sid,
                    dict(
                        scholar_id=sid,
                        name=a["name"],
                        aliases=[],
                        institution_ids=[],
                        field_ids=[],
                        version=1,
                    ),
                )
                for org in a.get("institutions", []):
                    oid = org["institution_id"]
                    self.names[oid] = org["name"]
                    if oid not in person["institution_ids"]:
                        person["institution_ids"].append(oid)
            src = dict(
                source_id=r["source_id"],
                source_url=r["source_url"],
                observed_at=self.time,
                simulation=True,
            )
            self.by_id[r["work_id"]] = dict(
                work_id=r["work_id"],
                type=r["type"],
                title=r["title"],
                year=r.get("year"),
                doi=r.get("doi"),
                scholar_ids=list(authors),
                institution_ids=r.get("organization_ids", []),
                field_ids=r.get("field_ids", []),
                sources=[src],
                simulation=True,
                version=r.get("source_version") or 1,
                updated_at=self.time,
            )
        self.works = list(self.by_id.values())

    def meta(self, kind, q):
        ctx = digest(
            [
                self.version,
                kind,
                {k: v for k, v in q.items() if k not in ("page", "query_context")},
            ]
        )
        require(q.get("query_context", ctx) == ctx, 409, "数据版本已变更，请重新搜索。")
        return dict(data_version=self.version, query_context=ctx, updated_at=self.time)

    def search(self, kind, q):
        meta = self.meta(kind, q)
        term = q.get("name" if kind == "scholars" else "q", "")
        require(max(len(term), len(norm(term))) <= 200)
        if kind == "works":
            args = {
                k: v
                for k, v in q.items()
                if k in ("q", "sort", "type", "year_from", "year_to")
            }
            for k in ("year_from", "year_to"):
                if k in args:
                    require(1000 <= int(args[k]) <= 9999)
            data = upstream("works", dict(args, page_size=100))
            require(
                data["total"] == len(data["items"])
                and all(w["work_id"] in self.by_id for w in data["items"]),
                409,
            )
            rows = [self.by_id[w["work_id"]] for w in data["items"]]
        else:
            rows = [p for p in self.people.values() if norm(term) in norm(p["name"])]
        for dim in ("institution_ids", "field_ids"):
            if q.get(dim):
                rows = [r for r in rows if q[dim] in r[dim]]
        return {**meta, **page(rows, q)}

    def distribution(self, q):
        d = q["dimension"]
        require(d in ("type", "institution", "field"))
        stats = upstream("statistics", {})
        expected = Counter(w["type"] for w in self.works)
        require(
            stats["total"] == len(self.works) and expected == Counter(stats["by_type"]),
            409,
        )
        if d == "type":
            groups = sorted(stats["by_type"].items(), key=lambda pair: -pair[1])
            unknown = 0
        else:
            groups = stats["organizations" if d == "institution" else "fields"]
            unknown = sum(not r[d + "_ids"] for r in self.works)
        total = len(self.works)
        return dict(
            **self.meta(d, q),
            counting_rule="按公开成果编号去重，多机构分别计数",
            dimension=d,
            denominator=total,
            unknown_count=unknown,
            groups=[
                dict(id=k, count=v, rank=i, share=v / total if total else None)
                for i, (k, v) in enumerate(groups, 1)
            ]
        )

    def cooperations(self, q):
        edges = {}
        for w in self.works:
            for pair in itertools.combinations(sorted(set(w["scholar_ids"])), 2):
                edges.setdefault(pair, []).append(w["work_id"])
        start, limit = int(q.get("cursor", 0)), int(q.get("edge_limit", 200))
        require(start >= 0 and 1 <= limit <= 200)
        more = start + limit < len(edges)
        return dict(
            **self.meta("pairs", q),
            counting_rule="不同公开成果数",
            nodes=[dict(scholar_id=k, name=v["name"]) for k, v in self.people.items()],
            edges=[
                dict(
                    source_scholar_id=a,
                    target_scholar_id=b,
                    weight=len(ids),
                    supporting_work_ids=ids,
                )
                for (a, b), ids in list(edges.items())[start : start + limit]
            ],
            truncated=more,
            next_cursor=str(start + limit) if more else None
        )
