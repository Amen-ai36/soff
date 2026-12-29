"""SPEC-M8-JOINT. Pure offline preparation and paced measurement with injected I/O."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import time
from urllib.parse import quote


STATUS = "/api/v1/b/catalog-status"
FIRST = "/api/v1/works?page_size=1"
STATS = "/api/v1/statistics/distributions?dimension=type"
WORKERS, WARM, SECONDS = 10, 30, 300
RPS = 0.095
P95_LIMIT_MS = {"search": 2000, "detail": 2000, "stats": 3000}
MAX_BYTES, TIMEOUT = 2**21, 8
WORKLOAD = {
    "concurrency": WORKERS, "warmup_seconds": WARM, "measure_seconds": SECONDS,
    "search": "/api/v1/works", "page": 1, "page_size": 20, "sort": "relevance",
    "detail": "/api/v1/works/{work_id}", "stats": "/api/v1/statistics/distributions", "dimension": "type",
}


class Stop(Exception):
    """Only fixed local error codes may be written to a report."""
    def __init__(self, code, status=0):
        self.code, self.status = code, status
        super().__init__(code)


def require(value, code):
    if not value:
        raise Stop(code)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate_key")
    return obj


def pinned(path, digest):
    require(isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest), "input_digest")
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= MAX_BYTES, "input_file")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, "input_digest")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)


@dataclass(frozen=True)
class Profile:
    release: dict
    queries: tuple
    freeze_sha256: str
    receipt_sha256: str


def inputs(directory, freeze_sha256, receipt_sha256):
    """Both approval hashes must be supplied independently of the input directory."""
    root = Path(directory)
    require(root.is_absolute() and root.is_dir() and not root.is_symlink(), "input_directory")
    freeze = pinned(root/"freeze.json", freeze_sha256)
    rel = pinned(root/"release.json", receipt_sha256)
    require(type(freeze) is dict and type(rel) is dict, "invalid_inputs")
    require(freeze["status"] == "frozen" and freeze["scope"] == "course-internal-only"
            and freeze["workload"] == WORKLOAD, "workload")
    qs = pinned(root/"queries.json", freeze["sha256"]["queries.json"])
    require(type(qs) is list and len(qs) == 100 and all(
        isinstance(q, str) and q.strip() and len(q) <= 200 and q.isprintable() for q in qs)
        and len(set(qs)) == 100 and hashlib.sha256(json.dumps(qs, separators=(",", ":")).encode()).hexdigest()
        == freeze["b_queries_sha256"], "query_freeze")
    types = rel["types"]
    require(rel["formal"] is True and rel["ids_match"] is True
            and re.fullmatch(r"dv_[0-9a-f]{32}", rel["data_version"])
            and type(types) is dict and set(types) == {"paper", "project", "patent", "award"}
            and all(type(v) is int and v > 0 for v in types.values())
            and types == freeze["by_type"] and type(rel["real"]) is int
            and rel["outbox_events"] == rel["real"] == freeze["real"] == sum(types.values()) >= 1_000_000
            and type(rel["simulated"]) is int and rel["simulated"] == freeze["simulated"] == 0
            and rel["dataset"] == freeze["dataset_version"] and rel["rule_version"] == freeze["rules"]["b"]
            and all(re.fullmatch("[a-f0-9]{64}", rel[k]) and rel[k] == freeze["sha256"][name]
                    for k, name in (("manifest_sha256", "manifest.json"),
                                    ("b_manifest_sha256", "manifest-b.json"))), "receipt")
    return Profile(rel, tuple(qs), freeze_sha256, receipt_sha256)


def work_ref(item, rel, stamp):
    require(isinstance(item, dict) and item.get("simulation") is False
            and item.get("type") in rel["types"] and isinstance(item.get("work_id"), str)
            and re.fullmatch(r"W[0-9]{8}", item["work_id"])
            and item.get("updated_at") == stamp and type(item.get("version")) is int, "work")
    return item["work_id"], item["type"], item["version"]


def verify(op, obj, rel, stamp, expected=None):
    if op not in ("status", "detail") or "data_version" in obj:
        require(obj.get("data_version") == rel["data_version"], "wrong_version")
    if op == "status":
        require(obj.get("real_count") == rel["real"] and type(obj.get("simulation_count")) is int
                and obj["simulation_count"] == 0 and obj.get("demo_mode", False) is False, "catalog")
        return
    require(stamp and isinstance(stamp, str) and obj.get("updated_at") == stamp, "wrong_snapshot")
    if op == "detail":
        require(work_ref(obj, rel, stamp) == expected, "detail")
    elif op == "stats":
        groups = obj.get("groups")
        require(obj.get("dimension") == "type" and obj.get("denominator") == rel["real"]
                and isinstance(groups, list) and len(groups) == len(rel["types"])
                and all(isinstance(g, dict) and type(g.get("count")) is int for g in groups)
                and {g.get("id"): g["count"] for g in groups} == rel["types"], "type_counts")
    else:
        size = 1 if op == "first" else 20
        total, items = obj.get("total"), obj.get("items")
        require(type(total) is int and 0 <= total <= rel["real"] and (size != 1 or total == rel["real"])
                and obj.get("page") == 1 and obj.get("page_size") == size and isinstance(items, list)
                and len(items) == min(total, size), "result_count")
        refs = [work_ref(item, rel, stamp) for item in items]
        require(len({row[0] for row in refs}) == len(refs), "duplicate_work")
        return refs[0] if refs else None


def precheck(read, rel, interval, stamp=None):
    for op, path in (("status", STATUS), ("first", FIRST), ("stats", STATS)):
        obj = read(path)
        if op == "first" and stamp is None:
            stamp = obj.get("updated_at")
        verify(op, obj, rel, stamp)
        time.sleep(interval)
    return stamp


def workload(i, queries):
    """Resume with the verified first result, or None for no hits."""
    w = WORKLOAD
    last = None
    while True:
        path = (f"{w['search']}?page={w['page']}&page_size={w['page_size']}"
                f"&sort={w['sort']}&q={quote(queries[i], safe='')}")
        found = yield i, "search", path, None
        last = found or last
        if last:
            yield i, "detail", w["detail"].format(work_id=last[0]), last
        yield i, "stats", STATS, None
        i = (i + WORKERS) % len(queries)


def summary(samples, coverage, seconds):
    result = {"requests": len(samples), "seconds": round(seconds, 3),
              "rps": round(len(samples) / seconds, 3) if seconds else 0,
              "failures": sum(not s["ok"] for s in samples),
              "statuses": dict(Counter(s["status"] for s in samples)),
              "coverage_percent": len(coverage), "completed_queries": len(coverage)}
    for op in (*P95_LIMIT_MS, "overall"):
        times = sorted(s["ms"] for s in samples if s["ok"] and (op == "overall" or s["op"] == op))
        result[op] = {"success": len(times)}
        for p in (50, 95, 99):
            result[op][f"p{p}_ms"] = times[math.ceil(len(times)*p/100)-1] if times else None
    result["within_limits"] = (seconds >= SECONDS and len(coverage) == 100 and not result["failures"]
                               and all(result[k]["success"] and result[k]["p95_ms"] <= limit
                                       for k, limit in P95_LIMIT_MS.items()))
    return result


def measure(profile, output, read):
    """Run only after the HTTPS transport checks anonymity. Directory already reserved."""
    rel, queries = profile.release, profile.queries
    stop, lock = threading.Event(), threading.Lock()
    samples, coverage = [], set()
    interval = 1 / RPS
    spacing = interval / WORKERS
    report = {"passed": False, "scope": "course-internal-only", "mode": "paced_https",
              "freeze_sha256": profile.freeze_sha256, "receipt_sha256": profile.receipt_sha256,
              "workers": WORKERS, "worker_max_rps": RPS,
              "warmup_seconds_planned": WARM, "measure_seconds_planned": SECONDS,
              "p95_limits_ms": P95_LIMIT_MS, "percentiles": "nearest rank, successful requests only",
              "precheck": False, "postcheck": False, "started_utc": datetime.now(timezone.utc).isoformat()}
    start = end = None
    warm_count = 0
    finished = set()

    def abort(stage, code, status=0):
        stop.set()
        with lock:
            report.setdefault("failure", {"stage": stage, "reason": code, "http": status})

    def worker(i):
        nonlocal warm_count
        try:
            cycle = workload(i, queries)
            has_ref = False
            item = next(cycle)
            due = start - WARM + i * spacing
            while due < end and not stop.wait(max(0, due-time.monotonic())):
                idx, op, path, expected = item
                begin = time.monotonic()
                if begin >= end or stop.is_set():
                    break
                phase = "warmup" if begin < start else "measurement"
                due = begin + interval
                status, ok, answer = 0, False, None
                try:
                    obj = read(path)
                    status = 200
                    answer = verify(op, obj, rel, stamp, expected)
                    ok = True
                except Stop as exc:
                    status = exc.status or status
                    abort(phase, exc.code, status)
                except Exception:
                    abort(phase, "invalid_response", status)
                row = {"op": op, "ok": ok, "status": status,
                       "start_s": round(begin-start, 5), "ms": round(1000*(time.monotonic()-begin), 3)}
                row.update(worker=i, query_index=idx)
                if op == "search" and ok:
                    row["hit"] = bool(answer)
                    row["detail_skipped"] = not answer and not has_ref
                    has_ref = has_ref or bool(answer)
                with lock:
                    if begin >= start:
                        samples.append(row)
                        if ok and op == "search":
                            coverage.add(idx)
                        print(json.dumps(row), file=log, flush=True)
                    else:
                        warm_count += 1
                if not ok:
                    return
                item = cycle.send(answer)
            if not stop.is_set():
                with lock:
                    finished.add(i)
        except Exception:
            abort("worker", "client_error")

    stage = "precheck"
    elapsed = 0
    with (output/"samples.jsonl").open("x", encoding="utf8") as log:
        try:
            stamp = precheck(read, rel, max(1, spacing))
            report["precheck"] = True
            stage = "measurement"
            start = time.monotonic() + WARM
            end = start + SECONDS
            with ThreadPoolExecutor(WORKERS) as pool:
                try:
                    list(pool.map(worker, range(WORKERS)))
                    stop.wait(max(0, end-time.monotonic()))
                finally:
                    stop.set()
            elapsed = min(SECONDS, max(0, time.monotonic()-start))
            if "failure" not in report:
                require(len(finished) == WORKERS and elapsed == SECONDS, "incomplete_window")
                stage = "postcheck"
                time.sleep(max(1, spacing))
                precheck(read, rel, max(1, spacing), stamp)
                report["postcheck"] = True
        except Stop as exc:
            abort(stage, exc.code, exc.status)
        except KeyboardInterrupt:
            abort(stage, "interrupted")
        except Exception:
            abort(stage, "client_error")
    report.update(summary(samples, coverage, elapsed))
    report["warmup_requests"] = warm_count
    report["workers_completed"] = len(finished)
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    report["passed"] = bool(report["within_limits"] and report["postcheck"] and "failure" not in report)
    return report
