"""Offline replay of SPEC-M4-009 measurements. Python 3.10+, standard library.

Run: python -I -B replay_public.py public-run
Exit 0 requires a passing complete run. Exit 1 indicates a verified stop.
Exit 2 rejects inconsistent or missing evidence. Response bodies, certificates and identifiers are not
stored, so this audit checks timings and the recorded validation outcomes only.
"""
from collections import Counter
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
import sys

LIMITS = {"works": 2000, "detail": 2000, "statistics": 3000, "distribution": 3000}
CHECKS = ["statistics", "distribution", "works", "works", "detail"]
TEN = ["statistics"] + ["works"] * 4 + ["distribution"] + ["works"] * 4
# Requested concurrency, waves, operations in submission order, previous cooldown.
PROFILE = {"smoke": (1, 0, CHECKS, 0), "steady": (10, 24, TEN * 24, 5),
           "burst": (30, 1, TEN * 3, 65), "post": (1, 0, CHECKS, 5)}


def require(value, label):
    if not value:
        raise ValueError(label)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def stamp(text):
    value = datetime.fromisoformat(text)
    require(value.utcoffset() == timedelta(0), "timestamps must use UTC")
    return value.timestamp()


def number(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def metrics(rows):
    values = sorted(row["ms"] for row in rows if row["error"] is None)
    result = {"success": len(values)}
    if not values:
        return result
    for pct in (50, 95, 99):
        rank = (len(values) * pct + 99) // 100
        result[f"p{pct}_ms"] = values[rank - 1]
    return result


def per_op(rows):
    return {op: metrics([r for r in rows if r["op"] == op]) for op in {r["op"] for r in rows}}


def gate(rows):
    # Like the client, reject a slow individual wave even if the all-run P95 passes.
    for row in rows:
        if row["error"]:
            return row["error"]
    for op, stats in per_op(rows).items():
        if stats["p95_ms"] > LIMITS[op]:
            return "p95_" + op
    return None


def inspect_phase(phase, report, rows, version, last_end):
    workers, waves, plan, cooldown = PROFILE[phase]
    require(report["phase"] == phase and report["scope"] == "A DBLP HTTPS read only"
            and report["version"] == version, "phase, scope or version")
    count = len(rows)
    actual_waves = count // workers if waves else 0
    require(report["concurrency"] == workers and report["waves"] == actual_waves
            and 0 < count <= len(plan) and count == report["requests"] and count % workers == 0
            and [r["op"] for r in rows] == plan[:count], "request schedule")
    require(report["p95_limits_ms"] == LIMITS, "latency thresholds changed")
    start, finish = stamp(report["started_utc"]), stamp(report["finished_utc"])
    seconds = report["elapsed_s"]
    # elapsed_s is monotonic time rounded to microseconds. UTC can drift slightly.
    require(number(seconds) and start < finish and abs(finish - start - seconds) <= 0.25,
            "inconsistent wall duration")
    if phase == "steady" and report["passed"]:
        require(seconds >= 300, "less than 300 seconds")
    if last_end is not None:
        require(cooldown - 0.002 <= start - last_end <= 1801, "cooldown or stale prior run")
    # RPS is rounded to four places using the unrounded monotonic duration.
    require(seconds > 1e-6 and number(report["rps"])
            and len(rows) / (seconds + 0.00000051) - 0.0000501 <= report["rps"]
            <= len(rows) / (seconds - 0.00000051) + 0.0000501, "throughput")

    starts, ends = [], []
    base = {"utc", "op", "ms", "status", "error"}
    keys = set(rows[0])
    require(keys in (base, base | {"connect_ms", "headers_ms"}), "timing schema")
    for r in rows:
        require(set(r) == keys
                and number(r["ms"]) and type(r["status"]) is int, "sample shape")
        if "connect_ms" in r:
            connect, headers = r["connect_ms"], r["headers_ms"]
            if connect is not None:
                require(number(connect) and connect <= r["ms"], "connection timing")
            if headers is not None:
                require(connect is not None and number(headers) and connect <= headers <= r["ms"],
                        "header timing")
            require((headers is not None) == (r["status"] != 0), "missing header timing")
        when = stamp(r["utc"])
        until = when + r["ms"] / 1000
        require(start <= when and until <= finish + 0.01, "sample outside phase")
        require(r["status"] == 0 or 100 <= r["status"] <= 599, "invalid status")
        require(r["status"] == 200 or r["error"] is not None, "error not recorded")
        if r["error"] is not None:
            require(isinstance(r["error"], str) and re.fullmatch("[a-z_0-9]+", r["error"]),
                    "invalid error code")
        starts.append(when)
        ends.append(until)
    statuses = Counter(str(r["status"]) for r in rows)
    errors = Counter(r["error"] for r in rows if r["error"] is not None)
    successes = sum(r["status"] == 200 and r["error"] is None for r in rows)
    require(dict(statuses) == report["statuses"] and dict(errors) == report["errors"]
            and report["failures"] == len(rows) - successes, "status and error counts")
    last_wave = reason = None
    for offset in range(0, len(rows), workers):
        chunk = slice(offset, offset + workers)
        first = min(starts[chunk])
        if workers == 1:
            if offset:
                require(first >= ends[offset - 1] - 0.002, "serial checks overlap")
        else:
            require(max(starts[chunk]) < min(ends[chunk]), "concurrent wave did not overlap")
            if last_wave is not None:
                # The barrier releases just after the scheduling tick.
                require(first - last_wave >= 12.4, "steady waves too close")
            last_wave = first
        if phase == "steady":
            require(first >= start + 12.5 * (offset // workers) - 0.1, "early scheduled wave")
            if report["passed"] or offset + workers < count:
                require(finish - first >= 12.4, "truncated last wave")
        reason = (gate(rows[chunk]) if waves else None) or gate(rows[:offset + workers])
        require(not reason or offset + workers == count, "continued after stop condition")

    require(report["stopped_for"] == reason and report["passed"] is (reason is None),
            "stop condition disagrees with data")
    require(reason or count == len(plan), "incomplete measurement")

    by_op = per_op(rows)
    require(by_op == report["per_op"] and metrics(rows) == report["overall"], "percentile mismatch")
    return (dict(requests=len(rows), success_rate=successes / len(rows), waves=actual_waves,
                 passed=reason is None, stopped_for=reason, elapsed_s=seconds,
                 cooldown_s=round(start - last_end, 3) if last_end is not None else None,
                 counts=dict(Counter(r["op"] for r in rows)),
                 p95_ms={k: by_op[k].get("p95_ms") for k in sorted(by_op)}),
            finish, starts)


def verify(folder):
    folder = Path(folder)
    outcome, all_starts = {}, []
    version = last = stopped = None
    for phase in PROFILE:
        if stopped:
            optional = phase == "post" and stopped in ("steady", "burst")
            if not any((folder / (phase + ext)).exists() for ext in (".json", ".jsonl")):
                continue
            require(optional, "unexpected measurement after failure")
        report = json.loads((folder / f"{phase}.json").read_bytes(), object_pairs_hook=unique)
        with (folder / f"{phase}.jsonl").open(encoding="utf-8") as stream:
            rows = [json.loads(line, object_pairs_hook=unique) for line in stream]
        if version is None:
            version = report["version"]
            require(re.fullmatch(r"dblp-real-[0-9a-f]{16}", version), "invalid release identifier")
        outcome[phase], last, starts = inspect_phase(phase, report, rows, version, last)
        all_starts.extend(starts)
        if not outcome[phase]["passed"]:
            stopped = phase
    times = sorted(all_starts)
    left = peak = 0
    for right, start in enumerate(times):
        while times[left] <= start - 60:
            left += 1
        peak = max(peak, right - left + 1)
    require(peak < 60, "rolling 60-second budget exceeded")
    return dict(passed=stopped is None, version=version, requests=len(times), max_requests_in_60s=peak, phases=outcome)


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -I -B replay_public.py public-run")
    try:
        result = verify(sys.argv[1])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        print("FAIL:", reason, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
