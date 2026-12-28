"""任务控制、调度、批次事务与发布（SPEC-M7-INGEST §1、§3–§6，设计稿 01 §3、02 §6）。

B 组语义：STOPPED 为终态，重跑要新建任务并引用 previous_task_id；FAILED 可 retry（attempt+1，同一任务）。
状态：PENDING / RUNNING / RETRY_WAIT / STOPPING / STOPPED / FAILED / SUCCEEDED，阶段写 ``stage``。
SQLite 本地候选：用 BEGIN IMMEDIATE + 条件 UPDATE 代替 SKIP LOCKED；执行代次令牌防止旧执行者回写。
"""
import hashlib
import json
import random
import time
import uuid

from .clean import RULE_VERSION
from .pipeline import COUNT_KEYS, Ctx, ledger_errors, process_row
from .sources import SourceError, digest, iter_rows, json_text, load_manifest
from .store import connect, dumps

SNAPSHOT_CHUNK = 1000             # 发布时流式读写 work 的分块大小，峰值内存与成果总数无关

LEASE_SECONDS = 30.0
BACKOFF = (1, 2, 4, 8)           # 候选配置，不是已批准值
MAX_AUTO_RETRIES = 4
TERMINAL = ("SUCCEEDED", "FAILED", "STOPPED")
ACTIVE = ("PENDING", "RUNNING", "RETRY_WAIT", "STOPPING")


class TaskError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class StaleToken(Exception):
    """执行代次令牌或租约已失效，旧执行者的写入被拒绝。"""


def _event(conn, task_id, attempt, event, detail, now):
    conn.execute("INSERT INTO task_run (task_id,attempt,event,detail,at) VALUES (?,?,?,?,?)",
                 (task_id, attempt, event, detail, now))


def _zero():
    return {k: 0 for k in COUNT_KEYS}


def _snapshot_public(row):
    """快照中的公开 JSON 文本：work_id、simulated 与公开字段白名单。"""
    fields, public = json.loads(row["fields"]), json.loads(row["public_fields"])
    item = {"work_id": row["work_id"], "simulated": bool(row["simulated"])}
    item.update({k: fields[k] for k in public if k in fields})
    return dumps(item)


