import json
from contextlib import closing, contextmanager
from itertools import groupby
from datetime import datetime

from etl_b.sources import SourceError, load_manifest

from .catalog import references, to_stamp, upstream_db, upstream_release
from .db import stamp


def load(path):
    """Small-sample compatibility API used by member 7. Large imports use stream()."""
    with stream(path) as (items, updated, token):
        return list(items), updated, token


@contextmanager
def stream(path):
    with closing(upstream_db(path)) as db:
        db.execute("BEGIN")
        release, token = upstream_release(db)
        if not release:
            raise ValueError("No active release in the ETL database.")
        yield iter_works(db, release), to_stamp(release["created_at"]), token


def iter_works(db, release):
    snapshot = db.execute(
        "SELECT s.work_id,s.public,w.work_type,w.active,w.public_fields,w.fields,w.simulated "
        "FROM snapshot s LEFT JOIN work w ON w.work_id=s.work_id "
        "WHERE s.version_id=? ORDER BY s.work_id", (release["id"],)
    )
    refs = source_references(db, release["created_at"])
    current = next(refs, None)
    count = 0
    for row in snapshot:
        count += 1
        if not row["active"]:
            continue
        wid = row["work_id"]
        original = json.loads(row["public"])
        if original["work_id"] != wid:
            raise ValueError("Invalid work identity in ETL snapshot.")
        fields, live = set(json.loads(row["public_fields"])), json.loads(row["fields"])
        shared = {key: value for key, value in original.items() if key in fields and live.get(key) == value}
        if not shared.get("title"):
            continue
        while current and current[0] < wid:
            current = next(refs, None)
        provenance = current[1] if current and current[0] == wid else []
        if not provenance:
            raise ValueError("Missing active provenance for a public work.")
        yield convert({**shared, "work_id": wid, "simulated": bool(row["simulated"])},
                      row["work_type"], provenance)
    if count != release["canonical_real"] + release["canonical_simulated"]:
        raise ValueError("The ETL release row count does not match its publication metadata.")


def source_references(db, release_time):
    rows = db.execute(
        "SELECT DISTINCT o.work_id,o.source,o.simulated,t.manifest_path,t.manifest_hash "
        "FROM observation o JOIN task t ON t.id=o.task_id "
        "WHERE o.disposition='valid' AND o.withdrawn=0 AND o.work_id IS NOT NULL ORDER BY o.work_id,o.source"
    )
    catalogs = {}
    for wid, group in groupby(rows, key=lambda r: r["work_id"]):
        refs = []
        for row in group:
            key = row["manifest_path"], row["manifest_hash"]
            if key not in catalogs:
                try:
                    manifest = load_manifest(key[0])
                except SourceError:
                    catalogs[key] = {}
                else:
                    catalogs[key] = {source.id: source for source in manifest.sources if source.approved
                                     and manifest.fingerprint == key[1]}
            source = catalogs[key].get(row["source"])
            refs.append({"source_id": row["source"], "source_url": source.url if source else None,
                         "observed_at": observation_time(source, release_time),
                         "simulation": bool(row["simulated"])})
        yield wid, refs


def observation_time(source, fallback):
    if source:
        try:
            value = datetime.fromisoformat(source.acquired_at.replace("Z", "+00:00"))
            if value.tzinfo is not None:
                return stamp(value)
        except ValueError:
            pass
    return to_stamp(fallback)


def convert(item, work_type, provenance):
    institutions, authors = [], []
    for author in item.get("authors") or []:
        if not author.get("name") or not author.get("scholar_id"):
            continue
        organization = references([{"id": i.get("institution_id"), "name": i.get("name")}
                                   for i in author.get("institutions", [])])
        institutions.extend(organization)
        authors.append({"id": author["scholar_id"], "name": author["name"], "institutions": organization})
    field = (item.get("domain") or {}).get("public")
    return {"id": item["work_id"], "type": work_type, "title": item["title"], "year": item.get("year"),
            "doi": item.get("doi"), "venue": item.get("venue"), "abstract": item.get("abstract"), "keywords": item.get("keywords") or [],
            "authors": references(authors), "institutions": references(institutions), "sources": provenance,
            "source": {"name": provenance[0]["source_id"] if provenance else None,
                       "url": provenance[0]["source_url"] if provenance else None, "link_status": "unknown"},
            "fields": [{"id": field, "name": field}] if field and field != "unknown" else [],
            "simulated": item["simulated"]}
