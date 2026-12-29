import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from datetime import timezone, datetime
from itertools import groupby, islice
from pathlib import Path
from threading import Lock

from psycopg.types.json import Jsonb

from .db import Problem, conflict, fingerprint, identifier, invalid, missing, stamp

TYPES = ("paper", "patent", "project", "award")
FIELDS = {"type": "type", "institution": "institutions", "field": "fields"}


def normalized(value):
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(text.split())


def query_text(value, field):
    if len(value) > 200:
        raise invalid(field, "Use at most 200 characters.")
    value = normalized(value)
    if "\x00" in value or len(value) > 200:
        raise invalid(field, "Use at most 200 characters.")
    return value


def references(values):
    return list({value["id"]: value for value in values if value["id"]}.values())


def public_work(item, updated):
    sources = item["sources"]
    if not sources and item["simulated"]:
        sources = [{"source_id": "member08-fixture", "source_url": None,
                    "observed_at": updated, "simulation": True}]
    return {
        "work_id": item["id"], "type": item["type"], "title": item["title"], "year": item.get("year"),
        "doi": item.get("doi"), "scholar_ids": [a["id"] for a in item["authors"]],
        "institution_ids": [i["id"] for i in item["institutions"]], "field_ids": [f["id"] for f in item["fields"]],
        "sources": sources, "simulation": item["simulated"], "version": item["version"], "updated_at": updated,
    }


def public_scholar(item):
    return {"scholar_id": item["id"], "name": item["name"], "aliases": [],
            "institution_ids": [i["id"] for i in item["institutions"]],
            "field_ids": [f["id"] for f in item["fields"]], "version": 1}


def upstream_db(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True, timeout=3, check_same_thread=False)
    db.row_factory = sqlite3.Row
    return db


def upstream_release(db):
    releases = db.execute("SELECT * FROM data_version WHERE status='active'").fetchmany(2)
    if len(releases) != 1:
        return None, None
    release = releases[0]
    # A streaming encoding avoids building two million Python rows for every fingerprint.
    digest = hashlib.sha256()
    digest.update(json.dumps(list(release), separators=(",", ":")).encode())
    for query in (
        "SELECT work_id,active,simulated,public_fields,fields,work_type FROM work ORDER BY work_id",
        "SELECT source,source_record_id,task_id,withdrawn,disposition,work_id FROM observation "
        "WHERE work_id IS NOT NULL ORDER BY source,source_record_id",
    ):
        digest.update(b"[")
        for row in db.execute(query):
            digest.update(json.dumps(list(row), ensure_ascii=False, separators=(",", ":")).encode())
        digest.update(b"]")
    return release, "v2:" + digest.hexdigest()


class SourceGuard:
    """PRAGMA data_version is comparable only on the same connection, across transactions."""
    def __init__(self, path):
        self.path = Path(path) if path else None
        self.lock = Lock()
        self.db = self.identity = self.revision = self.token = None

    def close(self):
        if self.db:
            self.db.close()
        self.db = self.identity = self.revision = self.token = None

    def check(self, token, *, serving=False):
        if not self.path:
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The release source is not configured.")
        with self.lock:
            try:
                st = self.path.stat()
                identity = (st.st_dev, st.st_ino)
                if self.identity != identity:
                    self.close()
                    self.db = upstream_db(self.path)
                    self.identity = identity
                expected = token.removeprefix("real:")
                if expected.startswith("v3:"):
                    from .joint import gate_token
                    prefix = gate_token(self.db)
                    if not expected.startswith(prefix):
                        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Public access has changed.")
                    if serving:
                        return
                    expected = expected[len(prefix):]
                revision = self.db.execute("PRAGMA data_version").fetchone()[0]
                if self.revision != revision:
                    with self.db:
                        self.db.execute("BEGIN")
                        _, value = upstream_release(self.db)
                    if self.db.execute("PRAGMA data_version").fetchone()[0] != revision:
                        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The source is changing.")
                    self.token, self.revision = value, revision
            except (OSError, sqlite3.Error, ValueError) as exc:
                self.close()
                raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The release source is unavailable.") from exc
            if self.token != expected:
                raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Waiting for the current source to be published.")


def batches(rows, size=1000):
    it = iter(rows)
    while batch := list(islice(it, size)):
        yield batch


