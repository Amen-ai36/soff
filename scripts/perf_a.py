"""SPEC-M4-015. Measure the frozen REST projection on an isolated loopback listener.

Call run(port, token, freeze_dir, output) from the authorized service harness.
No public target, credential file, retries, redirects or third-party packages.
The launcher is responsible for source/ID reconciliation and resource sampling.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
from threading import Barrier, Event, Lock
from time import perf_counter_ns
from urllib.parse import quote, urlencode

LOCK = "fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec"
VERSION = "soff-scale-1m-v1"
TYPES = {"paper": 1000000, "patent": 8, "project": 25, "award": 36}
LIMITS = {"search": 2000, "detail": 2000, "stats": 3000}
WORKERS, WARMUP, SECONDS = 10, 30, 300
MAX_BYTES = 2 * 1024 * 1024


def require(value):
    if not value:
        raise ValueError("Frozen input or response mismatch")


def inputs(folder):
    raw = (folder / "freeze.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == LOCK)
    freeze = json.loads(raw)
    raw = (folder / "queries.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == freeze["sha256"]["queries.json"])
    queries = json.loads(raw)
    totals = freeze["calibration"]["title_hits"]
    require(freeze["dataset_version"] == VERSION and freeze["by_type"] == TYPES
            and len(queries) == len(totals) == 100)
    return queries, totals


def work_id(work):
    key = work["work_id"]
    require(isinstance(key, str) and key.strip() and key not in (".", "..")
            and work["simulation"] is False and work.get("data_version", VERSION) == VERSION)
    return key


def check(op, data, expected):
    if op == "detail":
        require(work_id(data) == expected)
        return None
    require(data["data_version"] == VERSION)
    if op == "search":
        rows = data["items"]
        require(data["page"] == 1 and data["page_size"] == 20 and isinstance(rows, list)
                and type(data["total"]) is int and data["total"] == expected
                and len(rows) == min(20, expected))
        keys = [work_id(row) for row in rows]
        require(len(set(keys)) == len(keys))
        return keys[0] if keys else None
    groups = data["groups"]
    require(op == "stats" and data["dimension"] == "type" and data["unknown_count"] == 0
            and data["denominator"] == sum(TYPES.values()) and len(groups) == len(TYPES)
            and all(type(row["count"]) is int for row in groups)
            and {row["id"]: row["count"] for row in groups} == TYPES)


def round_trip(hit, query, expected, previous):
    params = urlencode(dict(q=query, page=1, page_size=20, sort="relevance"))
    first = hit("search", "/api/v1/works?" + params, expected)
    key = first or previous
    if key:
        hit("detail", "/api/v1/works/" + quote(key, safe=""), key, reused=not first)
    hit("stats", "/api/v1/statistics/distributions?dimension=type", None)
    return key, key is None


def distribution(times, seconds):
    ordered = sorted(times)
    size = len(ordered)
    result = dict(success=size, rps=round(size / seconds, 4))
    for p in (50, 95, 99):
        # One-based nearest rank = ceil(n*p/100).
        result[f"p{p}_ms"] = ordered[(size * p - 1) // 100] if size else None
    return result


class StopPhase(Exception):
    """Deliberate stop, e.g. the measurement window closed."""


def phase(port, token, queries, totals, seconds, samples):
    start = 0
    started_utc = None
    active = peak = 0
    mutex = Lock()
    stop = Event()
    by_op = {key: [] for key in LIMITS}
    statuses, errors = Counter(), Counter()
    covered = set()
    skipped = reused_count = empty = 0

    def sync():
        nonlocal start, started_utc
        started_utc = datetime.now(timezone.utc).isoformat()
        start = perf_counter_ns()

    barrier = Barrier(WORKERS, action=sync, timeout=30)

    def worker(number):
        nonlocal active, peak, empty, skipped, reused_count
        index, previous = number, None
        client = HTTPConnection("127.0.0.1", port, timeout=10)
        barrier.wait()
        deadline = start + seconds * 1_000_000_000

        def hit(op, path, expected, reused=False):
            nonlocal active, peak, empty, reused_count
            status, error, result = 0, None, None
            with mutex:
                before = perf_counter_ns()
                if before >= deadline or stop.is_set():
                    raise StopPhase
                active += 1
                peak = max(peak, active)
            try:
                client.request("GET", path, headers={"X-Course": token, "Accept": "application/json"})
                response = client.getresponse()
                status = response.status
                if status != 200:
                    error = "http"
                else:
                    require(response.headers.get_content_type() == "application/json")
                    body = response.read(MAX_BYTES + 1)
                    require(len(body) <= MAX_BYTES and response.length in (None, 0))
                    result = check(op, json.loads(body), expected)
            except TimeoutError:
                error = "timeout"
            except (OSError, HTTPException):
                error = "transport"
            except (ValueError, KeyError, TypeError, AttributeError):
                error = "content"
            elapsed = (perf_counter_ns() - before) / 1e6
            with mutex:
                active -= 1
                statuses[str(status)] += 1
                if error:
                    # Never retry a rejected request or splice a later run onto this run.
                    errors[error] += 1
                    stop.set()
                else:
                    by_op[op].append(elapsed)
                    if op == "search":
                        covered.add(index)
                        empty += result is None
                    reused_count += reused
                if samples is not None:
                    record = dict(worker=number, query_index=index, op=op, start_s=(before - start) / 1e9,
                                  ms=elapsed, status=status, ok=error is None)
                    if error:
                        record["error"] = error
                    if reused:
                        record["reused"] = True
                    samples.write(json.dumps(record, separators=(",", ":")) + "\n")
            if error:
                raise StopPhase
            return result

        try:
            while True:
                previous, skip = round_trip(hit, queries[index], totals[index], previous)
                if skip:
                    with mutex:
                        skipped += 1
                index = (index + WORKERS) % 100
        except StopPhase:
            return perf_counter_ns()
        finally:
            client.close()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        done = list(pool.map(worker, range(WORKERS)))
    wall = (max(done) - start) / 1e9
    success = [t for values in by_op.values() for t in values]
    count = sum(statuses.values())
    failed = sum(errors.values())
    service_errors = sum(n for status, n in statuses.items() if 500 <= int(status) < 600)
    metrics = {key: distribution(values, wall) for key, values in by_op.items()}
    within = all(metrics[k]["success"] and metrics[k]["p95_ms"] <= limit for k, limit in LIMITS.items())
    passed = bool(not failed and min(done) >= start + seconds * 1_000_000_000 and count)
    if samples is not None:
        passed = passed and within and len(covered) == 100 and service_errors * 100 < count
    return dict(passed=passed, started_utc=started_utc, finished_utc=datetime.now(timezone.utc).isoformat(),
                seconds=seconds, wall_seconds=wall, workers_completed=len(done), peak_in_flight=peak,
                requests=count, failures=failed, statuses=dict(statuses), errors=dict(errors),
                rps=round(count / wall, 4), service_errors=service_errors,
                server_error_rate=service_errors / count if count else None,
                timeouts=errors["timeout"], throttled=statuses["429"], content_errors=errors["content"],
                skipped_details=skipped, reused_details=reused_count, empty_searches=empty,
                completed_queries=len(covered), coverage_percent=len(covered), within_limits=within,
                overall=distribution(success, wall), **metrics)


def run(port: int, token: str, freeze_dir: Path, output: Path) -> dict:
    """Start one controlled run. Report false on a stopped or failed phase."""
    require(type(port) is int and 1 <= port <= 65535 and isinstance(token, str) and token
            and token.isascii() and token.isprintable() and token == token.strip())
    queries, totals = inputs(Path(freeze_dir))
    output = Path(output)
    output.mkdir(exist_ok=True, parents=True)
    report = dict(passed=False, transport="HTTP loopback", data_version=VERSION, freeze_sha256=LOCK,
                  workers=WORKERS, warmup_seconds_planned=WARMUP, measure_seconds_planned=SECONDS,
                  p95_limits_ms=LIMITS, percentiles="nearest rank, successful responses including JSON checks",
                  policy="abort on first failed request, no retries; wall time includes drain")
    summary = output / "summary.json"
    if summary.exists():
        raise FileExistsError(summary)
    with (output / "samples.jsonl").open("x", encoding="utf8", newline="\n") as stream:
        warmup = phase(port, token, queries, totals, WARMUP, None)
        report["warmup"] = warmup
        report["warmup_requests"] = warmup["requests"]
        if warmup["passed"]:
            report.update(phase(port, token, queries, totals, SECONDS, stream))
    with summary.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return report
