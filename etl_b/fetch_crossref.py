"""从 Crossref 公开 REST API（元数据 CC0 1.0）抓取期刊论文，写成冻结 JSONL 和来源清单，供 etl_b 入库。

用法：python -B -m etl_b.fetch_crossref --out <目录> --count 1000000 --mailto <邮箱>
- 无需 API key；Crossref 游标翻页对匿名请求开放。mailto 进入 polite pool，必填且不写入进度文件、清单或日志。
- 复用 online.classify_response：429/5xx 带 Retry-After 退避，挑战页会报错。
- 断点续抓：每抓完一页就落盘并原子保存进度（fetch_state.json）。中途失败后重跑同一条命令即可接着抓。
- 两种模式：
  * 默认（单游标）：一个时间过滤条件 + 一个游标翻页。实测返回顺序集中在最早年份（2015 占 97.7%），年份代表性差。
  * ``--balanced``：按年份分桶，各桶独立的游标与配额（count 均分，向上取整到整页），年份分布均衡。推荐用于正式采集。
- 按整页写入，所以实际条数是 --count 向上取整到每页 1000 条的倍数（count=1000000 时正好 1000000）。
- 请求带 Accept-Encoding: gzip，响应按 Content-Encoding 解压；页 1000 条/页。
- 输出 papers.jsonl + manifest.json（含 SHA-256）。manifest 的 approved 默认 False，需人工确认许可后用 --approve。
- 增量模式（--incremental，或提供 --since / --db）：按上一成功水位 W 与重叠天数取 [W-overlap, U]，过滤条件用 deposit-date，U 写入清单 acquired_at（见 SPEC-M7-INGEST §5.2）。
"""
import argparse
import gzip
import hashlib
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import incremental as inc
from .online import MAX_PAGES, classify_response
from .sources import SourceError

API = "https://api.crossref.org/works"
SELECT = "DOI,title,author,issued,is-referenced-by-count,container-title,type"
PER_PAGE = 1000
# 2026-12-25 实测：rows=200 每页约 13~15 秒（100 万条约 18 小时），rows=1000 每页约 6~7 秒（约 2 小时）；
# 实测 rows=1000 游标翻页正常、页间无重复。gzip 传输把 1000 条页从约 787 KB 降到约 155 KB。
MAX_RETRIES = 5
MAX_WAIT = 300
RETRYABLE_HTTP = frozenset({"HTTP_404"})
DEFAULT_INTERVAL = 1.0
STATE_NAME = "fetch_state.json"
FIELDS = ["title", "year", "publication_date", "citation_count", "venue", "authors", "doi"]


def check_mailto(mailto):
    """Crossref polite pool 需要真实联系邮箱；未提供时直接拒绝，不发请求、不虚构邮箱。"""
    if not isinstance(mailto, str) or "@" not in mailto.strip() or any(c.isspace() for c in mailto.strip()):
        raise SourceError("SOURCE_AUTH_OR_POLICY", "Crossref 抓取必须提供 --mailto 或 CROSSREF_MAILTO（真实联系邮箱）")
    return mailto.strip()


def build_params(from_year=2015, to_year=2023, mailto=None, rows=PER_PAGE):
    """固定查询参数。mailto 只在最后加入，指纹不含它。"""
    params = {"filter": f"type:journal-article,from-pub-date:{from_year}-01-01,"
                        f"until-pub-date:{to_year}-12-31",
              "rows": rows, "select": SELECT}
    if mailto is not None:
        params["mailto"] = mailto
    return params


def _decode_body(headers, body):
    """按 Content-Encoding 解压 gzip；其他编码原样返回交给 classify_response 判定。"""
    encoding = str({str(k).lower(): v for k, v in (headers or {}).items()}.get("content-encoding", "")).lower()
    if encoding == "gzip" and body:
        try:
            return gzip.decompress(body)
        except OSError as exc:
            raise SourceError("SOURCE_CONTRACT_MISMATCH", "gzip 响应损坏") from exc
    return body