def release_scholars(db, rid, names):
    # External sort in PostgreSQL; keep only one scholar's references in the application.
    with db.cursor(name="b_authors") as cursor:
        cursor.itersize = 2000
        cursor.execute("""
            SELECT a->>'id' AS sid, a->>'name' AS name,
                   coalesce(a->'institutions', w.payload->'institutions') AS institutions,
                   w.payload->'fields' AS fields, w.id, w.payload->>'title' AS title
            FROM work w CROSS JOIN LATERAL jsonb_array_elements(w.payload->'authors') a
            WHERE w.release_id=%s ORDER BY (a->>'id') COLLATE "C", w.id COLLATE "C"
        """, (rid,))
        for sid, group in groupby(cursor, key=lambda r: r["sid"]):
            institutions, fields = {}, {}
            count = 0
            for row in group:
                if not count:
                    name = names.get(sid, row["name"])
                    representative = {"id": row["id"], "title": row["title"]}
                count += 1
                institutions.update((r["id"], r) for r in row["institutions"])
                fields.update((r["id"], r) for r in row["fields"])
            yield {"id": sid, "name": name, "institutions": list(institutions.values()),
                   "fields": list(fields.values()), "representative_work": representative, "work_count": count}


def publish(db, items, updated, token=None, scholar_names=None, *, batch_size=1000, min_real=0,
            checkpoint=None):
    if not 1 <= batch_size <= 5000:
        raise ValueError("Batch size must be 1 to 5000.")
    db.execute("SELECT pg_advisory_xact_lock(8202)")
    old = db.execute("SELECT * FROM release WHERE active").fetchone()
    if checkpoint:
        pending = db.execute("SELECT r.* FROM release r JOIN b_search_job j ON j.release_id=r.id "
                             "WHERE j.pending").fetchone()
        if pending and pending["upstream_token"] == token:
            old = pending
        elif pending:
            db.execute("UPDATE b_search_job SET pending=false WHERE pending")
    if token and old and token == old["upstream_token"]:
        if old["real_count"] < min_real or (min_real and old["simulated_count"]):
            raise ValueError("Existing release does not satisfy real-only publication.")
        return old["id"], old["real_count"], old["simulated_count"]
    rid = identifier("dv_")
    db.execute("INSERT INTO release(id,upstream_token,published_at,real_count,simulated_count) "
               "VALUES (%s,%s,%s,0,0)", (rid, token, updated))
    real = simulated = 0
    type_counts = Counter()
    for batch in batches(items, batch_size):
        previous = {}
        if old:
            previous = {row["id"]: row["payload"] for row in db.execute(
                "SELECT id,payload FROM work WHERE release_id=%s AND id=ANY(%s)",
                (old["id"], [w["id"] for w in batch]))}
        with db.cursor().copy("COPY work(release_id,id,payload) FROM STDIN") as copy:
            for item in batch:
                if item["type"] not in TYPES or not item["title"]:
                    raise ValueError("The release has incomplete public works.")
                if not item["simulated"] and not item["sources"]:
                    raise ValueError("Real works require source attribution.")
                payload = {**item, "author_ids": list(dict.fromkeys(a["id"] for a in item["authors"]))}
                prior = previous.get(item["id"], {})
                version = prior.pop("version", 0)
                payload["version"] = version + (payload != prior)
                copy.write_row((rid, item["id"], Jsonb(payload)))
                type_counts[item["type"]] += 1
                if item["simulated"]:
                    simulated += 1
                else:
                    real += 1
    if real < min_real or (min_real and simulated):
        raise ValueError("Insufficient real works or simulated records present.")
    for batch in batches(release_scholars(db, rid, scholar_names or {}), batch_size):
        with db.cursor().copy("COPY scholar(release_id,id,payload,name_norm) FROM STDIN") as copy:
            for scholar in batch:
                copy.write_row((rid, scholar["id"], Jsonb(scholar), normalized(scholar["name"])))
    check = db.execute("SELECT count(*) n FROM work WHERE release_id=%s", (rid,)).fetchone()
    if check["n"] != real + simulated:
        raise ValueError("Release reconciliation failed.")
    if checkpoint:
        db.execute("INSERT INTO b_search_job (release_id,pending,input_hash,source_version,event_count,last_event,"
                   "type_counts) VALUES (%s,true,%s,%s,%s,%s,%s)", (rid, *checkpoint, Jsonb(type_counts)))
        db.execute("UPDATE release SET real_count=%s,simulated_count=%s WHERE id=%s", (real, simulated, rid))
    else:
        db.execute("INSERT INTO b_search_job (release_id,type_counts) VALUES (%s,%s)", (rid, Jsonb(type_counts)))
        db.execute("UPDATE release SET active=false WHERE active")
        db.execute("UPDATE release SET active=true,real_count=%s,simulated_count=%s WHERE id=%s", (real, simulated, rid))
    return rid, real, simulated