class Scheduler:
    def __init__(self, db_path, clock=time.time, rng=None, owner=None, group="b"):
        self.conn = connect(db_path)
        self.clock = clock
        self.rng = rng or random.Random()
        self.owner = owner or uuid.uuid4().hex[:8]
        self.group = group

    def close(self):
        self.conn.close()

    # ---------------- 命令入口（TaskControl） ----------------
    def create(self, account_id, manifest_path, *, request_key, is_admin=True, batch_size=100,
               mode="live", previous_task_id=None, config=None):
        """202 语义：只表示受理。同键同参返回原任务；同键异参 409；同范围已有非终态任务 409。"""
        if not is_admin:
            raise TaskError(403, "FORBIDDEN", "需要管理资格")
        manifest = load_manifest(manifest_path)      # 许可未放行时直接 SourceError，拒绝创建
        if config is not None:
            config.verify_manifest(manifest_path, manifest)
        source_code = ",".join(s.id for s in manifest.sources)
        params_hash = digest({"manifest": manifest.fingerprint, "mode": mode, "batch": batch_size})
        scope_hash = digest({"scope": manifest.scope, "mode": mode})
        now = self.clock()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            prior = self.conn.execute("SELECT params_hash,task_id FROM idempotency WHERE account_id=? "
                                      "AND operation='create' AND request_key=?",
                                      (account_id, request_key)).fetchone()
            if prior:
                if prior["params_hash"] != params_hash:
                    raise TaskError(409, "IDEMPOTENCY_CONFLICT", "同一 request_key 参数不同")
                self.conn.execute("COMMIT")
                return prior["task_id"]
            if self.conn.execute("SELECT 1 FROM task WHERE source_code=? AND scope_hash=? AND status IN "
                                 "('PENDING','RUNNING','RETRY_WAIT','STOPPING')",
                                 (source_code, scope_hash)).fetchone():
                raise TaskError(409, "SCOPE_BUSY", "同范围已有未结束的任务")
            inherited = None
            if previous_task_id is not None:
                inherited = self._validate_previous(previous_task_id, account_id, manifest, source_code)
            task_id = "T" + uuid.uuid4().hex[:12]
            counts = inherited["counts"] if inherited else dumps(_zero())
            checkpoint = inherited["checkpoint"] if inherited else 0
            batch_no = inherited["batch_no"] if inherited else 0
            self.conn.execute(
                "INSERT INTO task (id,account_id,request_key,source_code,scope_hash,params_hash,manifest_path,"
                "manifest_hash,rule_version,mode,status,stage,batch_size,previous_task_id,counts,checkpoint,"
                "batch_no,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'PENDING','queued',?,?,?,?,?,?,?)",
                (task_id, account_id, request_key, source_code, scope_hash, params_hash, str(manifest.path),
                 manifest.fingerprint, RULE_VERSION, mode, batch_size, previous_task_id, counts, checkpoint,
                 batch_no, now, now))
            if inherited:
                self.conn.execute(
                    "INSERT INTO batch_receipt (task_id,batch_no,receipt) SELECT ?,batch_no,receipt "
                    "FROM batch_receipt WHERE task_id=?", (task_id, previous_task_id))
            self.conn.execute("INSERT INTO idempotency (account_id,operation,request_key,params_hash,task_id) "
                              "VALUES (?,?,?,?,?)", (account_id, "create", request_key, params_hash, task_id))
            _event(self.conn, task_id, 1, "create",
                   f"account={account_id}" + (f" previous={previous_task_id}" if inherited else ""), now)
            self.conn.execute("COMMIT")
            return task_id
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def _validate_previous(self, previous_task_id, account_id, manifest, source_code):
        """恢复前校验：前序任务存在、已 STOPPED、账号/来源/类型/输入摘要/规则版本一致。"""
        prev = self.conn.execute("SELECT * FROM task WHERE id=?", (previous_task_id,)).fetchone()
        if not prev:
            raise TaskError(404, "NOT_FOUND", "前序任务不存在")
        if prev["status"] != "STOPPED":
            raise TaskError(409, "PREVIOUS_NOT_STOPPED", "前序任务不是 STOPPED，不能恢复")
        if prev["account_id"] != account_id:
            raise TaskError(409, "PREVIOUS_PERMISSION_MISMATCH", "前序任务账号不一致")
        if prev["source_code"] != source_code:
            raise TaskError(409, "PREVIOUS_SOURCE_MISMATCH", "前序任务来源不一致")
        try:
            prev_manifest = load_manifest(prev["manifest_path"])
        except SourceError as exc:
            raise TaskError(409, "PREVIOUS_MANIFEST_INVALID", "前序任务清单无法读取或已失效") from exc
        if ({s.id: s.work_type for s in prev_manifest.sources}
                != {s.id: s.work_type for s in manifest.sources}):
            raise TaskError(409, "PREVIOUS_TYPE_MISMATCH", "前序任务来源类型不一致")
        if prev["manifest_hash"] != manifest.fingerprint:
            raise TaskError(409, "PREVIOUS_INPUT_MISMATCH", "前序任务输入摘要不一致")
        if prev["rule_version"] != RULE_VERSION:
            raise TaskError(409, "PREVIOUS_RULE_VERSION_MISMATCH", "前序任务规则版本不一致")
        return prev

    def get(self, task_id):
        row = self.conn.execute("SELECT * FROM task WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise TaskError(404, "NOT_FOUND", "任务不存在")
        task = dict(row)
        task["counts"] = json.loads(task["counts"])
        task["processed_count"] = task["counts"]["read"]
        task["data_version"] = task["data_version_code"] or None
        return task

    def stop(self, task_id, *, expected_version=None, replay=None, on_accept=None):
        """RETRY_WAIT/PENDING 直接 STOPPED；RUNNING 进 STOPPING；终态不变（SUCCEEDED 返回既有成功）。"""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            now = self.clock()
            if replay and (receipt := replay(now)):
                self.conn.execute("COMMIT")
                return receipt
            task = self.conn.execute("SELECT * FROM task WHERE id=?", (task_id,)).fetchone()
            if not task:
                raise TaskError(404, "NOT_FOUND", "任务不存在")
            if expected_version is not None and task["version"] != expected_version:
                raise TaskError(409, "VERSION_CONFLICT", "任务版本已变化")
            status = task["status"]
            if status in TERMINAL or status == "STOPPING":
                result = on_accept(status, now) if on_accept else status
                self.conn.execute("COMMIT")
                return result
            new = "STOPPED" if status in ("PENDING", "RETRY_WAIT") else "STOPPING"
            self.conn.execute("UPDATE task SET status=?,stage=?,version=version+1,lease_owner=CASE WHEN ?='STOPPED' "
                              "THEN NULL ELSE lease_owner END,updated_at=? WHERE id=?",
                              (new, new.lower(), new, now, task_id))
            _event(self.conn, task_id, task["attempt"], "stop", status, now)
            result = on_accept(new, now) if on_accept else new
            self.conn.execute("COMMIT")
            return result
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def retry(self, task_id, *, expected_version=None, replay=None, on_accept=None):
        """只对 FAILED 有效：attempt+1 回 PENDING，旧尝试日志保留。STOPPED 返回 409 并提示新建任务。"""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            now = self.clock()
            if replay and (receipt := replay(now)):
                self.conn.execute("COMMIT")
                return receipt
            task = self.conn.execute("SELECT * FROM task WHERE id=?", (task_id,)).fetchone()
            if not task:
                raise TaskError(404, "NOT_FOUND", "任务不存在")
            if expected_version is not None and task["version"] != expected_version:
                raise TaskError(409, "VERSION_CONFLICT", "任务版本已变化")
            if task["status"] == "STOPPED":
                raise TaskError(409, "STOPPED_IS_TERMINAL", "已停止的任务不能重试，请新建任务并引用 previous_task_id")
            if task["status"] != "FAILED":
                raise TaskError(409, "NOT_RETRYABLE", f"状态 {task['status']} 不可重试")
            if self.conn.execute("SELECT 1 FROM task WHERE source_code=? AND scope_hash=? AND id!=? AND status IN "
                                 "('PENDING','RUNNING','RETRY_WAIT','STOPPING')",
                                 (task["source_code"], task["scope_hash"], task_id)).fetchone():
                raise TaskError(409, "SCOPE_BUSY", "同范围已有未结束的任务")
            self.conn.execute(
                "UPDATE task SET status='PENDING',stage='queued',attempt=attempt+1,auto_retries=0,version=version+1,"
                "lease_owner=NULL,lease_until=NULL,next_attempt_at=NULL,error_code=NULL,error_message=NULL,"
                "token=token+1,updated_at=? WHERE id=?", (now, task_id))
            _event(self.conn, task_id, task["attempt"] + 1, "retry", "manual", now)
            result = on_accept("PENDING", now) if on_accept else task["attempt"] + 1
            self.conn.execute("COMMIT")
            return result
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    # ---------------- 领取、续约、令牌校验 ----------------
    def claim(self):
        """条件领取 PENDING 或到期 RETRY_WAIT，或租约已过期的 RUNNING/STOPPING。返回 (task_id, token)。

        每个来源范围同时至多一个执行者；接管时令牌 +1，旧执行者之后的写入全部被拒绝。
        """
        now = self.clock()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self.conn.execute(
                "SELECT * FROM task WHERE (status='PENDING') OR (status='RETRY_WAIT' AND next_attempt_at<=?) "
                "OR (status IN ('RUNNING','STOPPING') AND lease_until<?) ORDER BY created_at LIMIT 1",
                (now, now)).fetchone()
            if not row:
                self.conn.execute("COMMIT")
                return None
            token = row["token"] + 1
            status = "STOPPING" if row["status"] == "STOPPING" else "RUNNING"
            self.conn.execute("UPDATE task SET status=?,stage=?,token=?,lease_owner=?,lease_until=?,"
                              "version=version+1,updated_at=? WHERE id=?",
                              (status, "running" if status == "RUNNING" else "stopping", token,
                               self.owner, now + LEASE_SECONDS, now, row["id"]))
            _event(self.conn, row["id"], row["attempt"], "claim", f"owner={self.owner} token={token}", now)
            self.conn.execute("COMMIT")
            return row["id"], token
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def _check(self, task_id, token):
        """在写事务内调用：令牌不匹配或租约被他人接管即拒绝。"""
        row = self.conn.execute("SELECT token,lease_owner,status FROM task WHERE id=?", (task_id,)).fetchone()
        if not row or row["token"] != token or row["lease_owner"] != self.owner:
            raise StaleToken(task_id)
        return row["status"]

    # ---------------- 执行 ----------------
    def run_task(self, task_id, token, *, stop_after_batches=None, fail_before_commit=None,
                 fail_after_commit=None):
        """执行一个已领取的任务。返回最终状态。

        两个 fail_* 钩子只用于故障注入测试：在指定批次提交前/提交后、回执写入前抛出异常。
        """
        task = self.get(task_id)
        try:
            manifest = load_manifest(task["manifest_path"])
            if manifest.fingerprint != task["manifest_hash"]:
                raise SourceError("SOURCE_CONTRACT_MISMATCH", "清单在创建后被修改")
        except SourceError as exc:
            return self._settle_error(task_id, token, exc)
        counts, batches_done = task["counts"], 0
        ctx = Ctx(task_id, manifest, task["rule_version"])
        try:
            self._set_stage(task_id, token, "fetching")
            iterator = iter_rows(manifest, skip=task["checkpoint"])
            while True:
                batch = []
                for item in iterator:
                    batch.append(item)
                    if len(batch) >= task["batch_size"]:
                        break
                if not batch:
                    break
                if self._commit_batch(task, token, ctx, batch, counts, fail_before_commit, fail_after_commit):
                    batches_done += 1
                status = self.conn.execute("SELECT status FROM task WHERE id=?", (task_id,)).fetchone()["status"]
                if status == "STOPPING":
                    return self._finish_stop(task_id, token)
                if stop_after_batches is not None and batches_done >= stop_after_batches:
                    self.conn.execute("UPDATE task SET lease_until=0 WHERE id=? AND token=?", (task_id, token))
                    return "RUNNING"          # 仅测试：模拟进程在批次边界中断，不释放状态
                if not self._renew(task_id, token):
                    raise StaleToken(task_id)
            return self._publish(task_id, token, counts, manifest)
        except StaleToken:
            return "STALE"
        except SourceError as exc:
            return self._settle_error(task_id, token, exc)

    def _renew(self, task_id, token):
        now = self.clock()
        cur = self.conn.execute("UPDATE task SET lease_until=? WHERE id=? AND token=? AND lease_owner=?",
                                (now + LEASE_SECONDS, task_id, token, self.owner))
        return cur.rowcount == 1

    def _set_stage(self, task_id, token, stage):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._check(task_id, token)
            self.conn.execute("UPDATE task SET stage=?,updated_at=? WHERE id=?", (stage, self.clock(), task_id))
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def _commit_batch(self, task, token, ctx, batch, counts, fail_before, fail_after):
        """一个批次一个事务：处理行、写检查点、账目和回执同时提交，失败整批回滚。

        返回 True 表示本次真正提交；已有回执（提交后回执返回前崩溃再接管）则直接返回原回执，账目不重复。
        """
        task_id = task["id"]
        row = self.conn.execute("SELECT checkpoint,batch_no,counts FROM task WHERE id=?", (task_id,)).fetchone()
        batch_no = row["batch_no"] + 1
        receipt = self.conn.execute("SELECT receipt FROM batch_receipt WHERE task_id=? AND batch_no=?",
                                    (task_id, batch_no)).fetchone()
        if receipt:                                  # 已提交的批次：不重复计账
            stored = json.loads(receipt["receipt"])
            self.conn.execute("UPDATE task SET checkpoint=?,batch_no=?,counts=? WHERE id=? AND token=?",
                              (stored["checkpoint"], batch_no, dumps(stored["counts"]), task_id, token))
            counts.clear(); counts.update(stored["counts"])
            return False
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._check(task_id, token)
            local = _zero()
            for index, source, local_no, raw in batch:
                process_row(self.conn, ctx, source, local_no, raw, local)
            if fail_before is not None and batch_no == fail_before:
                raise RuntimeError("injected: before commit")
            merged = {k: counts[k] + local[k] for k in COUNT_KEYS}
            errors = ledger_errors(merged)
            if errors:
                raise RuntimeError("账目不平衡：" + "; ".join(errors))
            checkpoint = batch[-1][0]
            self.conn.execute("UPDATE task SET checkpoint=?,batch_no=?,counts=?,updated_at=? WHERE id=?",
                              (checkpoint, batch_no, dumps(merged), self.clock(), task_id))
            self.conn.execute("INSERT INTO batch_receipt (task_id,batch_no,receipt) VALUES (?,?,?)",
                              (task_id, batch_no, dumps({"checkpoint": checkpoint, "counts": merged})))
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise
        counts.clear(); counts.update(merged)
        if fail_after is not None and batch_no == fail_after:
            raise RuntimeError("injected: after commit")
        return True

    def _finish_stop(self, task_id, token):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._check(task_id, token)
            self.conn.execute("UPDATE task SET status='STOPPED',stage='stopped',lease_owner=NULL,lease_until=NULL,"
                              "version=version+1,updated_at=? WHERE id=?", (self.clock(), task_id))
            _event(self.conn, task_id, 1, "stopped", "safe boundary", self.clock())
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise
        return "STOPPED"

    def _settle_error(self, task_id, token, exc):
        """可重试 → RETRY_WAIT（Retry-After 优先，否则指数退避加抖动，最多 4 次）；其余 FAILED。"""
        now = self.clock()
        task = self.get(task_id)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._check(task_id, token)
            if exc.retryable and task["auto_retries"] < MAX_AUTO_RETRIES:
                delay = exc.retry_after if exc.retry_after is not None else \
                    BACKOFF[task["auto_retries"]] * (1 + self.rng.random() * 0.25)
                self.conn.execute("UPDATE task SET status='RETRY_WAIT',stage='waiting',auto_retries=auto_retries+1,"
                                  "next_attempt_at=?,lease_owner=NULL,lease_until=NULL,error_code=?,error_message=?,"
                                  "version=version+1,updated_at=? WHERE id=?",
                                  (now + delay, exc.code, str(exc), now, task_id))
                _event(self.conn, task_id, task["attempt"], "retry_wait", exc.code, now)
                result = "RETRY_WAIT"
            else:
                self.conn.execute("UPDATE task SET status='FAILED',stage='failed',lease_owner=NULL,lease_until=NULL,"
                                  "error_code=?,error_message=?,version=version+1,updated_at=? WHERE id=?",
                                  (exc.code, str(exc), now, task_id))
                _event(self.conn, task_id, task["attempt"], "failed", exc.code, now)
                result = "FAILED"
            self.conn.execute("COMMIT")
            return result
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    # ---------------- 发布：候选版本核对后才切换 ----------------
    def watermarks(self):
        """各来源成功水位（SPEC-M7-INGEST §5）：只在发布成功后于发布事务内推进。"""
        return {r["source"]: dict(r) for r in self.conn.execute(
            "SELECT source,watermark,task_id,version_id,updated_at FROM watermark ORDER BY source")}

    def _advance_watermarks(self, manifest, task_id, version_id, now):
        """在发布事务内推进各来源水位到本次清单声明的来源上界（acquired_at），只前进不后退。

        文件来源没有可靠更新时间，清单是受控的冻结输入，故水位表示"已成功发布的来源上界"；
        批次检查点不是水位（见 SPEC-M7-INGEST §5）。
        """
        for source in manifest.sources:
            row = self.conn.execute("SELECT watermark FROM watermark WHERE source=?", (source.id,)).fetchone()
            if row is not None and source.acquired_at < row["watermark"]:
                continue
            self.conn.execute(
                "INSERT INTO watermark (source,watermark,task_id,version_id,updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(source) DO UPDATE SET watermark=excluded.watermark,task_id=excluded.task_id,"
                "version_id=excluded.version_id,updated_at=excluded.updated_at",
                (source.id, source.acquired_at, task_id, version_id, now))

    def _publish(self, task_id, token, counts, manifest=None):
        """入库后对账：快照与权威成果集合一致才切换 active 版本；失败保持旧版本。

        stop 与发布并发时只有一个赢家：发布事务内重读状态，STOPPING 则放弃发布并转 STOPPED。
        版本切换、outbox 与来源成功水位在同一事务内提交（SPEC-M7-INGEST §5，AC07-22）。
        """
        self._set_stage(task_id, token, "publishing")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            status = self._check(task_id, token)
            if status == "STOPPING":
                self.conn.execute("ROLLBACK")
                return self._finish_stop(task_id, token)
            totals = self.conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(CASE WHEN simulated=0 THEN 1 ELSE 0 END),0) AS real "
                "FROM work WHERE active=1").fetchone()
            total, real = totals["total"], totals["real"]
            now = self.clock()
            scope_hash = self.conn.execute("SELECT scope_hash FROM task WHERE id=?", (task_id,)).fetchone()["scope_hash"]
            seq_row = self.conn.execute(
                "SELECT COALESCE(MAX(publish_seq),0)+1 AS next FROM data_version "
                "WHERE group_code=? AND scope_hash=?", (self.group, scope_hash)).fetchone()
            publish_seq = seq_row["next"]
            snapshot_hash = self._snapshot_hash()
            version_code = f"{self.group}-{scope_hash[:8]}-{publish_seq:04d}-{snapshot_hash[:12]}"
            task_row = self.conn.execute("SELECT manifest_hash,rule_version FROM task WHERE id=?",
                                         (task_id,)).fetchone()
            cur = self.conn.execute(
                "INSERT INTO data_version (task_id,status,canonical_real,canonical_simulated,created_at,"
                "code,group_code,scope_hash,publish_seq,input_hash,rule_version,snapshot_hash) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, "candidate", real, total - real, now, version_code, self.group, scope_hash,
                 publish_seq, task_row["manifest_hash"], task_row["rule_version"], snapshot_hash))
            version_id = cur.lastrowid
            cursor = self.conn.execute("SELECT work_id,simulated,fields,public_fields FROM work WHERE active=1 "
                                       "ORDER BY work_id")
            while True:
                chunk = cursor.fetchmany(SNAPSHOT_CHUNK)
                if not chunk:
                    break
                self.conn.executemany(
                    "INSERT INTO snapshot (version_id,work_id,public) VALUES (?,?,?)",
                    [(version_id, w["work_id"], _snapshot_public(w)) for w in chunk])
            snap = self.conn.execute("SELECT COUNT(*) c FROM snapshot WHERE version_id=?", (version_id,)).fetchone()["c"]
            if snap != total:
                raise SourceError("PUBLISH_RECONCILE_FAILED", "候选快照与权威成果数量不一致")
            self.conn.execute("UPDATE data_version SET status='superseded' WHERE status='active'")
            self.conn.execute("UPDATE data_version SET status='active' WHERE id=?", (version_id,))
            cursor = self.conn.execute("SELECT work_id FROM work WHERE active=1 ORDER BY work_id")
            while True:
                chunk = cursor.fetchmany(SNAPSHOT_CHUNK)
                if not chunk:
                    break
                self.conn.executemany(
                    "INSERT INTO outbox (version_id,work_id,op,epoch) VALUES (?,?,?,?)",
                    [(version_id, w["work_id"], "upsert", version_id) for w in chunk])
            if manifest is not None:
                self._advance_watermarks(manifest, task_id, version_id, now)
            self.conn.execute("UPDATE task SET status='SUCCEEDED',stage='published',data_version=?,"
                              "data_version_code=?,lease_owner=NULL,lease_until=NULL,version=version+1,"
                              "updated_at=? WHERE id=?",
                              (version_id, version_code, now, task_id))
            _event(self.conn, task_id, 1, "succeeded", f"data_version={version_code}", now)
            self.conn.execute("COMMIT")
            return "SUCCEEDED"
        except SourceError as exc:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            return self._settle_error(task_id, token, exc)
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def _snapshot_hash(self):
        """与 digest([(work_id, public_json), ...]) 逐字节等价，分块流式读取，不把全量成果放进内存。"""
        h = hashlib.sha256()
        h.update(b"[")
        cursor = self.conn.execute("SELECT work_id,simulated,fields,public_fields FROM work WHERE active=1 "
                                   "ORDER BY work_id")
        first = True
        while True:
            chunk = cursor.fetchmany(SNAPSHOT_CHUNK)
            if not chunk:
                break
            for w in chunk:
                if not first:
                    h.update(b",")
                first = False
                h.update(b"[")
                h.update(json_text(w["work_id"]).encode("utf-8"))
                h.update(b",")
                h.update(json_text(_snapshot_public(w)).encode("utf-8"))
                h.update(b"]")
        h.update(b"]")
        return h.hexdigest()

    def work_once(self, **kwargs):
        claimed = self.claim()
        return None if claimed is None else self.run_task(*claimed, **kwargs)