def http_fetch_factory(base_params, pause=DEFAULT_INTERVAL):
    def fetch(cursor):
        time.sleep(pause)
        params = {**base_params, "cursor": cursor}
        url = API + "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": f"academic-etl-course-client/0.1 (mailto:{base_params.get('mailto', '')})",
                   "Accept-Encoding": "gzip"}
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                status, resp_headers, body = resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers or {}), exc.read()
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            raise SourceError("SOURCE_NETWORK", f"网络错误：{exc.__class__.__name__}", retryable=True) from exc
        return status, resp_headers, _decode_body(resp_headers, body)
    return fetch


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) and value.strip() else None


def _first_text(values):
    if isinstance(values, list) and values:
        return _text(values[0])
    return None


def _map_date(date_parts):
    """issued.date-parts -> (year, publication_date)。缺失或类型不符返回 (None, None)。"""
    if not isinstance(date_parts, list) or not date_parts:
        return None, None
    first = date_parts[0]
    if not isinstance(first, list) or not first or type(first[0]) is not int:
        return None, None
    year = first[0]
    if len(first) >= 3 and type(first[1]) is int and type(first[2]) is int:
        return year, f"{year:04d}-{first[1]:02d}-{first[2]:02d}"
    if len(first) >= 2 and type(first[1]) is int:
        return year, f"{year:04d}-{first[1]:02d}"
    return year, f"{year:04d}"


def map_author(a):
    """Crossref author -> B 组作者项；ORCID 放 orcid 字段交给 clean.normalize_orcid 校验。"""
    if not isinstance(a, dict):
        return None
    given, family = _text(a.get("given")) or "", _text(a.get("family")) or ""
    name = _text(" ".join(x for x in (given, family) if x)) or _text(a.get("name"))
    if not name:
        return None
    orcid = a.get("ORCID") if isinstance(a.get("ORCID"), str) and a["ORCID"].strip() else None
    return {"name": name, "orcid": orcid, "institutions": []}


def map_work(w):
    """Crossref work -> 本项目来源行；缺失字段直接省略，由清洗阶段判定。"""
    row = {"id": _text(w.get("DOI")) or ""}
    title = _first_text(w.get("title"))
    if title:
        row["title"] = title
    issued = w.get("issued")
    year, pub_date = _map_date(issued.get("date-parts") if isinstance(issued, dict) else None)
    if year is not None:
        row["year"] = year
    if pub_date:
        row["publication_date"] = pub_date
    citations = w.get("is-referenced-by-count")
    if type(citations) is int and citations >= 0:
        row["citation_count"] = citations
    venue = _first_text(w.get("container-title"))
    if venue:
        row["venue"] = venue
    raw_authors = w.get("author")
    row["authors"] = [a for a in (map_author(x) for x in raw_authors) if a] if isinstance(raw_authors, list) else None
    if row["id"]:
        row["doi"] = row["id"]
    return row


def params_fingerprint(params):
    """过滤条件的指纹，用来拒绝用不同条件续抓同一份进度。mailto 和游标不参与。"""
    stable = {k: v for k, v in params.items() if k not in ("mailto", "cursor")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode("utf-8")).hexdigest()


def _load_state(path):
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or type(state.get("written")) is not int or type(state.get("bytes")) is not int \
                or not isinstance(state.get("fingerprint"), str):
            raise ValueError
        if "buckets" in state:
            if state.get("mode") != "balanced" or not isinstance(state["buckets"], list) or not state["buckets"]:
                raise ValueError
            for bucket in state["buckets"]:
                if (not isinstance(bucket, dict) or type(bucket.get("year")) is not int
                        or not isinstance(bucket.get("cursor"), str)
                        or type(bucket.get("written")) is not int or type(bucket.get("exhausted")) is not bool):
                    raise ValueError
        elif any(k not in state for k in ("cursor", "exhausted")):
            raise ValueError
    except (OSError, ValueError) as exc:
        raise SourceError("FETCH_STATE_CORRUPT", f"进度文件 {path.name} 损坏，删除输出目录后重新抓取") from exc
    return state