def fixture_items(fixture):
    names = {s["id"]: s["name"] for s in fixture["scholars"]}
    items = []
    for work in fixture["works"]:
        if work.get("public", True):
            items.append({**work, "authors": references([{"id": s, "name": names[s]} for s in work["scholar_ids"]]),
                          "institutions": references([{"id": i, "name": i} for i in work["institution_ids"]]),
                          "fields": references([{"id": f, "name": f} for f in work["field_ids"]]),
                          "simulated": True,
                          "sources": [], "source": {"name": "答辩模拟数据", "url": None, "link_status": "unknown"}, "venue": None, "abstract": work.get("abstract")})
    return items, names


def available_version(db):
    # All readers pin an immutable release by ID. No UPDATE privilege on release is required.
    version = db.execute("SELECT r.*,j.type_counts FROM release r LEFT JOIN b_search_job j ON j.release_id=r.id "
                         "WHERE r.active").fetchone()
    if not version:
        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "No public data version is available.")
    return version


def integer(args, name, default, low, high):
    try:
        val = int(args.get(name, default))
    except (ValueError, TypeError):
        raise invalid(name) from None
    if not low <= val <= high:
        raise invalid(name)
    return val


def filters(args):
    result = {k: sorted(set(args.getlist(k))) for k in ("type", "institution_ids", "field_ids")}
    for key in ("institution_ids", "field_ids"):
        if len(result[key]) > 100 or any(not v or len(v) > 128 for v in result[key]):
            raise invalid(key)
    if set(result["type"]) - set(TYPES):
        raise invalid("type")
    for key in ("year_from", "year_to"):
        result[key] = integer(args, key, None, 1000, 9999) if key in args else None
    if result["year_from"] and result["year_to"] and result["year_from"] > result["year_to"]:
        raise invalid("year_to")
    return result


def filter_sql(release_id, criteria, *, scholars=False):
    sql = "release_id=%s"
    values = [release_id]
    if not scholars:
        if criteria["type"]:
            sql += " AND payload->>'type' = ANY(%s)"
            values.append(criteria["type"])
        for name, operator in (("year_from", ">="), ("year_to", "<=")):
            if criteria[name] is not None:
                sql += f" AND (payload->>'year')::int {operator} %s"
                values.append(criteria[name])
    for key, field in (("institution_ids", "institutions"), ("field_ids", "fields")):
        if criteria[key]:
            sql += f" AND EXISTS (SELECT FROM jsonb_array_elements(payload->'{field}') r WHERE r->>'id'=ANY(%s))"
            values.append(criteria[key])
    return sql, values


def filtered_works(db, release_id, criteria):
    condition, values = filter_sql(release_id, criteria)
    with db.cursor(name="b_filtered") as rows:
        rows.execute("SELECT payload FROM work WHERE " + condition, values)
        for row in rows:
            yield row["payload"]


def one(db, table, version, identifier_value):
    queries = {
        "work": "SELECT payload FROM work WHERE release_id=%s AND id=%s",
        "scholar": "SELECT payload FROM scholar WHERE release_id=%s AND id=%s",
    }
    row = db.execute(queries[table], (version["id"], identifier_value)).fetchone()
    if not row:
        raise missing()
    return row["payload"]


def meta(version, args, scope, *params, check=True):
    result = {"data_version": version["id"], "updated_at": stamp(version["published_at"]),
              "query_context": fingerprint([version["id"], scope, params])}
    if check and "query_context" in args and args["query_context"] != result["query_context"]:
        raise conflict("Refresh results from the first page.", "QUERY_CONTEXT_EXPIRED")
    return result


def page_args(args):
    return integer(args, "page", 1, 1, 1000000), integer(args, "page_size", 20, 1, 100)


def paged(items, args, metadata=None, forced_page=None):
    page, size = forced_page or page_args(args)
    start = (page - 1) * size
    return {**(metadata or {}), "items": items[start:start + size], "page": page,
            "page_size": size, "total": len(items)}


