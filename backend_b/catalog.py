import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

from psycopg.types.json import Jsonb

from .db import Problem, conflict, fingerprint, identifier, invalid, missing, stamp

TYPES = ("paper", "patent", "project", "award")
FIELDS = {"type": "type", "institution": "institutions", "field": "fields"}


def normalized(value):
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(text.split())


def query_text(value, field):
    if len(value) > 200 or len(unicodedata.normalize("NFKC", value).casefold()) > 200:
        raise invalid(field, "Use at most 200 characters.")
    return normalized(value)


def references(values):
    return list({value["id"]: value for value in values if value["id"]}.values())


def public_work(item, updated):
    return {
        "work_id": item["id"], "type": item["type"], "title": item["title"], "year": item.get("year"),
        "doi": item.get("doi"), "scholar_ids": [a["id"] for a in item["authors"]],
        "institution_ids": [i["id"] for i in item["institutions"]], "field_ids": [f["id"] for f in item["fields"]],
        "sources": item["sources"], "simulation": item["simulated"], "version": item["version"], "updated_at": updated,
    }


def public_scholar(item):
    return {"scholar_id": item["id"], "name": item["name"], "aliases": [],
            "institution_ids": [i["id"] for i in item["institutions"]],
            "field_ids": [f["id"] for f in item["fields"]], "version": 1}


