"""Private HTTP routes for the A-group ETL management candidate."""

import json
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from etl.management import ManagementConflict
from etl.pipeline import TaskError, TaskNotFound
from etl.sources import SourceError

from .domain import ServiceError


ROOT = "/internal/etl/tasks"
MANIFESTS = "/internal/etl/manifests"
DETAIL = re.compile(rf"{ROOT}/([0-9a-f]{{32}})(?:/(report|start|stop|resume))?")


def is_etl_admin_path(path):
    return path in {ROOT, MANIFESTS} or path.startswith(ROOT + "/")


def _number(query, name, default=None):
    value = query.get(name, [None])[0]
    return int(value) if value is not None else default


def _request_body(handler):
    size = int(handler.headers.get("Content-Length", "0"))
    if not 1 <= size <= 4096:
        raise ValueError("创建请求必须是 4 KiB 以内的 JSON 对象")
    body = json.loads(handler.rfile.read(size))
    if not isinstance(body, dict):
        raise ValueError("创建请求必须是 JSON 对象")
    return body


def handle_etl_admin(handler):
    url = urlsplit(handler.path)
    manager = handler.etl_manager
    try:
        if manager is None:
            raise ServiceError("NOT_FOUND", "采集管理未启用")
        principal = handler.service.principal(handler._token())
        if principal["role"] != "admin":
            raise ServiceError("FORBIDDEN", "需要管理员权限")
        if url.path == MANIFESTS and handler.command == "GET":
            return handler._send(200, manager.available())
        if url.path == ROOT:
            if handler.command == "GET":
                query = parse_qs(url.query)
                return handler._send(200, manager.list(scope=query.get("scope", [None])[0],
                    status=query.get("status", [None])[0], before=_number(query, "before"),
                    limit=_number(query, "limit", 20)))
            body = _request_body(handler)
            result = manager.create(body.get("manifest_id"), request_key=body.get("idempotency_key"),
                                    batch_size=body.get("batch_size", 200))
            return handler._send(200, result)
        match = DETAIL.fullmatch(url.path)
        if match:
            task_id, action = match.groups()
            if handler.command == "GET" and action in {None, "report"}:
                return handler._send(200, manager.inspect(task_id, report=action == "report"))
            if handler.command == "POST":
                if action == "stop":
                    return handler._send(200, manager.stop(task_id))
                if action in {"start", "resume"}:
                    result = manager.launch(task_id, resume=action == "resume")
                    return handler._send(202 if result["execution_accepted"] else 200, result)
        raise ServiceError("NOT_FOUND", "找不到采集管理操作")
    except ServiceError as exc:
        statuses = {"UNAUTHENTICATED": 401, "FORBIDDEN": 403, "NOT_FOUND": 404}
        return handler._send(statuses[exc.category], {"category": exc.category, "message": str(exc)})
    except TaskNotFound as exc:
        return handler._send(404, {"category": "NOT_FOUND", "message": str(exc)})
    except ManagementConflict as exc:
        return handler._send(409, {"category": "CONFLICT", "message": str(exc)})
    except (TaskError, SourceError) as exc:
        return handler._send(400, {"category": "INVALID_INPUT", "message": str(exc)})
    except ValueError:
        return handler._send(400, {"category": "INVALID_INPUT", "message": "采集管理参数无效"})
    except sqlite3.Error:
        return handler._send(503, {"category": "DEPENDENCY_UNAVAILABLE", "message": "采集存储暂不可用"})