def search(db, version, args, scholars=False, css=None):
    criteria = filters(args)
    q_name = "name" if scholars else "q"
    query = query_text(args.get(q_name, ""), q_name)
    order = args.get("sort", "relevance")
    if order not in ("relevance", "year_desc", "year_asc"):
        raise invalid("sort")
    metadata = meta(version, args, q_name, criteria, query, order)
    if scholars and order != "relevance":
        raise invalid("sort")
    page, size = page_args(args)
    if page > 1 and not args.get("query_context"):
        raise invalid("query_context")
    if css and not scholars:
        ids, total = css.search(version, criteria, query, order, page, size)
        rows = {r["id"]: r["payload"] for r in db.execute(
            "SELECT id,payload FROM work WHERE release_id=%s AND id=ANY(%s)", (version["id"], ids))}
        if len(rows) != len(ids):
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Search results are out of sync.")
        return {**metadata, "items": [rows[i] for i in ids], "page": page, "page_size": size, "total": total}
    tokens = set(query.split())
    if scholars:
        condition, params = filter_sql(version["id"], criteria, scholars=True)
        for token in sorted(tokens):
            condition += " AND strpos(name_norm,%s)>0"
            params.append(token)
        total = db.execute("SELECT count(*) n FROM scholar WHERE " + condition, params).fetchone()["n"]
        rows = db.execute("SELECT payload FROM scholar WHERE " + condition +
                          ' ORDER BY (name_norm=%s) DESC, id COLLATE "C" LIMIT %s OFFSET %s',
                          [*params, query, size, (page - 1) * size])
        return {**metadata, "items": [r["payload"] for r in rows], "page": page, "page_size": size, "total": total}
    else:
        ranked = []
        for item in filtered_works(db, version["id"], criteria):
            title = normalized(item["title"])
            keywords = normalized(" ".join(item.get("keywords") or []))
            abstract = normalized(item.get("abstract") or "")
            if not all(t in title or t in keywords or t in abstract for t in tokens):
                continue
            score = sum(5 * (t in title) + 3 * (t in keywords) + (t in abstract) for t in tokens)
            year = item.get("year")
            year_key = (year is None, (year or 0) * (1 if order == "year_asc" else -1))
            rank_key = (title != query, -score) if order == "relevance" and query else ()
            ranked.append(((*rank_key, *year_key, item["id"]), item))
        items = [item for _, item in sorted(ranked, key=lambda entry: entry[0])]
    return paged(items, args, metadata)


def stats(db, version, args, operation, browser=False):
    criteria = filters(args)
    dimension = args.get("dimension")
    if operation == "distributions" and dimension not in FIELDS:
        raise invalid("dimension")
    metadata = meta(version, args, operation, criteria, dimension)
    condition, params = filter_sql(version["id"], criteria)
    if operation == "cooperations":
        return cooperations(db, condition, params, args, metadata, browser)
    if operation == "hotspots":
        return hotspots(db, condition, params, metadata, browser)
    return distribution(db, condition, params, dimension, metadata, browser, version.get("type_counts"))


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def distribution(db, condition, params, dimension, metadata, browser, type_counts=None):
    counts, names, unknown = Counter(), {}, 0
    if dimension == "type":
        counts.update(dict.fromkeys(TYPES, 0))
        if condition == "release_id=%s" and type_counts is not None:
            counts.update(type_counts)
        else:
            rows = db.execute("SELECT payload->>'type' AS key,count(*) AS n FROM work WHERE " +
                              condition + " GROUP BY 1", params)
            counts.update({r["key"]: r["n"] for r in rows})
        denominator = sum(counts.values())
    else:
        field = FIELDS[dimension]
        denominator = db.execute("SELECT count(*) n FROM work WHERE " + condition, params).fetchone()["n"]
        rows = db.execute(f"""
            SELECT r->>'id' AS key, min(r->>'name') AS name, count(DISTINCT w.id) AS n
            FROM work w LEFT JOIN LATERAL jsonb_array_elements(w.payload->'{field}') r ON true
            WHERE {condition} GROUP BY 1
        """, params)
        for row in rows:
            if row["key"] is None:
                unknown = row["n"]
            else:
                counts[row["key"]] = row["n"]
                names[row["key"]] = row["name"]
    groups, previous_count, rank = [], None, 0
    for index, (key, count) in enumerate(sorted(counts.items(), key=lambda entry: (-entry[1], entry[0])), 1):
        if count != previous_count:
            rank, previous_count = index, count
        groups.append({"id": key, "count": count, "rank": rank, "share": ratio(count, denominator)})
    meta_values = {**metadata, "counting_rule": "Distinct works; one count per category per work.",
                   "denominator": denominator, "unknown_count": unknown}
    if not browser:
        return {**meta_values, "dimension": dimension, "groups": groups}
    if dimension == "type":
        return {**meta_values, "groups": [{"type": r["id"], "count": r["count"], "share": r["share"]} for r in groups]}
    return {**meta_values, "rows": [{dimension: {"id": r["id"], "name": names[r["id"]]},
                                     "count": r["count"], "rank": r["rank"], "share": r["share"]} for r in groups]}