def upstream_db(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    return db


def upstream_release(db):
    releases = db.execute("SELECT * FROM data_version WHERE status='active'").fetchall()
    if len(releases) != 1:
        return None, None
    release = releases[0]
    changes = db.execute("SELECT work_id,active,simulated,public_fields FROM work ORDER BY work_id")
    observations = db.execute("SELECT source,source_record_id,task_id,withdrawn,disposition FROM observation "
                              "WHERE work_id IS NOT NULL ORDER BY source,source_record_id")
    return release, fingerprint([list(release), [list(row) for row in changes], [list(row) for row in observations]])


def check_source(path, token):
    if not path:
        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The release source is not configured.")
    try:
        with closing(upstream_db(path)) as upstream:
            upstream.execute("BEGIN")
            _, current = upstream_release(upstream)
    except sqlite3.Error as exc:
        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The release source is unavailable.") from exc
    if current != token.removeprefix("real:"):
        raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Waiting for the current source version to be published.")


def build_release(items, scholar_names=None):
    scholars = {}
    for work in items:
        for author in work["authors"]:
            sid = author["id"]
            ss = scholars.setdefault(sid, {"id": sid, "name": author["name"], "institutions": [], "fields": [],
                                           "representative_work": {"id": work["id"], "title": work["title"]},
                                           "work_count": 0})
            ss["institutions"] = references(ss["institutions"] + author.get("institutions", work["institutions"]))
            ss["fields"] = references(ss["fields"] + work["fields"])
            ss["work_count"] += 1
    for sid, name in (scholar_names or {}).items():
        if sid in scholars:
            scholars[sid]["name"] = name
    return scholars


def publish(db, items, updated, token=None, scholar_names=None):
    if any(w["type"] not in TYPES or not w["title"] for w in items):
        raise ValueError("The release has incomplete public works.")
    if len({w["id"] for w in items}) != len(items):
        raise ValueError("Duplicate work IDs in the release.")
    scholars = build_release(items, scholar_names)
    real = sum(not item["simulated"] for item in items)
    db.execute("SELECT pg_advisory_xact_lock(8202)")
    previous = db.execute("SELECT id,upstream_token FROM release WHERE active").fetchone()
    if token and previous and token == previous["upstream_token"]:
        return previous["id"], real, len(items) - real
    prior_items = {}
    if previous:
        prior_items = {r["id"]: r["payload"] for r in db.execute(
            "SELECT id,payload FROM work WHERE release_id=%s", (previous["id"],))}
    snapshot = []
    for item in items:
        payload = {**item, "author_ids": [a["id"] for a in item["authors"]]}
        old = prior_items.get(item["id"], {})
        version_number = old.get("version", 0)
        payload["version"] = version_number + (payload != {k: v for k, v in old.items() if k != "version"})
        snapshot.append(payload)
    rid = identifier("dv_")
    db.execute("INSERT INTO release(id,upstream_token,published_at,real_count,simulated_count,active) "
               "VALUES (%s,%s,%s,%s,%s,false)", (rid, token, updated, real, len(items) - real))
    with db.cursor() as cur:
        cur.executemany("INSERT INTO work VALUES (%s,%s,%s)",
                        [(rid, work["id"], Jsonb(work)) for work in snapshot])
        cur.executemany("INSERT INTO scholar VALUES (%s,%s,%s)",
                        [(rid, sid, Jsonb(scholar)) for sid, scholar in scholars.items()])
    check = db.execute("SELECT count(*) n FROM work WHERE release_id=%s", (rid,)).fetchone()
    if check["n"] != len(items):
        raise ValueError("Release reconciliation failed.")
    db.execute("UPDATE release SET active=false WHERE active")
    db.execute("UPDATE release SET active=true WHERE id=%s", (rid,))
    return rid, real, len(items) - real


def fixture_items(fixture):
    names = {s["id"]: s["name"] for s in fixture["scholars"]}
    items = []
    for work in fixture["works"]:
        if work.get("public", True):
            items.append({**work, "authors": references([{"id": s, "name": names[s]} for s in work["scholar_ids"]]),
                          "institutions": references([{"id": i, "name": i} for i in work["institution_ids"]]),
                          "fields": references([{"id": f, "name": f} for f in work["field_ids"]]),
                          "simulated": True, "sources": [], "source": {"name": "答辩模拟数据", "url": None, "link_status": "unknown"}, "venue": None, "abstract": work.get("abstract")})
    return items, names


def available_version(db):
    version = db.execute("SELECT * FROM release WHERE active FOR SHARE").fetchone()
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


def filtered_works(db, release_id, criteria):
    sql = "SELECT payload FROM work WHERE release_id=%s"
    values = [release_id]
    if criteria["type"]:
        sql += " AND payload->>'type' = ANY(%s)"
        values.append(criteria["type"])
    for name, operator in (("year_from", ">="), ("year_to", "<=")):
        if criteria[name] is not None:
            sql += f" AND (payload->>'year')::int {operator} %s"
            values.append(criteria[name])
    items = [row["payload"] for row in db.execute(sql, values)]
    return [w for w in items if related(w, criteria)]


def related(item, criteria):
    return all(not criteria[k] or any(ref["id"] in criteria[k] for ref in item[field])
               for k, field in (("institution_ids", "institutions"), ("field_ids", "fields")))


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


def search(db, version, args, scholars=False):
    criteria = filters(args)
    q_name = "name" if scholars else "q"
    query = query_text(args.get(q_name, ""), q_name)
    order = args.get("sort", "relevance")
    if order not in ("relevance", "year_desc", "year_asc"):
        raise invalid("sort")
    metadata = meta(version, args, q_name, criteria, query, order)
    if scholars and order != "relevance":
        raise invalid("sort")
    tokens = set(query.split())
    if scholars:
        rows = db.execute("SELECT payload FROM scholar WHERE release_id=%s", (version["id"],))
        items = [r["payload"] for r in rows if related(r["payload"], criteria)]
        names = [(normalized(s["name"]), s) for s in items]
        names = [(name, s) for name, s in names if all(t in name for t in tokens)]
        names.sort(key=lambda entry: (entry[0] != query, entry[1]["id"]))
        items = [s for _, s in names]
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
    items = filtered_works(db, version["id"], criteria)
    if operation == "cooperations":
        return cooperations(items, args, metadata, browser)
    if operation == "hotspots":
        return hotspots(items, metadata, browser)
    return distribution(items, dimension, metadata, browser)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def distribution(items, dimension, metadata, browser):
    counts, names, unknown = Counter(), {}, 0
    if dimension == "type":
        counts.update(dict.fromkeys(TYPES, 0))
    for work in items:
        refs = ([{"id": work["type"], "name": work["type"]}] if dimension == "type" else work[FIELDS[dimension]])
        unique = {r["id"]: r["name"] for r in refs}
        unknown += not unique
        counts.update(unique.keys())
        names.update(unique)
    denominator = len(items)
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


def hotspots(items, metadata, browser):
    counts, names, totals = defaultdict(Counter), {}, Counter()
    for work in items:
        year = work.get("year")
        totals[year] += 1
        if year is not None:
            counts[year].update({f["id"] for f in work["fields"]})
            names.update({f["id"]: f["name"] for f in work["fields"]})
    public, browser_years = [], []
    for year in sorted(y for y in totals if y is not None):
        rows = []
        for fid, count in sorted(counts[year].items(), key=lambda row: (-row[1], row[0])):
            share = ratio(count, totals[year])
            previous = ratio(counts[year - 1][fid], totals[year - 1])
            delta = None if previous is None else share - previous
            public.append({"year": year, "field_id": fid, "count": count, "denominator": totals[year],
                           "share": share, "delta_previous_year": delta})
            rows.append({"field": {"id": fid, "name": names[fid]}, "count": count, "share": share, "delta": delta})
        browser_years.append({"year": year, "denominator": totals[year], "rows": rows})
    common = {**metadata, "counting_rule": "Distinct dated works by field and year; undated works excluded."}
    if browser:
        return {**common, "years": browser_years, "unknown_count": totals[None],
                "denominator": len(items) - totals[None]}
    return {**common, "items": public, "unknown_year_count": totals[None]}


def cooperations(items, args, metadata, browser):
    edges, names, unknown = defaultdict(list), {}, 0
    for work in items:
        ids = {a["id"]: a["name"] for a in work["authors"]}
        unknown += not ids
        names.update(ids)
        for edge in combinations(sorted(ids), 2):
            edges[edge].append(work["id"])
    ordered = sorted(edges, key=lambda key: (-len(edges[key]), key))
    limit = integer(args, "edge_limit", 100, 1, 200)
    offset = 0
    if "cursor" in args:
        cursor = args["cursor"]
        match = re.fullmatch(r"(\d{1,12})\.([0-9a-f]{64})", cursor)
        if not match or match[2] != fingerprint([metadata["query_context"], match[1]]):
            raise conflict("The cooperation cursor is no longer valid.", "QUERY_CONTEXT_EXPIRED")
        offset = int(match[1])
    selected = ordered[offset:offset + limit]
    more = offset + limit < len(ordered)
    next_offset = str(offset + limit)
    cursor = next_offset + "." + fingerprint([metadata["query_context"], next_offset]) if more else None
    ids = sorted({sid for pair in selected for sid in pair})
    base = {**metadata, "counting_rule": "An undirected pair counts once per distinct work.",
            "truncated": more, "next_cursor": cursor}
    if browser:
        return {**base, "denominator": len(items), "unknown_count": unknown,
                "nodes": [{"id": sid, "name": names[sid]} for sid in ids],
                "edges": [{"a": a, "b": b, "weight": len(edges[a, b]), "work_ids": sorted(edges[a, b])[:50]}
                          for a, b in selected]}
    return {**base, "nodes": [{"scholar_id": sid, "name": names[sid]} for sid in ids],
            "edges": [{"source_scholar_id": a, "target_scholar_id": b, "weight": len(edges[a, b]),
                       "supporting_work_ids": sorted(edges[a, b])[:50]} for a, b in selected]}


def to_stamp(seconds):
    return stamp(datetime.fromtimestamp(seconds, UTC))
