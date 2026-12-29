"""SPEC-M7-RESOLVE §3：管理员合并、撤销合并（重定向）与拆分（人工复核裁决，离线操作）。

自动管线只做保守合并（共享强键且无冲突）；冲突如何裁决由人工复核决定，本模块记录裁决：
- ``merge_works``：把被合并成果的观测与强标识迁到存续成果，登记旧 ID → 存续 ID 重定向，写合并日志；
- ``undo_merge``：按合并日志把观测与强标识迁回，恢复旧成果并停用重定向；
- ``split_work``：把管理员指定的观测分到新分配的成果 ID，只迁移属于这些观测的强标识；
- ``redirect_target``：沿有效重定向解析旧 ID 当前指向的成果。

不变量（与 SPEC-M7-RESOLVE §2.1 一致）：非 ``src:`` 命名空间下同一成果至多一个强标识值；
一个 ``(ns, value)`` 只登记到一个成果；有效观测的强标识登记在其所属成果上。
操作在单个事务内完成，校验失败整体回滚；既有观测、复核记录与日志保留不删除。
"""
import json
import time

from .pipeline import _alloc_work_id, rebuild_work
from .store import dumps


class GovernanceError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _now(now):
    return time.time() if now is None else now


def _check_audit(operator, reason):
    if not (isinstance(operator, str) and operator.strip()) or not (isinstance(reason, str) and reason.strip()):
        raise GovernanceError("AUDIT_REQUIRED", "操作人与原因均不能为空")


def _work(conn, work_id):
    row = conn.execute("SELECT work_id, work_type, active FROM work WHERE work_id=?", (work_id,)).fetchone()
    if not row:
        raise GovernanceError("NOT_FOUND", f"成果 {work_id} 不存在")
    return row


def _non_src_ids(conn, work_id):
    out = {}
    for row in conn.execute("SELECT ns, value FROM id_registry WHERE work_id=? ORDER BY ns, value", (work_id,)):
        if not row["ns"].startswith("src:"):
            out.setdefault(row["ns"], set()).add(row["value"])
    return out


def _invariant_errors(conn, work_ids):
    """检查成果的强标识不变量；返回错误列表（空表示满足）。"""
    errors = []
    for wid in work_ids:
        for ns, values in _non_src_ids(conn, wid).items():
            if len(values) > 1:
                errors.append(f"{wid} 在命名空间 {ns} 有多个值 {sorted(values)}")
        for obs in conn.execute("SELECT source, source_record_id, payload FROM observation "
                                "WHERE work_id=? AND disposition='valid'", (wid,)):
            for ns, value in json.loads(obs["payload"]).get("strong", {}).items():
                row = conn.execute("SELECT work_id FROM id_registry WHERE ns=? AND value=?",
                                   (ns, value)).fetchone()
                if not row or row["work_id"] != wid:
                    errors.append(f"{obs['source']}#{obs['source_record_id']} 的强标识 {ns} 未登记到 {wid}")
    return errors


def _observations(conn, work_id):
    return sorted([r["source"], r["source_record_id"]] for r in conn.execute(
        "SELECT source, source_record_id FROM observation WHERE work_id=?", (work_id,)))


def _ids_of(conn, work_id):
    return sorted([r["ns"], r["value"]] for r in conn.execute(
        "SELECT ns, value FROM id_registry WHERE work_id=?", (work_id,)))


