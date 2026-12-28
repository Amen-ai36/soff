"""从 OpenAlex 公开 API（数据 CC0）抓取论文，写成冻结 JSONL 和来源清单，供 etl_b 入库。

用法：python -B -m etl_b.fetch_openalex --out <目录> --count 1000000 --api-key <key>
- 不带任何个人信息；User-Agent 为通用客户端名。key 也可放环境变量 OPENALEX_API_KEY。
- 复用 online.classify_response：429/5xx 带 Retry-After 退避，挑战页会报错。
- 断点续抓：每抓完一页就落盘并原子保存进度（fetch_state.json）。中途失败后重跑同一条命令即可接着抓。
  进度文件只记录游标、条数和字节数，不含 API key。
- 按整页写入，所以实际条数是 --count 向上取整到每页 200 条的倍数（count=1000000 时正好 1000000）。
- 输出 papers.jsonl + manifest.json（含 SHA-256）。manifest 的 approved 默认 False，需人工确认许可后用 --approve。
- 增量模式（--incremental，或提供 --since / --db）：按上一成功水位 W 与重叠天数取 [W-overlap, U]，过滤条件用 updated_date，U 写入清单 acquired_at（见 SPEC-M7-INGEST §5.2）。
"""
import argparse
import hashlib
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

API = "https://api.openalex.org/works"
SELECT = "id,doi,title,publication_year,publication_date,cited_by_count,authorships,primary_location,type"
PER_PAGE = 200
MAX_RETRIES = 5
MAX_WAIT = 300
STATE_NAME = "fetch_state.json"
STATE_KEYS = ("fingerprint", "cursor", "written", "bytes", "exhausted")