def _save_state(path, state):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _get_page(fetch, cursor, sleep):
    for attempt in range(MAX_RETRIES + 1):
        try:
            status, headers, body = fetch(cursor)
            page = classify_response(status, headers, body)
            message = page.get("message") if isinstance(page, dict) else None
            if not isinstance(message, dict) or not isinstance(message.get("items"), list):
                raise SourceError("SOURCE_CONTRACT_MISMATCH", "分页响应缺少 message.items 列表")
            return message
        except SourceError as exc:
            # 2026-12-27 实测：游标翻页中途 Crossref 偶发返回 404，重跑同游标即可继续，
            # 故 HTTP_404 按可重试处理（仍受 MAX_RETRIES 限制，重试耗尽才失败）。
            retryable = exc.retryable or exc.code in RETRYABLE_HTTP
            if not retryable or attempt == MAX_RETRIES:
                raise
            wait = exc.retry_after if exc.retry_after is not None else 2 ** (attempt + 1)
            sleep(min(wait, MAX_WAIT))


def fetch_to_jsonl(fetch, out_dir, *, count, fingerprint, sleep=time.sleep, max_pages=MAX_PAGES, state_extra=None):
    """抓取并写 papers.jsonl，可续抓。返回已写入条数。state_extra 写入新进度文件（如增量窗口 window）。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path, state_path = out / "papers.jsonl", out / STATE_NAME
    state = _load_state(state_path)
    if state is None:
        path.write_bytes(b"")
        state = {"version": 1, "fingerprint": fingerprint, "cursor": "*", "written": 0, "bytes": 0,
                 "exhausted": False, **(state_extra or {})}
        _save_state(state_path, state)
    else:
        if state["fingerprint"] != fingerprint:
            raise SourceError("FETCH_STATE_MISMATCH", "过滤条件与上次不同，不能续抓；换一个输出目录")
        size = path.stat().st_size if path.exists() else -1
        if size < state["bytes"]:
            raise SourceError("FETCH_STATE_CORRUPT", "papers.jsonl 比进度记录短，删除输出目录后重新抓取")
        if size > state["bytes"]:  # 上次在写完数据、保存进度之前中断：丢弃多出的残留
            os.truncate(path, state["bytes"])
    seen = {state["cursor"]}
    pages = 0
    with path.open("ab") as fh:
        while state["written"] < count and not state["exhausted"]:
            if pages >= max_pages:
                raise SourceError("SOURCE_PAGE_LIMIT", f"超过 {max_pages} 页仍未结束，已停止")
            pages += 1
            message = _get_page(fetch, state["cursor"], sleep)
            lines = []
            for work in message["items"]:
                row = map_work(work) if isinstance(work, dict) else {"id": ""}
                if row["id"]:
                    lines.append(json.dumps(row, ensure_ascii=False) + "\n")
            data = "".join(lines).encode("utf-8")
            nxt = message.get("next-cursor")
            if nxt and nxt in seen:
                raise SourceError("SOURCE_CURSOR_LOOP", "来源重复返回已见过的游标，已停止以避免死循环")
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
            state["written"] += len(lines)
            state["bytes"] += len(data)
            if nxt:
                seen.add(nxt)
                state["cursor"] = nxt
            else:
                state["exhausted"] = True
            _save_state(state_path, state)
    return state["written"]


def bucket_plan(from_year, to_year, count, per_page=PER_PAGE):
    """把 count 按年份均分，每份向上取整到 per_page 的倍数。返回 [(year, quota), ...]。

    游标翻页不按日期排序，单一时间过滤会集中在最早年份（实测 2015 占 97.7%）；
    按年份各取一段游标即可得到均衡的年份分布。
    """
    if from_year > to_year:
        raise ValueError("from_year 不能大于 to_year")
    years = list(range(from_year, to_year + 1))
    pages = -(-count // per_page)
    base, extra = divmod(pages, len(years))
    return [(year, (base + (1 if i < extra else 0)) * per_page) for i, year in enumerate(years)]


def build_bucket_params(year, mailto=None, rows=PER_PAGE):
    params = {"filter": f"type:journal-article,from-pub-date:{year}-01-01,until-pub-date:{year}-12-31",
              "rows": rows, "select": SELECT}
    if mailto is not None:
        params["mailto"] = mailto
    return params


def balanced_fingerprint(from_year, to_year):
    """均衡模式指纹：年份范围、页大小、字段。count 不参与，允许续抓时增大 count。"""
    stable = {"mode": "balanced", "rows": PER_PAGE, "select": SELECT,
              "years": list(range(from_year, to_year + 1))}
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode("utf-8")).hexdigest()


def fetch_balanced(make_fetch, out_dir, *, plan, fingerprint, sleep=time.sleep, max_pages=MAX_PAGES):
    """按年份分桶抓取，写入同一个 papers.jsonl。make_fetch(year) 返回该年份的 fetch(cursor)。可续抓。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path, state_path = out / "papers.jsonl", out / STATE_NAME
    state = _load_state(state_path)
    if state is None:
        path.write_bytes(b"")
        state = {"version": 2, "mode": "balanced", "fingerprint": fingerprint, "written": 0, "bytes": 0,
                 "buckets": [{"year": y, "cursor": "*", "written": 0, "exhausted": False} for y, _ in plan]}
        _save_state(state_path, state)
    else:
        if "buckets" not in state or state["fingerprint"] != fingerprint:
            raise SourceError("FETCH_STATE_MISMATCH", "过滤条件与上次不同，不能续抓；换一个输出目录")
        if [b["year"] for b in state["buckets"]] != [y for y, _ in plan]:
            raise SourceError("FETCH_STATE_MISMATCH", "年份范围与上次不同，不能续抓；换一个输出目录")
        size = path.stat().st_size if path.exists() else -1
        if size < state["bytes"]:
            raise SourceError("FETCH_STATE_CORRUPT", "papers.jsonl 比进度记录短，删除输出目录后重新抓取")
        if size > state["bytes"]:
            os.truncate(path, state["bytes"])
    seen = [{b["cursor"]} for b in state["buckets"]]
    pages = 0
    with path.open("ab") as fh:
        for index, (year, quota) in enumerate(plan):
            bucket = state["buckets"][index]
            fetch = make_fetch(year)
            while bucket["written"] < quota and not bucket["exhausted"]:
                if pages >= max_pages:
                    raise SourceError("SOURCE_PAGE_LIMIT", f"超过 {max_pages} 页仍未结束，已停止")
                pages += 1
                message = _get_page(fetch, bucket["cursor"], sleep)
                lines = []
                for work in message["items"]:
                    row = map_work(work) if isinstance(work, dict) else {"id": ""}
                    if row["id"]:
                        lines.append(json.dumps(row, ensure_ascii=False) + "\n")
                data = "".join(lines).encode("utf-8")
                nxt = message.get("next-cursor")
                if nxt and nxt in seen[index]:
                    raise SourceError("SOURCE_CURSOR_LOOP", "来源重复返回已见过的游标，已停止以避免死循环")
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
                state["written"] += len(lines)
                state["bytes"] += len(data)
                bucket["written"] += len(lines)
                if nxt:
                    seen[index].add(nxt)
                    bucket["cursor"] = nxt
                else:
                    bucket["exhausted"] = True
                _save_state(state_path, state)
    return state["written"]


