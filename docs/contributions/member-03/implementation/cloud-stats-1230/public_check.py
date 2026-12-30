"""SPEC-M4-009. Bounded HTTPS checks of the authorized public A DBLP site only.

Use one new --out directory for smoke, steady, burst and post in that order,
one client at a time. Never target the SSH-only release or any B endpoint.
The five smoke reads double as warmup. Each timed request includes a fresh
verified TLS connection and JSON validation. No cookies, auth, proxies,
redirects, automatic retries or raw payloads. Host monitoring is separate.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import math
from pathlib import Path
import re
import ssl
import sys
import threading
import time
from urllib.parse import urlsplit


TOTAL = 1_000_000
COUNTS = {"paper": TOTAL, "award": 0, "project": 0, "patent": 0}
LIMITS = {"works": 2000, "detail": 2000, "statistics": 3000, "distribution": 3000}
PHASES = ("smoke", "steady", "burst", "post")
INTERVAL = 12.5
MAX_BYTES = 2 * 1024 * 1024


def now():
    return datetime.now(timezone.utc).isoformat()


class Failure(Exception):
    """Only fixed reason codes are passed here."""


def check(condition, code):
    if not condition:
        raise Failure(code)


def target(origin, version):
    check(re.fullmatch(r"dblp-real-[0-9a-f]{16}", version), "invalid_version")
    check(re.fullmatch(r"https://[0-9.]+(?::443)?/?", origin), "expected_https_ipv4_root")
    try:
        addr = ipaddress.IPv4Address(urlsplit(origin).hostname)
    except ValueError:
        raise Failure("invalid_ipv4") from None
    check(addr.is_global and not addr.is_multicast and not addr.is_reserved, "not_public")
    return str(addr)


def plan(size, step):
    # Preserve the M4 cloud_load.plan page arithmetic, split stats slots evenly.
    return [(("statistics" if i % 10 == 0 else "distribution"), None) if i % 5 == 0
            else ("works", 1 if i == 1 else 200000 if i == 2
                  else 1 + ((step * 31 + i) * 7919) % 200000) for i in range(size)]


def route(op, arg, version):
    if op == "distribution":
        return "/api/v1/statistics/distributions?dimension=type"
    query = "?scope=dblp-real&simulated=false&data_version=" + version
    if op == "statistics":
        return "/api/v1/statistics" + query
    if op == "works":
        check(type(arg) is int and 1 <= arg <= 200000, "invalid_page")
        return "/api/v1/works" + query + "&page_size=5&page=" + str(arg)
    check(op == "detail" and re.fullmatch(r"[a-f0-9]{64}", arg["work_id"]), "invalid_id")
    return "/api/v1/works/" + arg["work_id"] + query


def validate(op, arg, data, version):
    check(isinstance(data, dict), "invalid_object")
    check(data.get("data_version") == version, "version_drift")
    if op == "distribution":
        check(data["dimension"] == "type" and data["denominator"] == TOTAL
              and data["unknown_count"] == 0, "distribution_total")
        groups = data["groups"]
        check(isinstance(groups, list) and len(groups) == len(COUNTS) and
              all(type(g["count"]) is int for g in groups) and
              {g["id"]: g["count"] for g in groups} == COUNTS, "distribution_counts")
    elif op == "statistics":
        check(data["total"] == TOTAL and data["by_type"] == COUNTS, "legacy_counts")
    elif op == "works":
        rows = data["items"]
        check(data["total"] == TOTAL and data["page"] == arg and data["page_size"] == 5
              and isinstance(rows, list) and len(rows) == 5, "page_mismatch")
        check(all(row["is_simulated"] is False and row["type"] == "paper"
                  and row["source_id"] == "dblp" and re.fullmatch(r"[a-f0-9]{64}", row["work_id"])
                  for row in rows) and len({row["work_id"] for row in rows}) == 5, "invalid_items")
        return rows[0]
    else:
        check(data["work_id"] == arg["work_id"] and data["is_simulated"] is False
              and all(data[k] == v for k, v in arg.items()), "detail_mismatch")


def request(host, context, version, op, arg):
    status, error, item = 0, None, None
    started = now()
    connect_ms = headers_ms = None
    before = time.monotonic()
    conn = http.client.HTTPSConnection(host, port=443, context=context, timeout=6)
    try:
        conn.connect()
        connect_ms = round((time.monotonic() - before)*1000, 6)
        expires = ssl.cert_time_to_seconds(conn.sock.getpeercert()["notAfter"])
        check(expires - time.time() >= 86400, "cert_under_24h")
        conn.request("GET", route(op, arg, version),
                     headers={"Accept": "application/json", "Connection": "close"})
        reply = conn.getresponse()
        headers_ms = round((time.monotonic() - before)*1000, 6)
        status = reply.status
        check(not 300 <= status < 400, "redirect")
        check(status != 429, "throttled")
        check(status == 200, "server" if 500 <= status < 600 else "unexpected_http")
        check(reply.headers.get_content_type() == "application/json", "content_type")
        body = reply.read(MAX_BYTES + 1)
        check(len(body) <= MAX_BYTES, "oversize")
        check(reply.length in (None, 0), "truncated")
        item = validate(op, arg, json.loads(body), version)
    except Failure as exc:
        error = str(exc)
    except ssl.SSLCertVerificationError:
        error = "certificate"
    except ssl.SSLError:
        error = "tls"
    except TimeoutError:
        error = "timeout"
    except http.client.HTTPException:
        error = "protocol"
    except OSError:
        error = "transport"
    except (json.JSONDecodeError, UnicodeError):
        error = "invalid_json"
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, RecursionError):
        error = "invalid_schema"
    finally:
        conn.close()
    ms = round((time.monotonic() - before) * 1000, 6)
    return dict(utc=started, op=op, ms=ms, status=status, error=error, connect_ms=connect_ms, headers_ms=headers_ms), item


def quantiles(rows):
    data = sorted(r["ms"] for r in rows if r["error"] is None)
    if not data:
        return {"success": 0}
    return {"success": len(data), **{f"p{p}_ms": data[math.ceil(p * len(data) / 100) - 1]
                                    for p in (50, 95, 99)}}


def gate(rows):
    for row in rows:
        if row["error"]:
            return row["error"]
    for op, limit in LIMITS.items():
        q = quantiles([r for r in rows if r["op"] == op])
        if q["success"] and q["p95_ms"] > limit:
            return "p95_" + op
    return None


def wait_until(deadline):
    remaining = deadline - time.monotonic()
    if remaining > 0:
        time.sleep(remaining)


def measure(phase, fetch, stream):
    rows = []
    started = now()
    before = time.monotonic()
    waves = 0

    def record(results):
        for sample in results:
            rows.append(sample)
            print(json.dumps(sample, separators=(",", ":")), file=stream)
        stream.flush()

    if phase in ("smoke", "post"):
        first = None
        for op, arg in [("statistics", None), ("distribution", None),
                        ("works", 1), ("works", 200000), ("detail", None)]:
            sample, item = fetch(op, first if op == "detail" else arg)
            record([sample])
            if op == "works" and arg == 1:
                first = item
            reason = gate(rows)
            if reason:
                break
    else:
        size, count = (10, 24) if phase == "steady" else (30, 1)
        with ThreadPoolExecutor(max_workers=size) as pool:
            for step in range(count):
                barrier = threading.Barrier(size, timeout=10)

                def send(pair):
                    barrier.wait()
                    return fetch(*pair)[0]

                tick = time.monotonic()
                wave = list(pool.map(send, plan(size, step)))
                record(wave)
                waves += 1
                # As in cloud_load.run, enforce cumulative per-operation P95 at every step.
                reason = gate(rows)
                if reason:
                    break
                if phase == "steady":
                    wait_until(tick + INTERVAL)
    duration = time.monotonic() - before
    errors = Counter(r["error"] for r in rows if r["error"])
    return dict(phase=phase, started_utc=started, finished_utc=now(),
                elapsed_s=round(duration, 6), requests=len(rows), waves=waves,
                passed=reason is None, stopped_for=reason, failures=sum(errors.values()),
                errors=dict(errors), statuses=dict(Counter(str(r["status"]) for r in rows)),
                rps=round(len(rows) / max(duration, 1e-9), 4), p95_limits_ms=LIMITS,
                per_op={op: quantiles([r for r in rows if r["op"] == op])
                        for op in LIMITS if any(r["op"] == op for r in rows)},
                overall=quantiles(rows))


def previous(out, phase, version):
    if phase == "smoke":
        check(not any(out.glob("*.json*")), "use_fresh_output")
        return
    earlier = {"steady": "smoke", "burst": "steady", "post": "burst"}[phase]
    if phase == "post" and not (out / "burst.json").exists():
        earlier = "steady"
    report = json.loads((out / (earlier + ".json")).read_bytes())
    check(report["phase"] == earlier and report["version"] == version, "previous_mismatch")
    check(report["passed"] is True or phase == "post", "previous_failed")
    gap = time.time() - datetime.fromisoformat(report["finished_utc"]).timestamp()
    check(0 <= gap <= 1800, "prior_phase_stale")
    delay = (65 if phase == "burst" else 5) - gap
    if delay > 0:
        time.sleep(delay)


def run(origin, version, out, phase):
    host = target(origin, version)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    check(phase in PHASES, "unknown_phase")
    summary = out / (phase + ".json")
    samples = out / (phase + ".jsonl")
    if summary.exists() or samples.exists():
        raise Failure("new_run_required")
    previous(out, phase, version)
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    check(ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED, "unverified_tls")
    with samples.open("x", encoding="utf8", newline="\n") as stream:
        result = measure(phase, lambda op, arg: request(host, ctx, version, op, arg), stream)
    result.update(version=version, scope="A DBLP HTTPS read only", concurrency=(
        10 if phase == "steady" else 30 if phase == "burst" else 1))
    with summary.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True, choices=PHASES)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--origin", required=True)
    args = parser.parse_args()
    try:
        result = run(args.origin, args.version, args.out, args.phase)
    except Failure as exc:
        sys.exit("STOP " + str(exc))
    except (OSError, ValueError, KeyError, TypeError, threading.BrokenBarrierError, RuntimeError) as exc:
        sys.exit("STOP " + type(exc).__name__)
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))
    sys.exit(0 if result["passed"] else 1)
