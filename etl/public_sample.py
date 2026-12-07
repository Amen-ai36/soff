"""Request a bounded JSON response and freeze selected metadata for ETL."""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .sources import SourceError, json_text


MAX_BYTES = 1024 * 1024


def request_body(endpoint, params, source_name, content_types):
    url = endpoint + "?" + urlencode(params) if params else endpoint
    request = Request(url, headers={
        "Accept": ", ".join(content_types),
        "User-Agent": "soff-course-etl/1.0 (bounded public metadata export)",
    })
    try:
        with urlopen(request, timeout=15) as response:
            if response.status != 200 or response.headers.get_content_type() not in content_types:
                raise SourceError("SOURCE_CONTRACT_MISMATCH", f"{source_name} 未返回预期的 HTTP 200 响应")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise SourceError("SOURCE_CONTRACT_MISMATCH", f"{source_name} 响应超过 1 MiB")
    except HTTPError as exc:
        try:
            if exc.code == 429:
                delay = exc.headers.get("Retry-After", "").strip()
                detail = f"，至少等待 {delay} 秒后重试" if re.fullmatch(r"[0-9]{1,8}", delay) else ""
                raise SourceError("SOURCE_RATE_LIMITED", f"{source_name} 已限流{detail}") from exc
            if exc.code in (401, 403):
                raise SourceError("SOURCE_AUTH_REQUIRED", f"{source_name} 拒绝访问（HTTP {exc.code}）") from exc
            raise SourceError("SOURCE_READ_ERROR", f"{source_name} 请求失败（HTTP {exc.code}）") from exc
        finally:
            exc.close()
    except (URLError, TimeoutError) as exc:
        raise SourceError("SOURCE_READ_ERROR", f"{source_name} 请求超时或连接失败", retryable=True) from exc
    return body


def request_json(endpoint, params, source_name, content_type="application/json"):
    body = request_body(endpoint, params, source_name, (content_type,))
    try:
        return json.loads(body)
    except (UnicodeError, ValueError) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", f"{source_name} 返回的 JSON 无法解析") from exc


def check_sample(output, scope, version, limit, max_rows):
    if not re.fullmatch(r"[\w.-]{1,80}", scope) or version < 1 or not 1 <= limit <= max_rows:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", f"范围、版本或条数无效，条数必须在 1～{max_rows} 之间")
    if output.exists():
        raise FileExistsError("请指定尚不存在的输出目录")


def write_sample(output, scope, version, rows, *, source, params, license_url):
    data = "".join(json_text(row) + "\n" for row in rows).encode("utf-8")
    manifest = {
        "scope": scope, "version": version,
        "retrieval": {"endpoint": source["url"], "parameters": params, "license_url": license_url,
                      "retrieved_at": datetime.now(timezone.utc).isoformat()},
        "sources": [{**source, "path": "works.jsonl", "format": "jsonl",
                     "sha256": hashlib.sha256(data).hexdigest(), "is_simulated": False}],
    }
    output.mkdir()
    (output / "works.jsonl").write_bytes(data)
    manifest_path = output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {"manifest": str(manifest_path), "records": len(rows), "approved": source["approved"]}


def sample_main(description, scope, freeze):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("output", type=Path, help="New directory for the frozen page and manifest")
    parser.add_argument("--scope", default=scope)
    parser.add_argument("--version", type=int, default=1)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--approve-display", action="store_true", help="Approve this field set for local display")
    args = parser.parse_args()
    try:
        result = freeze(args.output, args.scope, args.version, args.limit, args.approve_display)
    except SourceError as exc:
        print(f"{exc.code} {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0