def http_fetch_factory(base_params, pause=0.25):
    def fetch(cursor):
        time.sleep(pause)
        url = API + "?" + urllib.parse.urlencode({**base_params, "cursor": cursor})
        req = urllib.request.Request(url, headers={"User-Agent": "academic-etl-course-client/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers or {}), exc.read()
        except (urllib.error.URLError, TimeoutError) as exc:
            raise SourceError("SOURCE_NETWORK", f"网络错误：{exc.__class__.__name__}", retryable=True) from exc
    return fetch


def map_work(w):
    """OpenAlex work -> 本项目来源行；缺失字段直接省略，由清洗阶段判定。"""
    loc = w.get("primary_location") or {}
    venue = (loc.get("source") or {}).get("display_name")
    authors = []
    for a in w.get("authorships") or []:
        who = a.get("author") or {}
        if not who.get("display_name"):
            continue
        insts = []
        for i in a.get("institutions") or []:
            if not i.get("display_name"):
                continue
            inst = {"name": i["display_name"]}
            if i.get("ror"):
                inst["ror"] = i["ror"]          # 交给 clean.normalize_ror 校验；合法 ROR 直接作为机构 ID
            insts.append(inst)
        authors.append({"name": who["display_name"], "id": (who.get("id") or "").rsplit("/", 1)[-1] or None,
                        "institutions": insts})
    row = {"id": (w.get("id") or "").rsplit("/", 1)[-1], "title": w.get("title"),
           "year": w.get("publication_year"), "publication_date": w.get("publication_date"),
           "citation_count": w.get("cited_by_count"), "venue": venue, "authors": authors}
    doi = w.get("doi")
    if doi:
        row["doi"] = doi
    return row


def check_key(count, api_key, per_page=PER_PAGE):
    """无 key 只能取第一页（实测第二页起返回 401）。需要多页却没有 key 时，不发请求直接报错。"""
    if count > per_page and not api_key:
        raise SourceError("SOURCE_AUTH_OR_POLICY",
                          f"抓取 {count} 条需要翻页，OpenAlex 翻页必须有免费 API key（无 key 最多 {per_page} 条）")


def params_fingerprint(params):
    """过滤条件的指纹，用来拒绝用不同条件续抓同一份进度。API key 和游标不参与。"""
    stable = {k: v for k, v in params.items() if k not in ("api_key", "cursor")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode("utf-8")).hexdigest()


def _load_state(path):
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or any(k not in state for k in STATE_KEYS)
                or type(state["written"]) is not int or type(state["bytes"]) is not int):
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
            if not isinstance(page, dict) or not isinstance(page.get("results"), list):
                raise SourceError("SOURCE_CONTRACT_MISMATCH", "分页响应缺少 results 列表")
            return page
        except SourceError as exc:
            if not exc.retryable or attempt == MAX_RETRIES:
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
            page = _get_page(fetch, state["cursor"], sleep)
            lines = []
            for work in page["results"]:
                row = map_work(work) if isinstance(work, dict) else {"id": ""}
                if row["id"]:
                    lines.append(json.dumps(row, ensure_ascii=False) + "\n")
            data = "".join(lines).encode("utf-8")
            nxt = (page.get("meta") or {}).get("next_cursor")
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


def incremental_params(window, api_key=None):
    """增量窗口的固定查询参数：updated_date 覆盖新增与更新，按 UTC 日期过滤。"""
    params = {"filter": f"type:article,has_doi:true,from_updated_date:{window['since']},"
                        f"to_updated_date:{window['until']}",
              "per-page": PER_PAGE, "select": SELECT, "sort": "publication_date:desc"}
    if api_key:
        params["api_key"] = api_key
    return params


def build_manifest(papers_path, *, approved, acquired_at=None, incremental=None):
    digest = hashlib.sha256(Path(papers_path).read_bytes()).hexdigest()
    acquired_at = acquired_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    fields = ["title", "year", "publication_date", "citation_count", "venue", "authors", "doi"]
    source = {"id": "openalex", "type": "paper", "path": Path(papers_path).name, "format": "jsonl",
              "sha256": digest, "url": "https://api.openalex.org/works",
              "license_ref": "CC0-1.0 (OpenAlex data)", "is_simulated": False,
              "approved": bool(approved), "acquired_at": acquired_at,
              "policy": {"access": True, "collect": True, "store": True,
                         "store_fields": fields, "display_fields": fields}}
    if incremental is not None:
        source["incremental"] = dict(incremental)
    return {"scope": "openalex-articles", "version": 1, "organization_aliases": {}, "domain_map": {},
            "sources": [source]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--count", type=int, default=1000000)
    ap.add_argument("--from-year", type=int, default=2015)
    ap.add_argument("--to-year", type=int, default=2023)
    ap.add_argument("--incremental", action="store_true",
                    help="按上一成功水位做增量抓取（SPEC-M7-INGEST §5.2）；提供 --since 或 --db 时自动开启")
    ap.add_argument("--since", default=None, help="上一成功水位（UTC YYYY-MM-DDTHH:MM:SSZ），优先于 --db")
    ap.add_argument("--db", default=None, help="ETL SQLite 库路径，只读读取 watermark 表作为 --since")
    ap.add_argument("--source", default="openalex", help="读取水位时的来源 id，默认 openalex")
    ap.add_argument("--overlap-days", type=int, default=inc.DEFAULT_OVERLAP_DAYS, help="增量重叠天数，默认 7")
    ap.add_argument("--until", default=None, help="增量上界（UTC YYYY-MM-DDTHH:MM:SSZ），默认当前时间")
    ap.add_argument("--api-key", default=os.environ.get("OPENALEX_API_KEY"), help="OpenAlex 免费 key；翻页必需")
    ap.add_argument("--approve", action="store_true", help="人工确认许可后才使用")
    args = ap.parse_args(argv)
    try:
        check_key(args.count, args.api_key)
    except SourceError as exc:
        ap.error(str(exc))
    out = Path(args.out)
    incremental_mode = bool(args.incremental or args.since is not None or args.db is not None)
    window = None
    try:
        if incremental_mode:
            window, _ = inc.resolve_window(out / STATE_NAME, since=args.since, db=args.db, source_id=args.source,
                                           overlap_days=args.overlap_days, until=args.until)
            params = incremental_params(window, api_key=args.api_key)
            fingerprint = params_fingerprint(params)
            written = fetch_to_jsonl(http_fetch_factory(params), out, count=args.count, fingerprint=fingerprint,
                                     state_extra={"window": window})
        else:
            params = {"filter": f"type:article,has_doi:true,from_publication_date:{args.from_year}-01-01,"
                                f"to_publication_date:{args.to_year}-12-31",
                      "per-page": PER_PAGE, "select": SELECT, "sort": "publication_date:desc"}
            fingerprint = params_fingerprint(params)
            if args.api_key:
                params["api_key"] = args.api_key
            written = fetch_to_jsonl(http_fetch_factory(params), out, count=args.count, fingerprint=fingerprint)
    except SourceError as exc:
        print(f"失败 [{exc.code}]：{exc}。进度已保存，重跑同一条命令可续抓。", file=sys.stderr)
        return 1
    manifest = build_manifest(out / "papers.jsonl", approved=args.approve,
                              acquired_at=window["until_at"] if window else None, incremental=window)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    result = {"rows": written, "sha256": manifest["sources"][0]["sha256"], "approved": bool(args.approve)}
    if window is not None:
        result["incremental"] = window
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
