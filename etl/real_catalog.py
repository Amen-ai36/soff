"""Indexed queries for the standalone immutable DBLP catalog."""
import json
from math import ceil

from .real import LICENSE, SCOPE


def available(db, scope, simulated):
    return scope == SCOPE and not simulated and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='real_release'").fetchone() is not None


def project(row):
    authors = [dict(name=name, orcid=oid, scholar_id=identity, position=i, institutions=[])
               for i, (name, oid, identity) in enumerate(json.loads(row["authors"]), 1)]
    return dict(work_id=row["work_id"], type="paper", source_id="dblp", external_id=row["external_id"],
                title=row["title"], doi=row["doi"], year=row["year"], publication_date=str(row["year"]),
                source_url="https://dblp.org/rec/" + row["external_id"], license_ref=LICENSE,
                is_simulated=False, authors=authors, organization_ids=[])


def detail(db, key):
    row = db.execute("SELECT * FROM paper WHERE work_id=?", (key,)).fetchone()
    return project(row) if row else None


def total(db):
    return json.loads(db.execute("SELECT report FROM real_release").fetchone()[0])["real"]


def search(db, query, kind, start_year, end_year, page, size, sort):
    clauses, params = [], []
    if kind and kind != "paper":
        clauses.append("0")
    for op, value in ((">=", start_year), ("<=", end_year)):
        if value is not None:
            clauses.append("year" + op + "?")
            params.append(int(value))
    if query.startswith("10.") and "/" in query:
        clauses.append("doi=?")
        params.append(query)
    elif query:
        terms = sorted(set(query.split()))
        long = ['"' + t.replace('"', '""') + '"' for t in terms if len(t) >= 3]
        if long:
            clauses.append("rowid IN (SELECT rowid FROM titles WHERE titles MATCH ?)")
            params.append(" AND ".join(long))
        for term in terms:
            if len(term) < 3:
                clauses.append("instr(folded,?)>0")
                params.append(term)
    sql = " FROM paper" + (" WHERE " + " AND ".join(clauses) if clauses else "")
    count = db.execute("SELECT count(*)" + sql, params).fetchone()[0] if clauses else total(db)
    order = "year ASC,work_id" if sort == "year_asc" else "year DESC,work_id"
    if query and sort == "relevance":
        order = "(folded=?) DESC," + order
        params.append(query)
    offset = (page - 1) * size
    items = []
    if offset < count:
        rows = db.execute("SELECT *" + sql + " ORDER BY " + order + " LIMIT ? OFFSET ?", (*params, size, offset))
        items = [project(row) for row in rows]
    return dict(items=items, total=count, page=page, page_size=size, total_pages=max(1, ceil(count / size)))
