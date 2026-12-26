import json
from collections import defaultdict
from contextlib import closing
from datetime import datetime

from etl_b.sources import SourceError, load_manifest

from .catalog import references, to_stamp, upstream_db, upstream_release
from .db import stamp


def load(path):
    with closing(upstream_db(path)) as db:
        db.execute("BEGIN")
        release, token = upstream_release(db)
        if not release:
            raise ValueError("No active release in the ETL database.")
        snapshot = db.execute(
            "SELECT s.public,w.work_type,w.active FROM snapshot s JOIN work w ON w.work_id=s.work_id "
            "WHERE s.version_id=? ORDER BY s.work_id", (release["id"],)
        ).fetchall()
        active = db.execute("SELECT work_id,public_fields,fields,simulated FROM work WHERE active=1").fetchall()
        allowed = {row["work_id"]: row for row in active}
        if len(snapshot) != release["canonical_real"] + release["canonical_simulated"]:
            raise ValueError("The ETL release row count does not match its publication metadata.")
        provenance = source_references(db, release["created_at"])
        items = []
        for row in snapshot:
            original = json.loads(row["public"])
            current = allowed.get(original["work_id"])
            if not current:
                continue
            fields, live = set(json.loads(current["public_fields"])), json.loads(current["fields"])
            # If a previously public field was withdrawn or replaced, wait for a new published value.
            shared = {key: value for key, value in original.items() if key in fields and live.get(key) == value}
            if not shared.get("title"):
                continue
            items.append(convert({**shared, "work_id": original["work_id"],
                                  "simulated": bool(current["simulated"])}, row["work_type"],
                                 provenance[original["work_id"]]))
    return items, to_stamp(release["created_at"]), token


def source_references(db, release_time):
    rows = db.execute(
        "SELECT DISTINCT o.work_id,o.source,o.simulated,t.manifest_path,t.manifest_hash "
        "FROM observation o JOIN task t ON t.id=o.task_id "
        "WHERE o.disposition='valid' AND o.withdrawn=0 AND o.work_id IS NOT NULL ORDER BY o.work_id,o.source"
    )
    refs = defaultdict(list)
    catalogs = {}
    for row in rows:
        path, expected = row["manifest_path"], row["manifest_hash"]
        key = (path, expected)
        if key not in catalogs:
            try:
                manifest = load_manifest(path)
            except SourceError:
                catalogs[key] = {}
            else:
                catalogs[key] = {source.id: source for source in manifest.sources if source.approved
                                 and manifest.fingerprint == expected}
        source = catalogs[key].get(row["source"])
        refs[row["work_id"]].append({
            "source_id": row["source"], "source_url": source.url if source else None,
            "observed_at": observation_time(source, release_time),
            "simulation": bool(row["simulated"]),
        })
    return refs


def observation_time(source, fallback):
    if source:
        try:
            value = datetime.fromisoformat(source.acquired_at)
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
            "doi": item.get("doi"), "venue": item.get("venue"), "abstract": item.get("abstract"), "keywords": [],
            "authors": references(authors), "institutions": references(institutions), "sources": provenance,
            "source": {"name": provenance[0]["source_id"] if provenance else None,
                       "url": provenance[0]["source_url"] if provenance else None, "link_status": "unknown"},
            "fields": [{"id": field, "name": field}] if field and field != "unknown" else [],
            "simulated": item["simulated"]}
