"""在线来源的响应分类与游标翻页（SPEC-M7-INGEST §2.4、设计稿 01 B-C02/B-C03）。

只含与具体来源无关的协议处理：不联网，取数函数由调用方注入，所以可以用模拟响应完整测试。
**没有**任何具体来源（OpenAlex、DBLP 等）的字段映射、认证和限速配置，那需要真实 API 文档与密钥。
"""
import json
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from .sources import SourceError

MAX_PAGES = 10_000
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


def parse_retry_after(value, now=None):
    """Retry-After 有两种合法形式：非负整数秒，或 HTTP 日期。返回剩余秒数（>=0），无法解析返回 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(int(value))
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    current = now if now is not None else datetime.now(timezone.utc).timestamp()
    return max(0.0, moment.timestamp() - current)


def classify_response(status, headers, body, now=None):
    """把一次 HTTP 响应归类。成功返回解析后的 JSON；失败抛 SourceError（带 retryable / retry_after）。

    重点是 200 的假成功：来源或中间网关返回 HTML 挑战页、登录页、非 JSON 内容时，不能当作数据，
    也不应重试（重试只会再次得到挑战页），按契约不匹配处理。
    """
    lowered = {str(k).lower(): v for k, v in (headers or {}).items()}
    if status in RETRYABLE_STATUS:
        raise SourceError(f"HTTP_{status}", f"来源返回 {status}", retryable=True,
                          retry_after=parse_retry_after(lowered.get("retry-after"), now))
    if status in (401, 403):
        raise SourceError("SOURCE_AUTH_OR_POLICY", f"来源拒绝访问（{status}），需人工检查授权")
    if not 200 <= status < 300:
        raise SourceError(f"HTTP_{status}", f"来源返回不可处理的状态 {status}")
    content_type = str(lowered.get("content-type", "")).split(";")[0].strip().lower()
    text = body.decode("utf-8", errors="replace") if isinstance(body, (bytes, bytearray)) else str(body or "")
    if content_type and "json" not in content_type:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", f"期望 JSON，收到 {content_type}（可能是挑战页或登录页）")
    if text.lstrip()[:1] == "<":
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "响应内容像 HTML，疑似挑战页")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "响应不是合法 JSON") from exc


def paginate(fetch, *, first_cursor="*", next_cursor=lambda page: page.get("next_cursor"),
             items=lambda page: page.get("items", []), max_pages=MAX_PAGES, now=None):
    """游标翻页。``fetch(cursor)`` 返回 ``(status, headers, body)``。

    来源重复返回已见过的游标会无限循环：检测到即以 ``SOURCE_CURSOR_LOOP`` 失败（不重试），
    并设页数上限兜底。游标 ``None`` 或空串表示结束。
    """
    seen, cursor = set(), first_cursor
    for _ in range(max_pages):
        if cursor in seen:
            raise SourceError("SOURCE_CURSOR_LOOP", f"来源重复返回游标 {cursor!r}，已停止以避免死循环")
        seen.add(cursor)
        status, headers, body = fetch(cursor)
        page = classify_response(status, headers, body, now)
        if not isinstance(page, dict):
            raise SourceError("SOURCE_CONTRACT_MISMATCH", "分页响应不是 JSON 对象")
        yield from items(page)
        cursor = next_cursor(page)
        if cursor in (None, ""):
            return
    raise SourceError("SOURCE_PAGE_LIMIT", f"超过 {max_pages} 页仍未结束，已停止")
