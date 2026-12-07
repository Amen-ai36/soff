"""Local ETL management service for the administrator UI integration."""

import logging
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Lock

from .pipeline import Pipeline, TaskError
from .sources import load_manifest


LOG = logging.getLogger(__name__)
STATES = frozenset({"DRAFT", "QUEUED", "RUNNING", "STOPPING", "STOPPED", "RETRY_WAIT", "SUCCEEDED",
                    "PARTIAL_SUCCESS", "FAILED", "CANCELLED"})


class ManagementConflict(TaskError):
    pass


class TaskManager:
    def __init__(self, db_path, manifests):
        self.db_path = db_path
        self.manifests = {name: Path(path).resolve(strict=True) for name, path in manifests.items()}
        if any(not re.fullmatch(r"[\w.-]{1,80}", name) for name in self.manifests):
            raise ValueError("无效的清单标识")
        for path in self.manifests.values():
            load_manifest(path)
        with closing(Pipeline(db_path)):
            pass
        self.lock = Lock()
        self.active = {}
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="etl-admin")

    def close(self):
        self.executor.shutdown()

    def _open(self):
        return closing(Pipeline(self.db_path, initialize=False))

    def available(self):
        items = []
        for name, path in sorted(self.manifests.items()):
            manifest = load_manifest(path)
            items.append({"manifest_id": name, "scope": manifest.scope, "version": manifest.version})
        return {"items": items}

    def create(self, manifest_id, *, request_key=None, batch_size=200):
        if not isinstance(manifest_id, str) or manifest_id not in self.manifests:
            raise TaskError("请选择服务启动时登记的清单")
        if request_key is not None and (not isinstance(request_key, str) or not 1 <= len(request_key) <= 128):
            raise TaskError("无效的幂等键")
        if type(batch_size) is not int or not 1 <= batch_size <= 5000:
            raise TaskError("批大小必须在 1～5000 之间")
        with self._open() as pipeline:
            task_id = pipeline.create(self.manifests[manifest_id], request_key, batch_size)
            return pipeline.status(task_id)

    def list(self, *, scope=None, status=None, before=None, limit=20):
        if not 1 <= limit <= 100 or (before is not None and not 1 <= before < 2 ** 63):
            raise TaskError("无效的分页参数")
        if scope is not None and not re.fullmatch(r"[\w.-]{1,80}", scope):
            raise TaskError("无效的采集范围")
        if status is not None and status not in STATES:
            raise TaskError("无效的任务状态")
        with self._open() as pipeline:
            return pipeline.list_tasks(scope=scope, status=status, before=before, limit=limit)

    def inspect(self, task_id, *, report=False):
        with self._open() as pipeline:
            return pipeline.quality_report(task_id) if report else pipeline.status(task_id)

    def stop(self, task_id):
        with self._open() as pipeline:
            pipeline.request_stop(task_id)
            return pipeline.status(task_id)

    def launch(self, task_id, *, resume=False):
        with self.lock, self._open() as pipeline:
            current = pipeline.status(task_id)
            scope = current["scope"]
            active = self.active.get(scope)
            if current["status"] in {"FAILED", "CANCELLED", "SUCCEEDED"}:
                return {**current, "execution_accepted": False}
            if active == task_id:
                if resume and current["status"] in {"STOPPED", "STOPPING", "PARTIAL_SUCCESS"}:
                    raise ManagementConflict("请在本次执行退出后重试恢复")
                return {**current, "execution_accepted": True}
            if active is not None:
                raise ManagementConflict("同范围已有采集任务正在执行")
            if current["status"] in {"STOPPED", "PARTIAL_SUCCESS"} and not resume:
                raise ManagementConflict("请显式恢复已停下的任务")
            self.active[scope] = task_id
            self.executor.submit(self._run, task_id, scope, resume)
            return {**current, "execution_accepted": True}

    def _run(self, task_id, scope, resume):
        try:
            with self._open() as pipeline:
                pipeline.run(task_id, resume=resume)
        except (TaskError, sqlite3.Error):
            LOG.exception("Local ETL worker could not advance task %s", task_id)
        finally:
            with self.lock:
                self.active.pop(scope)
