"""SPEC-M3-CLOUD-001. Only the A-group DBLP read model."""
import json
import os
import re
import ssl
from contextlib import contextmanager
from math import ceil

from etl.real_catalog import project
from .domain import norm, search_params, ServiceError, TYPES
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def connect():
    import psycopg

    if os.environ["PGDATABASE"] != "soff_a_m3" or os.environ["PGSSLMODE"] != "verify-full":
        raise RuntimeError("A database with full TLS verification required")
    return psycopg.connect(connect_timeout=3, options="-c statement_timeout=7000 -c lock_timeout=2000")


class Index:
    def __init__(self, version):
        host = os.environ["ELASTICSEARCH_URL"].rstrip("/")
        address = urlsplit(host)
        if (address.scheme != "https" or not address.hostname or address.username or address.password
                or address.path or address.query or address.fragment
                or os.environ["ELASTICSEARCH_INDEX_PREFIX"] != "soff-dev-a"
                or not re.fullmatch("dblp-real-[0-9a-f]{16}", version)):
            raise RuntimeError("invalid CSS configuration")
        self.url = host + "/soff-dev-a-m3-" + version
        self.client = build_opener(ProxyHandler({}), NoRedirect(),
                                   HTTPSHandler(context=ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])))

    def request(self, path, data=None, method=None, timeout=5):
        bulk = isinstance(data, bytes)
        if data is not None and not bulk:
            data = json.dumps(data).encode()
        headers = {"Content-Type": "application/x-ndjson" if bulk else "application/json",
                   "Authorization": os.environ["CSS_AUTHORIZATION"]}
        req = Request(self.url + path, data=data, headers=headers, method=method)
        with self.client.open(req, timeout=timeout) as response:
            result = json.load(response)
        if result.get("timed_out") or result.get("_shards", {}).get("failed"):
            raise RuntimeError("incomplete CSS response")
        return result


def available(ok):
    if not ok:
        raise ServiceError("DEPENDENCY_UNAVAILABLE", "云端发布数据不完整或版本不一致")


@contextmanager
def cloud_reader(directory, requested=None):
    if requested is not None and requested != directory.version:
        raise ServiceError("CONFLICT", "数据版本已变化，请刷新")
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise ServiceError("DEPENDENCY_UNAVAILABLE", "缺少数据库驱动") from exc
    try:
        with connect() as db:
            db.row_factory = dict_row
            db.execute("SET TRANSACTION READ ONLY")
            row = db.execute("""SELECT version, total, report FROM soff_a_read.current_batch
                                JOIN soff_a_read.batch USING(version)
                                WHERE scope='dblp-real' AND verified""").fetchone()
            available(row and row["version"] == directory.version and row["report"] == directory.report
                      and row["total"] == directory.report["real"])
            yield CloudReader(db, Index(row["version"]), row["version"], row["total"])
    except ServiceError:
        raise
    except (psycopg.Error, OSError, KeyError, ValueError, RuntimeError, TypeError) as exc:
        raise ServiceError("DEPENDENCY_UNAVAILABLE", "云端数据服务不可用") from exc


class CloudReader:
    def __init__(self, db, index, version, total):
        self.db, self.index = db, index
        self.version, self.total = version, total

    def ready(self):
        available(self.index.request("/_count")["count"] == self.total)

    def statistics(self, **kwargs):
        # Verified physical count persisted in the same transaction as the public pointer.
        return dict(total=self.total, by_type={k: self.total if k == "paper" else 0 for k in sorted(TYPES)},
                    organizations=[], fields=[], unknown_year_count=0)

    def work_detail(self, work_id, **kwargs):
        if not work_id.strip():
            raise ServiceError("INVALID_INPUT", "成果 ID 不能为空")
        row = self.db.execute("SELECT * FROM soff_a_read.paper WHERE version=%s AND work_id=%s",
                              (self.version, work_id)).fetchone()
        if not row:
            raise ServiceError("NOT_FOUND", "成果不存在")
        return project(row)

    def search(self, query, work_type, year_from, year_to, page, page_size, sort, **kwargs):
        page, size, query, low, high = search_params(query, work_type, year_from, year_to, page, page_size, sort)
        if work_type and work_type != "paper":
            return dict(items=[], total=0, page=page, page_size=size, total_pages=1)
        query = norm(query)
        offset = (page - 1) * size
        window = 10000
        deep = offset + size > window
        filters = [{"range": {"year": {"gte": low, "lte": high}}}]
        clauses = ["version=%s", "year BETWEEN %s AND %s"]
        args = [self.version, low, high]
        if query.startswith("10.") and "/" in query:
            filters.append({"term": {"doi": query}})
            clauses.append("doi=%s")
            args.append(query)
        else:
            for term in sorted(set(query.split())):
                escaped = re.sub(r"([\\*?])", r"\\\1", term)
                filters.append({"wildcard": {"folded": "*" + escaped + "*"}})
                clauses.append("strpos(folded,%s)>0")
                args.append(term)
        boolean = {"filter": filters}
        order = "year ASC, work_id" if sort == "year_asc" else "year DESC, work_id"
        ordering = [{"year": "asc" if sort == "year_asc" else "desc"}, {"work_id": "asc"}]
        if query and sort == "relevance":
            boolean["should"] = [{"term": {"folded": query}}]
            ordering.insert(0, {"_score": "desc"})
            order = "(folded=%s) DESC, " + order
            args.append(query)
        hits = self.index.request("/_search", {
            "track_total_hits": True, "query": {"bool": boolean}, "sort": ordering,
            "from": 0 if deep else offset, "size": 0 if deep else size})["hits"]
        total = hits["total"]["value"]
        available(hits["total"]["relation"] == "eq" and 0 <= total <= self.total)
        if not query and low == 1000 and high == 9999:
            available(total == self.total)
        rows = []
        if offset < total and deep:
            # Avoid increasing the shared cluster's result window. Only constants enter the SQL.
            where = " AND ".join(clauses)
            if query:
                sql = f"SELECT * FROM soff_a_read.paper WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s"
                rows = self.db.execute(sql, (*args, size, offset)).fetchall()
            else:
                # Locate IDs with the year index before fetching titles and author lists.
                # Past the first window, scan from the nearer end of the filtered result.
                count = min(size, total - offset)
                tail = total - offset - count
                scan, skip = order, offset
                if offset > window and tail < offset:
                    scan = "year DESC, work_id DESC" if sort == "year_asc" else "year ASC, work_id DESC"
                    skip = tail
                sql = (f"SELECT p.* FROM (SELECT version, work_id FROM soff_a_read.paper WHERE {where} "
                       f"ORDER BY {scan} LIMIT %s OFFSET %s) AS page "
                       f"JOIN soff_a_read.paper p USING (version, work_id) ORDER BY {order}")
                rows = self.db.execute(sql, (*args, count, skip)).fetchall()
        elif offset < total:
            keys = [h["_id"] for h in hits["hits"]]
            found = self.db.execute("SELECT * FROM soff_a_read.paper WHERE version=%s AND work_id=ANY(%s)",
                                    (self.version, keys)).fetchall()
            by_id = {r["work_id"]: r for r in found}
            available(len(keys) == len(by_id))
            for hit in hits["hits"]:
                row = by_id[hit["_id"]]
                available(hit["_source"] == {k: row[k] for k in ("work_id", "year", "folded", "doi")})
                rows.append(row)
        available(len(rows) == max(0, min(size, total - offset)))
        return dict(items=[project(r) for r in rows], page=page, page_size=size, total=total,
                    total_pages=max(1, ceil(total / size)))
