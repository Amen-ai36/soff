"""SPEC-A-STATS-01. Recompute a recheck.py evidence set offline, never rewrite it.

Exit 0 for complete passing measurements, 1 for a verified unsuccessful run,
2 for inconsistent or missing evidence. Warmup is exported in aggregate only.
"""
from collections import Counter
from datetime import datetime
import gzip
import hashlib
import json
from math import isfinite
from pathlib import Path
import sys
import zlib

LOCK = "fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec"
SOURCE = "e62d2fe3d737860c5d209dd373a12109a7af5ecb096e251f02d8650dbe6206fa"
VERSION = "soff-scale-1m-v1"
LIMITS = {"search": 2000, "detail": 2000, "stats": 3000}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def number(value):
    return type(value) in (float, int) and isfinite(value) and value >= 0


def stamp(value):
    time = datetime.fromisoformat(value)
    require(time.utcoffset() is not None, "missing UTC offset")
    return time.timestamp()


def precheck(pre):
    # SHA-256 of the compact JSON title_hits list in the pinned freeze-v1.
    actual = json.dumps(pre["title_hits"], separators=(",", ":")).encode()
    require(hashlib.sha256(actual).hexdigest() == "f60e4d026bcb62c5dae0ebe4ba07cffabf62b9e4044c279139c5209c5950a7fe"
            and pre["reference_differences"] == 0 and pre["detail_matches"] == 90, "query calibration")
    require(pre["freeze_sha256"] == LOCK and pre["ordered_source_sha256"] == SOURCE
            and pre["version"] == VERSION and pre["rds_css_verified"] is False
            and pre["scope"] == "A frozen SQLite/FTS5 private HTTP loopback", "wrong release")
    require(pre["types"] == dict(paper=1000000, patent=8, project=25, award=36)
            and pre["real"] == 1000069 and pre["simulated"] == 0, "physical counts")
    require(all(pre[key] == 0 for key in ("sqlite_fts_missing", "sqlite_fts_extra", "duplicate_work_ids")),
            "index or identity mismatch")
    require((pre["matched_queries"], pre["nonempty"], pre["empty"]) == (100, 90, 10)
            and pre["filters"] == [142306, 8, 25, 36] and pre["denied_anonymous"] is True
            and pre["old_context_conflict"] is True, "preflight")


def resources(rows, begin, end):
    require(len(rows) >= 2, "missing resources")
    previous = None
    for row in rows:
        now = stamp(row["utc"])
        for key in ("process_cpu_s", "host_ticks", "host_idle", "available_kib", "free_bytes",
                    "peak_rss_kib", "disk_read_bytes", "disk_write_bytes", "load1"):
            require(number(row[key]), "invalid resource counter")
        require(row["host_idle"] <= row["host_ticks"] and row["peak_rss_kib"] > 0, "invalid resource")
        if previous:
            require(0 <= now - stamp(previous["utc"]) <= 10, "resource sampling gap")
            for key in ("process_cpu_s", "host_ticks", "host_idle", "peak_rss_kib",
                        "disk_read_bytes", "disk_write_bytes"):
                require(row[key] >= previous[key], "resource counter reset")
        previous = row
    require(stamp(rows[0]["utc"]) <= begin <= end <= stamp(rows[-1]["utc"]), "resource coverage")
    return dict(resource_samples=len(rows), peak_rss_kib=max(r["peak_rss_kib"] for r in rows),
                min_available_kib=min(r["available_kib"] for r in rows),
                cpu_seconds=round(rows[-1]["process_cpu_s"] - rows[0]["process_cpu_s"], 3))


def phase(report, seconds):
    wall = report["wall_seconds"]
    elapsed = stamp(report["finished_utc"]) - stamp(report["started_utc"])
    require(number(wall) and wall > 0 and abs(elapsed - wall) < 2
            and report["seconds"] == seconds and report["workers_completed"] == 10, "phase clock")
    n = report["requests"]
    failed = report["failures"]
    require(n == sum(report["statuses"].values()) and failed == sum(report["errors"].values())
            and report["overall"]["success"] == n - failed
            and sum(report[k]["success"] for k in LIMITS) == n - failed
            and report["rps"] == round(n / wall, 4), "phase totals")
    server = sum(v for k, v in report["statuses"].items() if 500 <= int(k) < 600)
    require(report["service_errors"] == server and report["server_error_rate"] == (server/n if n else None)
            and report["timeouts"] == report["errors"].get("timeout", 0)
            and report["throttled"] == report["statuses"].get("429", 0)
            and report["content_errors"] == report["errors"].get("content", 0), "error counters")
    return bool(n and not failed and wall >= seconds and report["statuses"] == {"200": n})


