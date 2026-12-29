"""HTTP adapter around member 7's local collection scheduler."""

import json
from contextlib import closing
from pathlib import Path

from flask import g, jsonify, request

from etl_b.sources import load_manifest
from etl_b.tasks import Scheduler

from .catalog import TYPES, to_stamp, upstream_db, upstream_release
from .db import Problem, conflict, fingerprint, identifier, idem, invalid, missing, only, text_field, version_field
from .identity import actor


def register_tasks(api, browser, path, sources_path):
    def get_scheduler():
        if not path or not Path(path).is_file():
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The collection scheduler is unavailable.")
        return Scheduler(path)

    def sources():
        if not sources_path:
            return {}
        try:
            config = Path(sources_path).resolve()
            data = json.loads(config.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            return {sid: config.parent.joinpath(item).resolve() for sid, item in data.items()}
        except (OSError, TypeError, ValueError) as exc:
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The source configurations are unavailable.") from exc

    def task_json(task, for_browser=False):
        processed = task["counts"].get("read", 0)
        status, tid = task["status"], task["id"]
        updated = to_stamp(task["updated_at"])
        if for_browser:
            return {"id": tid, "status": status, "source_id": task["source_code"], "source_name": task["source_code"],
                    "fetched_count": processed, "created_at": to_stamp(task["created_at"]), "updated_at": updated,
                    "last_error": task["error_code"], "version": task["version"]}
        release_id = None
        if task["data_version"] is not None:
            with closing(upstream_db(path)) as upstream:
                current, token = upstream_release(upstream)
            if current and current["id"] == task["data_version"]:
                record = g.db.execute("SELECT id FROM release WHERE upstream_token IN (%s,%s) ORDER BY active DESC,published_at DESC LIMIT 1",
                                      (token, "real:" + token)).fetchone()
                release_id = record["id"] if record else None
        return {"task_id": tid, "state": status, "version": task["version"], "processed_count": processed,
                "failure_summary": task["error_code"], "data_version": release_id, "updated_at": updated}

    @browser.get("/admin/sources")
    def list_sources():
        actor(admin=True)
        return jsonify([{"id": sid, "name": sid} for sid in sorted(sources())])

    @browser.get("/admin/tasks")
    def list_tasks():
        actor(admin=True)
        if not path or not Path(path).is_file():
            return jsonify([])
        with closing(get_scheduler()) as scheduler:
            tids = scheduler.conn.execute("SELECT id FROM task ORDER BY created_at DESC,id LIMIT 100").fetchall()
            return jsonify([task_json(scheduler.get(row["id"]), True) for row in tids])

    @api.get("/admin/collection-tasks/<tid>")
    def get_task(tid):
        actor(admin=True)
        with closing(get_scheduler()) as scheduler:
            return task_json(scheduler.get(tid))

    @api.post("/admin/collection-tasks")
    @browser.post("/admin/tasks")
    def create_task():
        from .app import json_body
        aid = actor(admin=True)
        for_browser = request.blueprint == browser.name
        data = json_body()
        only(data, "source_id request_key" if for_browser else
             "source_configuration_id work_types previous_task_id request_key")
        sid = text_field(data, "source_id" if for_browser else "source_configuration_id")
        source = sources().get(sid)
        if not source:
            raise missing()
        manifest = load_manifest(source)
        allowed = {item.work_type for item in manifest.sources}
        selected = sorted(allowed)
        if not for_browser:
            selected = data.get("work_types")
            if (not isinstance(selected, list) or not selected or
                    any(item not in TYPES for item in selected) or set(selected) != allowed):
                raise invalid("work_types", "Select the complete set of types declared by this source configuration.")
        previous = text_field(data, "previous_task_id") if data.get("previous_task_id") is not None else None

        def execute():
            with closing(get_scheduler()) as scheduler:
                if previous:
                    prior = scheduler.get(previous)
                    if prior["status"] != "STOPPED" or prior["manifest_hash"] != manifest.fingerprint:
                        raise conflict("Choose a stopped task from the same configuration.")
                key = fingerprint([aid, sid, text_field(data, "request_key"), previous])
                tid = scheduler.create(aid, source, request_key=key, previous_task_id=previous)
                return task_json(scheduler.get(tid), for_browser)

        result = idem(g.db, aid, "task.create" + (".browser" if for_browser else ""),
                      {**data, "work_types": sorted(selected)}, execute)
        return result, 202, {"Location": "/api/v1/admin/collection-tasks/" + result.get("task_id", result.get("id"))}

    @api.post("/admin/collection-tasks/<tid>/<action>-requests")
    @browser.post("/admin/tasks/<tid>/<action>")
    def command(tid, action):
        from .app import json_body
        aid = actor(admin=True)
        if action not in ("stop", "retry"):
            raise missing()
        data = json_body()
        only(data, "expected_version request_key")
        expected, key = version_field(data), text_field(data, "request_key")
        for_browser = request.blueprint == browser.name
        digest = fingerprint([tid, expected])
        with closing(get_scheduler()) as scheduler:
            conn = scheduler.conn
            command_table(conn)

            def recover(now):
                row = conn.execute("SELECT * FROM b_task_command WHERE actor=? AND intent=? AND request_key=? "
                                   "AND accepted_at>?", (aid, action, key, now - 86400)).fetchone()
                if row and row["fingerprint"] != digest:
                    raise conflict("This request key was used for different data.", "IDEMPOTENCY_CONFLICT")
                return row["id"] if row else None

            def record(state, now):
                cmd_id = identifier("cmd_")
                conn.execute("DELETE FROM b_task_command WHERE actor=? AND intent=? AND request_key=? AND accepted_at<=?",
                             (aid, action, key, now - 86400))
                conn.execute("INSERT INTO b_task_command VALUES (?,?,?,?,?,?,?,?)",
                             (cmd_id, aid, tid, action, key, digest, str(state), now))
                return cmd_id

            mutate = scheduler.stop if action == "stop" else scheduler.retry
            command_id = mutate(tid, expected_version=expected, replay=recover, on_accept=record)
            result = task_json(scheduler.get(tid), True) if for_browser else find_command(conn, command_id)
        return result, 202, {"Location": "/api/v1/admin/task-commands/" + command_id}

    @api.get("/admin/task-commands/<cid>")
    def get_command(cid):
        actor(admin=True)
        with closing(get_scheduler()) as scheduler:
            command_table(scheduler.conn)
            return find_command(scheduler.conn, cid)


def command_table(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS b_task_command (id TEXT PRIMARY KEY, actor TEXT NOT NULL, "
                 "task_id TEXT NOT NULL, intent TEXT NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL, "
                 "target_state TEXT NOT NULL, accepted_at REAL NOT NULL, UNIQUE(actor,intent,request_key))")


def find_command(conn, cid):
    row = conn.execute("SELECT * FROM b_task_command WHERE id=?", (cid,)).fetchone()
    if not row:
        raise missing()
    return {"command_id": cid, "task_id": row["task_id"], "intent": row["intent"].upper(),
            "command_state": "ACCEPTED", "version": 1, "updated_at": to_stamp(row["accepted_at"])}