def hotspots(db, condition, params, metadata, browser):
    counts, names, totals = defaultdict(Counter), {}, Counter()
    rows = db.execute(f"""
        SELECT (payload->>'year')::int AS year, r->>'id' AS fid, min(r->>'name') AS name,
               grouping(r->>'id') AS is_total, count(DISTINCT w.id) AS n
        FROM work w LEFT JOIN LATERAL jsonb_array_elements(w.payload->'fields') r ON true
        WHERE {condition}
        GROUP BY (payload->>'year')::int, GROUPING SETS ((r->>'id'), ())
    """, params)
    for row in rows:
        if row["is_total"]:
            totals[row["year"]] = row["n"]
        elif row["fid"] is not None:
            counts[row["year"]][row["fid"]] = row["n"]
            names[row["fid"]] = row["name"]
    public, browser_years = [], []
    for year in sorted(y for y in totals if y is not None):
        rows = []
        for fid, count in sorted(counts[year].items(), key=lambda row: (-row[1], row[0])):
            share = ratio(count, totals[year])
            delta = count - counts[year - 1][fid] if totals[year - 1] else None
            public.append({"year": year, "field_id": fid, "count": count, "denominator": totals[year],
                           "share": share, "delta_previous_year": delta})
            rows.append({"field": {"id": fid, "name": names[fid]}, "count": count, "share": share, "delta": delta})
        browser_years.append({"year": year, "denominator": totals[year], "rows": rows})
    common = {**metadata, "counting_rule": "Distinct dated works by field and year; undated works excluded."}
    if browser:
        return {**common, "years": browser_years, "unknown_count": totals[None],
                "denominator": sum(totals.values()) - totals[None]}
    return {**common, "items": public, "unknown_year_count": totals[None]}


def cooperations(db, condition, params, args, metadata, browser):
    limit = integer(args, "edge_limit", 100, 1, 200)
    offset = 0
    if "cursor" in args:
        cursor = args["cursor"]
        match = re.fullmatch(r"(\d{1,12})\.([0-9a-f]{64})", cursor)
        if not match or match[2] != fingerprint([metadata["query_context"], match[1]]):
            raise conflict("The cooperation cursor is no longer valid.", "QUERY_CONTEXT_EXPIRED")
        offset = int(match[1])
    rows = db.execute(f"""
        SELECT a.sid AS a, b.sid AS b, count(*) AS weight,
               (array_agg(w.id ORDER BY w.id COLLATE "C"))[1:50] AS support
        FROM work w
        CROSS JOIN LATERAL jsonb_array_elements_text(w.payload->'author_ids') a(sid)
        CROSS JOIN LATERAL jsonb_array_elements_text(w.payload->'author_ids') b(sid)
        WHERE {condition} AND a.sid COLLATE "C" < b.sid COLLATE "C"
        GROUP BY a.sid,b.sid
        ORDER BY weight DESC, a.sid COLLATE "C", b.sid COLLATE "C" LIMIT %s OFFSET %s
    """, [*params, limit + 1, offset]).fetchall()
    more = len(rows) > limit
    selected = [(r["a"], r["b"]) for r in rows[:limit]]
    edges = {(r["a"], r["b"]): r for r in rows[:limit]}
    next_offset = str(offset + limit)
    cursor = next_offset + "." + fingerprint([metadata["query_context"], next_offset]) if more else None
    ids = sorted({sid for pair in selected for sid in pair})
    names = {r["id"]: r["name"] for r in db.execute(
        "SELECT id,payload->>'name' AS name FROM scholar WHERE release_id=%s AND id=ANY(%s)",
        (metadata["data_version"], ids))}
    base = {**metadata, "counting_rule": "An undirected pair counts once per distinct work.",
            "truncated": more, "next_cursor": cursor}
    if browser:
        totals = db.execute("SELECT count(*) n, count(*) FILTER (WHERE jsonb_array_length(payload->'author_ids')=0) u "
                            "FROM work WHERE " + condition, params).fetchone()
        return {**base, "denominator": totals["n"], "unknown_count": totals["u"],
                "nodes": [{"id": sid, "name": names[sid]} for sid in ids],
                "edges": [{"a": a, "b": b, "weight": edges[a, b]["weight"], "work_ids": edges[a, b]["support"]}
                          for a, b in selected]}
    return {**base, "nodes": [{"scholar_id": sid, "name": names[sid]} for sid in ids],
            "edges": [{"source_scholar_id": a, "target_scholar_id": b, "weight": edges[a, b]["weight"],
                       "supporting_work_ids": edges[a, b]["support"]} for a, b in selected]}


def to_stamp(seconds):
    return stamp(datetime.fromtimestamp(seconds, timezone.utc))
