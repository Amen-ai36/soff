"""Read only the published snapshot feed for an index consumer."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


class FeedError(ValueError):
    pass


class IndexFeed:
    def __init__(self, db_path):
        self.uri = Path(db_path).resolve().as_uri() + "?mode=ro"

    @contextmanager
    def _snapshot(self):
        with closing(sqlite3.connect(self.uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            yield db

    @staticmethod
    def _page(scope, after_work_id, limit):
        if not re.fullmatch(r"[\w.-]{1,80}", scope):
            raise FeedError("成果范围无效")
        if not 1 <= limit <= 1000 or not re.fullmatch(r"(?:[0-9a-f]{64})?", after_work_id):
            raise FeedError("分页条数或游标无效")

    def changes(self, scope, *, after_version=0, version=None, after_work_id="", limit=100):
        self._page(scope, after_work_id, limit)
        if not 0 <= after_version < 2 ** 63 or (version is not None and (not 1 <= version < 2 ** 63 or after_version)):
            raise FeedError("指定一个已确认版本或一个目标版本")
        if version is None and after_work_id:
            raise FeedError("续页必须指定目标版本")
        with self._snapshot() as db:
            if version is None:
                target = db.execute("""
                    SELECT id,version FROM etl_snapshot WHERE scope=? AND version>? ORDER BY version LIMIT 1
                """, (scope, after_version)).fetchone()
            else:
                target = db.execute("SELECT id,version FROM etl_snapshot WHERE scope=? AND version=?",
                                    (scope, version)).fetchone()
                if target is None:
                    raise FeedError("找不到指定的发布版本")
            if target is None:
                return None
            previous = db.execute("""
                SELECT id,version FROM etl_snapshot WHERE scope=? AND version<? ORDER BY version DESC LIMIT 1
            """, (scope, target["version"])).fetchone()
            rows = db.execute("""
                SELECT o.work_id,o.action, COALESCE(e.simulated,p.simulated) AS simulated,e.projection
                FROM etl_outbox o
                LEFT JOIN etl_snapshot_entry e ON e.snapshot_id=o.snapshot_id AND e.work_id=o.work_id
                LEFT JOIN etl_snapshot_entry p ON p.snapshot_id=? AND p.work_id=o.work_id AND o.action='RETRACT'
                WHERE o.snapshot_id=? AND o.work_id>? ORDER BY o.work_id LIMIT ?
            """, (previous["id"] if previous else None, target["id"], after_work_id, limit + 1)).fetchall()
        events = []
        for row in rows[:limit]:
            document = row["projection"]
            events.append({"event_id": f'{target["id"]}:{row["work_id"]}', "work_id": row["work_id"],
                           "action": row["action"], "is_simulated": bool(row["simulated"]),
                           "projection_hash": hashlib.sha256(document.encode("utf-8")).hexdigest() if document else None})
        return {"scope": scope, "snapshot_id": target["id"], "version": target["version"],
                "previous_version": previous["version"] if previous else None, "events": events,
                "next_after_work_id": rows[limit - 1]["work_id"] if len(rows) > limit else None}

    @staticmethod
    def _current(db, scope, version):
        head = db.execute("""
            SELECT s.id,s.version FROM etl_published p JOIN etl_snapshot s ON s.id=p.snapshot_id WHERE p.scope=?
        """, (scope,)).fetchone()
        if version is not None and (head is None or head["version"] != version):
            raise FeedError("当前发布版本已变更，请按最新版本重新读取")
        return head

    def projection(self, scope, *, version=None, after_work_id="", limit=100):
        self._page(scope, after_work_id, limit)
        if after_work_id and version is None:
            raise FeedError("续页必须指定快照版本")
        with self._snapshot() as db:
            head = self._current(db, scope, version)
            if head is None:
                return None
            rows = db.execute("""
                SELECT work_id,projection FROM etl_snapshot_entry
                WHERE snapshot_id=? AND work_id>? ORDER BY work_id LIMIT ?
            """, (head["id"], after_work_id, limit + 1)).fetchall()
        return {"scope": scope, "snapshot_id": head["id"], "version": head["version"],
                "works": [json.loads(row["projection"]) for row in rows[:limit]],
                "next_after_work_id": rows[limit - 1]["work_id"] if len(rows) > limit else None}

    def document(self, scope, version, work_id):
        self._page(scope, work_id, 1)
        if not work_id or version is None:
            raise FeedError("查询单项必须指定成果 ID 和当前发布版本")
        with self._snapshot() as db:
            head = self._current(db, scope, version)
            row = db.execute("SELECT projection FROM etl_snapshot_entry WHERE snapshot_id=? AND work_id=?",
                             (head["id"], work_id)).fetchone()
        return json.loads(row["projection"]) if row else None
