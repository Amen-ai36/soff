"""水位驱动的增量抓取窗口（SPEC-M7-INGEST §5.2）。

抓取器用上一成功水位 W（ETL watermark 表或 --since）和本次固定上界 U 计算窗口
[W - overlap, U]，过滤条件按 UTC 日期下发；清单 acquired_at = U，发布成功后成为新水位。
窗口在首次启动时写入 fetch_state.json 的 window 字段，续抓时复用。
"""
import json
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .sources import SourceError

STAMP = "%Y-%m-%dT%H:%M:%SZ"
_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
DEFAULT_OVERLAP_DAYS = 7


def parse_utc(value, what="时间"):
    """解析 UTC 秒级时间 YYYY-MM-DDTHH:MM:SSZ；不接受其他格式或时区偏移。"""
    if not isinstance(value, str) or not _STAMP_RE.fullmatch(value.strip()):
        raise SourceError("INCREMENTAL_WINDOW_INVALID", f"{what} 必须是 UTC 时间 YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(value.strip(), STAMP).replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SourceError("INCREMENTAL_WINDOW_INVALID", f"{what} 不是合法 UTC 时间") from exc


def format_utc(moment):
    return moment.astimezone(timezone.utc).strftime(STAMP)


def read_watermark(db_path, source_id):
    """只读读取 ETL 水位表；库不存在、无表或没有该来源水位时返回 None 或报错。

    库不存在/不可读报 INCREMENTAL_WATERMARK_MISSING（调用方据此提示先做全量抓取并发布）；
    没有该来源记录返回 None。
    """
    path = Path(db_path)
    if not path.is_file():
        raise SourceError("INCREMENTAL_WATERMARK_MISSING", f"水位库不存在：{path.name}")
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            row = conn.execute("SELECT watermark FROM watermark WHERE source=?", (source_id,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise SourceError("INCREMENTAL_WATERMARK_MISSING", f"无法读取水位库：{exc.__class__.__name__}") from exc
    return row[0] if row else None


def build_window(watermark, *, overlap_days=DEFAULT_OVERLAP_DAYS, until=None, now=None):
    """由上一水位 W、重叠天数与上界 U 生成增量窗口。"""
    if type(overlap_days) is not int or overlap_days < 0:
        raise SourceError("INCREMENTAL_WINDOW_INVALID", "overlap-days 必须是非负整数")
    start = parse_utc(watermark, "上一水位")
    if until is not None:
        end = parse_utc(until, "增量上界")
    else:
        moment = int(now if now is not None else time.time())
        end = datetime.fromtimestamp(moment, timezone.utc)
    if end <= start:
        raise SourceError("INCREMENTAL_WINDOW_INVALID", "增量上界必须晚于上一水位")
    return {"mode": "incremental", "watermark": format_utc(start),
            "since": (start - timedelta(days=overlap_days)).date().isoformat(),
            "until": end.date().isoformat(), "until_at": format_utc(end),
            "overlap_days": overlap_days}


def window_from_state(state):
    """取进度文件里已确定的窗口；没有则返回 None，损坏报 FETCH_STATE_CORRUPT。"""
    if not isinstance(state, dict) or "window" not in state:
        return None
    window = state["window"]
    if (not isinstance(window, dict) or window.get("mode") != "incremental"
            or not all(isinstance(window.get(k), str) for k in ("watermark", "since", "until", "until_at"))
            or type(window.get("overlap_days")) is not int):
        raise SourceError("FETCH_STATE_CORRUPT", "进度文件里的增量窗口损坏，删除输出目录后重新抓取")
    return window


def resolve_window(state_path, *, since=None, db=None, source_id=None, overlap_days=DEFAULT_OVERLAP_DAYS,
                   until=None, now=None):
    """返回 (window, resumed)。

    - 进度文件已有 window：续抓，直接复用（--since/--until 与已存窗口不一致则拒绝）。
    - 否则：W 取 --since，其次从 --db 的 watermark 表读取；U 取 --until，否则当前时间。
    """
    path = Path(state_path)
    state = None
    if path.exists():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = None  # 损坏交给抓取器的 _load_state 报 FETCH_STATE_CORRUPT
    existing = window_from_state(state) if isinstance(state, dict) else None
    if existing is not None:
        if since is not None and format_utc(parse_utc(since, "--since")) != existing["watermark"]:
            raise SourceError("FETCH_STATE_MISMATCH", "增量起点与进度文件不同，不能续抓；换一个输出目录")
        if until is not None and format_utc(parse_utc(until, "增量上界")) != existing["until_at"]:
            raise SourceError("FETCH_STATE_MISMATCH", "增量上界与进度文件不同，不能续抓；换一个输出目录")
        return existing, True
    if since is not None:
        start = format_utc(parse_utc(since, "--since"))
    elif db is not None:
        start = read_watermark(db, source_id)
        if start is None:
            raise SourceError("INCREMENTAL_WATERMARK_MISSING",
                              f"水位库中没有来源 {source_id} 的成功水位，先完成一次全量抓取并发布")
        start = format_utc(parse_utc(start, "水位"))
    else:
        raise SourceError("INCREMENTAL_WATERMARK_MISSING", "增量抓取需要 --since 或 --db（读取 ETL 水位）")
    return build_window(start, overlap_days=overlap_days, until=until, now=now), False
