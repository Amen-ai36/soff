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
