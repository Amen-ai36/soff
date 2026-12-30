"""Read interface for published ETL snapshots."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from itertools import chain
from pathlib import Path


class CatalogUnavailable(RuntimeError):
    """The published catalog could not be read."""


@dataclass(frozen=True)
class PublishedSnapshot:
    id: str
    version: int
    works: tuple[dict, ...]


class PublishedCatalog:
    def __init__(self, db_path):
        self.uri = Path(db_path).resolve().as_uri() + "?mode=ro"

    def read(self, scope, *, simulated):
        try:
            with closing(sqlite3.connect(self.uri, uri=True)) as db:
                db.row_factory = sqlite3.Row
                return read_snapshot(db, scope, simulated)
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise CatalogUnavailable("当前发布快照无法读取") from exc


def publication(db, scope):
    """Resolve a published ETL task and its atomic, physical counts in one read."""
    row = db.execute("""
        SELECT s.id, s.version, s.manifest_hash, s.published_at, t.result,
               EXISTS (SELECT 1 FROM etl_snapshot_entry e WHERE e.snapshot_id=s.id) AS has_entries
        FROM etl_published p
        LEFT JOIN etl_snapshot s ON s.id=p.snapshot_id AND s.scope=p.scope
        LEFT JOIN etl_task t ON t.id=s.id AND t.status='SUCCEEDED'
            AND t.scope=s.scope AND t.version=s.version AND t.manifest_hash=s.manifest_hash
        WHERE p.scope=?
    """, (scope,)).fetchone()
    if row is not None and not all(row[:-1]):
        raise CatalogUnavailable("发布指针或任务状态异常")
    return row


def stream_entries(db, snapshot_id, simulated):
    """Stream a single immutable publication without retaining its projections."""
    source = db.execute("""
        SELECT work_id,work_type,projection FROM etl_snapshot_entry
        WHERE snapshot_id=? AND simulated=?
    """, (snapshot_id, int(simulated)))
    for row in source:
        work = json.loads(row["projection"])
        if (not isinstance(work, dict) or work.get("work_id", row["work_id"]) != row["work_id"]
                or work.get("type", row["work_type"]) != row["work_type"]
                or work.get("is_simulated", simulated) != simulated):
            raise CatalogUnavailable("发布投影与索引不匹配")
        work["type"] = row["work_type"]
        yield work


def read_snapshot(db, scope, simulated, limit=-1):
    # One statement reads the pointer and entries from the same SQLite snapshot.
    source = db.execute("""
        SELECT s.id,s.version,e.work_id,e.work_type,e.projection
        FROM etl_published p JOIN etl_snapshot s ON s.id=p.snapshot_id
        LEFT JOIN etl_snapshot_entry e ON s.id=e.snapshot_id AND e.simulated=?
        WHERE p.scope=? ORDER BY e.work_id LIMIT ?
    """, (int(simulated), scope, limit))
    first = source.fetchone()
    if first is None:
        return None
    works = []
    if first["work_id"] is not None:
        for row in chain((first,), source):
            work = json.loads(row["projection"])
            if not isinstance(work, dict):
                raise ValueError("Invalid published work")
            work.setdefault("work_id", row["work_id"])
            work.setdefault("type", row["work_type"])
            works.append(work)
    return PublishedSnapshot(first["id"], first["version"], tuple(works))