def _atomic(conn, fn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = fn()
        conn.execute("COMMIT")
        return result
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def merge_works(conn, survivor_id, merged_id, operator, reason, *, now=None):
    """管理员合并两个同类型成果：保留存续 ID，旧 ID 重定向到存续 ID。返回合并日志 id。"""
    _check_audit(operator, reason)
    if survivor_id == merged_id:
        raise GovernanceError("SAME_WORK", "存续成果与被合并成果不能相同")

    def run():
        survivor, merged = _work(conn, survivor_id), _work(conn, merged_id)
        if survivor["work_type"] != merged["work_type"]:
            raise GovernanceError("TYPE_MISMATCH", "不同类型成果不能合并")
        left, right = _non_src_ids(conn, survivor_id), _non_src_ids(conn, merged_id)
        conflicts = sorted(ns for ns in left.keys() & right.keys() if left[ns] != right[ns])
        if conflicts:
            raise GovernanceError("STRONG_ID_CONFLICT", "同一命名空间存在互斥强标识: " + ", ".join(conflicts))
        moved_obs, moved_ids = _observations(conn, merged_id), _ids_of(conn, merged_id)
        conn.execute("UPDATE observation SET work_id=? WHERE work_id=?", (survivor_id, merged_id))
        conn.execute("UPDATE id_registry SET work_id=? WHERE work_id=?", (survivor_id, merged_id))
        errors = _invariant_errors(conn, (survivor_id,))
        if errors:
            raise GovernanceError("INVARIANT_VIOLATION", "; ".join(errors))
        at = _now(now)
        cur = conn.execute(
            "INSERT INTO work_merge_log (survivor_id,merged_id,moved_observations,moved_ids,operator,reason,"
            "created_at) VALUES (?,?,?,?,?,?,?)",
            (survivor_id, merged_id, dumps(moved_obs), dumps(moved_ids), operator, reason, at))
        conn.execute(
            "INSERT INTO work_redirect (old_id,new_id,operator,reason,created_at,active) VALUES (?,?,?,?,?,1) "
            "ON CONFLICT(old_id) DO UPDATE SET new_id=excluded.new_id,operator=excluded.operator,"
            "reason=excluded.reason,created_at=excluded.created_at,active=1",
            (merged_id, survivor_id, operator, reason, at))
        rebuild_work(conn, merged_id, "manual")      # 观测已迁走 → active=0
        rebuild_work(conn, survivor_id, "manual")
        return cur.lastrowid

    return _atomic(conn, run)


def undo_merge(conn, merge_id, operator, reason, *, now=None):
    """撤销一次管理员合并：观测与强标识迁回原成果，停用重定向，写撤销审计。"""
    _check_audit(operator, reason)

    def run():
        log = conn.execute("SELECT * FROM work_merge_log WHERE id=?", (merge_id,)).fetchone()
        if not log:
            raise GovernanceError("NOT_FOUND", "合并日志不存在")
        if log["undone_at"] is not None:
            raise GovernanceError("ALREADY_UNDONE", "该合并已撤销")
        survivor_id, merged_id = log["survivor_id"], log["merged_id"]
        _work(conn, survivor_id)
        _work(conn, merged_id)
        for source, rid in json.loads(log["moved_observations"]):
            conn.execute("UPDATE observation SET work_id=? WHERE source=? AND source_record_id=? AND work_id=?",
                         (merged_id, source, rid, survivor_id))
        for ns, value in json.loads(log["moved_ids"]):
            conn.execute("UPDATE id_registry SET work_id=? WHERE ns=? AND value=? AND work_id=?",
                         (merged_id, ns, value, survivor_id))
        errors = _invariant_errors(conn, (survivor_id, merged_id))
        if errors:
            raise GovernanceError("STATE_CHANGED", "撤销会破坏强标识归属（合并后又有记录依赖被迁走的 ID）: "
                                  + "; ".join(errors))
        conn.execute("UPDATE work_merge_log SET undone_at=?, undone_by=?, undo_reason=? WHERE id=?",
                     (_now(now), operator, reason, merge_id))
        conn.execute("UPDATE work_redirect SET active=0 WHERE old_id=? AND new_id=?", (merged_id, survivor_id))
        rebuild_work(conn, merged_id, "manual")
        rebuild_work(conn, survivor_id, "manual")

    _atomic(conn, run)


def split_work(conn, work_id, records, operator, reason, *, now=None):
    """管理员拆分：把 ``records``（(source, source_record_id) 序列）分到新分配的成果 ID。

    被拆分记录与保留记录共享非 src: 强标识时拒绝（共享强标识的合并由自动管线判定，不能人工拆散）。
    返回新成果 ID。
    """
    _check_audit(operator, reason)
    pairs = sorted({(str(source), str(rid)) for source, rid in records})
    if not pairs:
        raise GovernanceError("RECORD_NOT_IN_WORK", "拆分记录列表不能为空")

    def run():
        _work(conn, work_id)
        moved_strong = set()
        for source, rid in pairs:
            row = conn.execute("SELECT payload FROM observation WHERE source=? AND source_record_id=? "
                               "AND work_id=? AND disposition='valid' AND withdrawn=0",
                               (source, rid, work_id)).fetchone()
            if not row:
                raise GovernanceError("RECORD_NOT_IN_WORK", f"{source}#{rid} 不是该成果的有效观测")
            moved_strong.update(json.loads(row["payload"]).get("strong", {}).items())
        remaining_strong = set()
        for row in conn.execute("SELECT source, source_record_id, payload FROM observation "
                                "WHERE work_id=? AND disposition='valid' AND withdrawn=0", (work_id,)):
            if (row["source"], row["source_record_id"]) in pairs:
                continue
            remaining_strong.update((ns, value) for ns, value in
                                    json.loads(row["payload"]).get("strong", {}).items()
                                    if not ns.startswith("src:"))
        shared = sorted(k for k in moved_strong if not k[0].startswith("src:") and k in remaining_strong)
        if shared:
            raise GovernanceError("SHARED_STRONG_ID", "被拆分记录与保留记录共享强标识，不能拆分: "
                                  + ", ".join(f"{ns}={value}" for ns, value in shared))
        moved_ids = []
        for ns, value in sorted(moved_strong):
            row = conn.execute("SELECT work_id FROM id_registry WHERE ns=? AND value=?", (ns, value)).fetchone()
            if row is None or row["work_id"] != work_id:
                raise GovernanceError("STATE_CHANGED", f"强标识 {ns} 未登记在该成果")
            moved_ids.append([ns, value])
        new_id = _alloc_work_id(conn)
        for ns, value in moved_ids:
            conn.execute("UPDATE id_registry SET work_id=? WHERE ns=? AND value=?", (new_id, ns, value))
        for source, rid in pairs:
            conn.execute("UPDATE observation SET work_id=? WHERE source=? AND source_record_id=?",
                         (new_id, source, rid))
        errors = _invariant_errors(conn, (work_id, new_id))
        if errors:
            raise GovernanceError("INVARIANT_VIOLATION", "; ".join(errors))
        conn.execute(
            "INSERT INTO work_split_log (source_work_id,new_work_id,moved_observations,moved_ids,operator,reason,"
            "created_at) VALUES (?,?,?,?,?,?,?)",
            (work_id, new_id, dumps([list(p) for p in pairs]), dumps(moved_ids), operator, reason, _now(now)))
        rebuild_work(conn, work_id, "manual")
        rebuild_work(conn, new_id, "manual")
        return new_id

    return _atomic(conn, run)


def redirect_target(conn, work_id):
    """沿有效重定向解析成果 ID；无重定向时返回原 ID。"""
    seen, current = set(), work_id
    while True:
        if current in seen:
            raise GovernanceError("REDIRECT_CYCLE", "成果重定向成环")
        seen.add(current)
        row = conn.execute("SELECT new_id FROM work_redirect WHERE old_id=? AND active=1", (current,)).fetchone()
        if not row:
            return current
        current = row["new_id"]