def measured(stream, report):
    times = {key: [] for key in LIMITS}
    covered, statuses, errors = set(), Counter(), Counter()
    states = {w: (w, "search", 0) for w in range(10)}
    empty = reused = 0
    for line in stream:
        item = json.loads(line)
        w, i, op = item["worker"], item["query_index"], item["op"]
        ms, start, code = item["ms"], item["start_s"], item["status"]
        require(type(w) is int and type(i) is int and w in states and op in LIMITS
                and number(ms) and number(start) and start < 300, "invalid sample")
        index, expected, last = states[w]
        end = start + ms / 1000
        require(index == i and op == expected and last <= start + 1e-8
                and end <= report["wall_seconds"] + 1e-8, "sequence or time")
        # Empty terms are exactly 90..99. Each thread already had nine nonempty searches.
        require(item.get("reused", False) is (i >= 90 and op == "detail"), "detail reuse")
        statuses[str(code)] += 1
        if item["ok"] is True:
            require(code == 200 and "error" not in item, "invalid success")
            times[op].append(ms)
            if op == "search":
                covered.add(i)
                empty += i >= 90
            reused += bool(item.get("reused"))
        else:
            require(item["ok"] is False and item["error"] in ("timeout", "transport", "http", "content"),
                    "invalid failure")
            errors[item["error"]] += 1
        nxt = {"search": "detail", "detail": "stats", "stats": "search"}[op]
        states[w] = ((i + 10) % 100 if nxt == "search" else i, nxt, end)
    require(dict(statuses) == report["statuses"] and dict(errors) == report["errors"]
            and len(covered) == report["completed_queries"] == report["coverage_percent"]
            and empty == report["empty_searches"] and reused == report["reused_details"]
            and report["skipped_details"] == 0 and 1 <= report["peak_in_flight"] <= 10, "sample totals")
    times["overall"] = [value for group in times.values() for value in group]
    for key, values in times.items():
        values.sort()
        count = len(values)
        require(report[key]["success"] == count and report[key]["rps"] == round(count/report["wall_seconds"], 4),
                key + " count")
        for p in (50, 95, 99):
            value = values[(p*count + 99)//100 - 1] if count else None
            require(report[key][f"p{p}_ms"] == value, key + " percentile")
    within = all(times[k] and report[k]["p95_ms"] <= limit for k, limit in LIMITS.items())
    require(report["within_limits"] is within, "threshold mismatch")
    return within and len(covered) == 100 and report["service_errors"] * 100 < report["requests"]


def verify(folder):
    folder = Path(folder)
    precheck(json.loads((folder / "preflight.json").read_bytes()))
    report = json.loads((folder / "summary.json").read_bytes())
    warmup = report["warmup"]
    require(report["freeze_sha256"] == LOCK and report["data_version"] == VERSION
            and report["transport"] == "HTTP loopback" and report["workers"] == 10
            and report["warmup_seconds_planned"] == 30 and report["measure_seconds_planned"] == 300
            and report["warmup_requests"] == warmup["requests"] and report["p95_limits_ms"] == LIMITS,
            "profile mismatch")
    warmed = phase(warmup, 30)
    require(warmup["passed"] is warmed, "warmup status")
    begin, end = stamp(warmup["started_utc"]), stamp(warmup["finished_utc"])
    with gzip.open(folder / "samples.jsonl.gz", "rb") as stream:
        if warmed:
            require(0 <= stamp(report["started_utc"]) - end <= 10, "phase gap")
            end = stamp(report["finished_utc"])
            valid = phase(report, 300)
            passed = measured(stream, report) and valid
        else:
            require(not stream.read(1) and "requests" not in report, "load after failed warmup")
            passed = False
    require(report["passed"] is passed, "reported result contradicts evidence")
    result = resources(json.loads((folder / "resources.json").read_bytes()), begin, end)
    result.update(passed=passed, requests=report.get("requests", 0),
                  p95_ms={k: report[k]["p95_ms"] for k in LIMITS} if warmed else {})
    return result


def main(folder):
    try:
        result = verify(folder)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, EOFError, zlib.error, OverflowError):
        print("INVALID: incomplete or inconsistent performance evidence", file=sys.stderr)
        return 2
    print(json.dumps(result, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -I -B scripts/verify_perf_a.py EVIDENCE_DIR")
    sys.exit(main(sys.argv[1]))