def incremental_params(window, mailto=None, rows=PER_PAGE):
    """增量窗口的固定查询参数：deposit-date（最近一次存入/更新日期）覆盖新增与更新，按 UTC 日期过滤。

    2026-12-28 实测：Crossref 没有 from-deposited-date 过滤字段，正确字段是 from-deposit-date/until-deposit-date。
    """
    params = {"filter": f"type:journal-article,from-deposit-date:{window['since']},"
                        f"until-deposit-date:{window['until']}",
              "rows": rows, "select": SELECT}
    if mailto is not None:
        params["mailto"] = mailto
    return params


def build_manifest(papers_path, *, approved, acquired_at=None, incremental=None):
    digest = hashlib.sha256(Path(papers_path).read_bytes()).hexdigest()
    acquired_at = acquired_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    source = {"id": "crossref", "type": "paper", "path": Path(papers_path).name, "format": "jsonl",
              "sha256": digest, "url": "https://api.crossref.org/works",
              "license_ref": "CC0-1.0 (Crossref metadata)", "is_simulated": False,
              "approved": bool(approved), "acquired_at": acquired_at,
              "policy": {"access": True, "collect": True, "store": True,
                         "store_fields": FIELDS, "display_fields": FIELDS}}
    if incremental is not None:
        source["incremental"] = dict(incremental)
    return {"scope": "crossref-articles", "version": 1, "organization_aliases": {}, "domain_map": {},
            "sources": [source]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--count", type=int, default=1000000)
    ap.add_argument("--from-year", type=int, default=2015)
    ap.add_argument("--to-year", type=int, default=2023)
    ap.add_argument("--balanced", action="store_true",
                    help="按年份分桶抓取（各年独立游标，count 均分），年份分布均衡；与单游标模式的输出目录不能混用")
    ap.add_argument("--incremental", action="store_true",
                    help="按上一成功水位做增量抓取（SPEC-M7-INGEST §5.2）；提供 --since 或 --db 时自动开启")
    ap.add_argument("--since", default=None, help="上一成功水位（UTC YYYY-MM-DDTHH:MM:SSZ），优先于 --db")
    ap.add_argument("--db", default=None, help="ETL SQLite 库路径，只读读取 watermark 表作为 --since")
    ap.add_argument("--source", default="crossref", help="读取水位时的来源 id，默认 crossref")
    ap.add_argument("--overlap-days", type=int, default=inc.DEFAULT_OVERLAP_DAYS, help="增量重叠天数，默认 7")
    ap.add_argument("--until", default=None, help="增量上界（UTC YYYY-MM-DDTHH:MM:SSZ），默认 --acquired-at 或当前时间")
    ap.add_argument("--mailto", default=os.environ.get("CROSSREF_MAILTO"), help="真实联系邮箱；也可放环境变量 CROSSREF_MAILTO")
    ap.add_argument("--interval", type=float, default=DEFAULT_INTERVAL, help="请求间隔秒数，默认 1.0（polite pool）")
    ap.add_argument("--acquired-at", default=None, help="固定采集时间（UTC），默认当前时间；增量模式下作为上界")
    ap.add_argument("--approve", action="store_true", help="人工确认许可后才使用")
    args = ap.parse_args(argv)
    try:
        mailto = check_mailto(args.mailto)
    except SourceError as exc:
        ap.error(str(exc))
    out = Path(args.out)
    incremental_mode = bool(args.incremental or args.since is not None or args.db is not None)
    if incremental_mode and args.balanced:
        ap.error("--incremental 与 --balanced 不能同时使用")
    window = None
    try:
        if incremental_mode:
            window, _ = inc.resolve_window(out / STATE_NAME, since=args.since, db=args.db, source_id=args.source,
                                           overlap_days=args.overlap_days, until=args.until or args.acquired_at)
            params = incremental_params(window, mailto=mailto)
            fingerprint = params_fingerprint(params)
            params["mailto"] = mailto
            written = fetch_to_jsonl(http_fetch_factory(params, pause=args.interval), out, count=args.count,
                                     fingerprint=fingerprint, state_extra={"window": window})
        elif args.balanced:
            if args.to_year < args.from_year:
                raise ValueError("from-year 不能大于 to-year")
            plan = bucket_plan(args.from_year, args.to_year, args.count)
            deps = {}
            def make_fetch(year):
                if year not in deps:
                    params = build_bucket_params(year, mailto=mailto)
                    deps[year] = http_fetch_factory(params, pause=args.interval)
                return deps[year]
            written = fetch_balanced(make_fetch, out, plan=plan,
                                     fingerprint=balanced_fingerprint(args.from_year, args.to_year))
        else:
            params = build_params(args.from_year, args.to_year, mailto)
            fingerprint = params_fingerprint(params)
            params["mailto"] = mailto
            written = fetch_to_jsonl(http_fetch_factory(params, pause=args.interval), out, count=args.count,
                                     fingerprint=fingerprint)
    except SourceError as exc:
        print(f"失败 [{exc.code}]：{exc}。进度已保存，重跑同一条命令可续抓。", file=sys.stderr)
        return 1
    except ValueError as exc:
        ap.error(str(exc))
    manifest = build_manifest(out / "papers.jsonl", approved=args.approve,
                              acquired_at=window["until_at"] if window else args.acquired_at, incremental=window)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    result = {"rows": written, "sha256": manifest["sources"][0]["sha256"], "approved": bool(args.approve)}
    if window is not None:
        result["incremental"] = window
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
