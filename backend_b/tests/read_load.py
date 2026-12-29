"""Read-only load test for a dedicated loopback deployment. No writes or redirects."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import math
from pathlib import Path
from threading import Event, Lock, Thread
import time
from urllib.parse import quote, urlsplit

LIMITS = {"search": 2000, "detail": 2000, "stats": 3000}


def summarize(samples, elapsed):
    report = {}
    for op in LIMITS:
        latencies = sorted(s["ms"] for s in samples if s["op"] == op and s["ok"])
        report[op] = {"success": len(latencies)}
        for p in (50, 95, 99):
            report[op]["p" + str(p)] = latencies[math.ceil(p * len(latencies) / 100) - 1] if latencies else None
    errors = sum(s["status"] >= 500 or s["status"] == 0 for s in samples)
    valid = {s["query"] for s in samples if s["ok"] and s["op"] == "search"}
    rate = errors / len(samples) if samples else 1
    report.update(requests=len(samples), seconds=round(elapsed, 3), rps=round(len(samples) / elapsed, 3),
                  failures=sum(not s["ok"] for s in samples), server_error_rate=rate,
                  completed_queries=len(valid), statuses=dict(Counter(s["status"] for s in samples)))
    report["within_limits"] = (elapsed >= 300 and rate < .01 and len(valid) == 100
                               and all(s["ok"] or s["status"] >= 500 or not s["status"] for s in samples)
                               and all(report[k]["success"] and report[k]["p95"] <= v for k, v in LIMITS.items()))
    return report


def measure(base, version, count, queries, output, *, seconds=300, warmup=30, simulated=False):
    import psutil
    url = urlsplit(base)
    if (url.hostname != "127.0.0.1" or url.scheme != "http" or url.username or not url.port
            or url.path or url.query or url.fragment):
        raise ValueError("Use the local B service on an isolated test host.")
    if (not isinstance(queries, list) or len(queries) != 100 or
            any(not isinstance(q, str) or not 1 <= len(q.strip()) <= len(q) <= 200 for q in queries)):
        raise ValueError("Supply the agreed 100 queries as a JSON string array.")
    if count < 1000000 or not version:
        raise ValueError("The target needs a million-record release.")
    output.mkdir(parents=True, exist_ok=False)

    def request(path):
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=15)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            data = response.read()
            return response.status, json.loads(data) if response.status == 200 else {}
        finally:
            conn.close()

    def ready():
        status, data = request("/ready")
        if (status != 200 or data.get("data_version") != version or data.get("demo_mode") is not simulated
                or data.get("real_count") != (0 if simulated else count)
                or data.get("simulation_count") != (count if simulated else 0)):
            raise ValueError("Unexpected backend version, data or mode.")
    ready()
    lock = Lock()
    samples = []
    stop = Event()

    def monitor():
        psutil.cpu_percent()
        with (output / "host.jsonl").open("x", encoding="utf8", buffering=1) as fp:
            while not stop.wait(1):
                disk = psutil.disk_io_counters()
                entry = dict(at=round(time.monotonic() - start, 2), cpu=psutil.cpu_percent(),
                             memory_used=psutil.virtual_memory().used,
                             read_bytes=disk.read_bytes if disk else None,
                             write_bytes=disk.write_bytes if disk else None)
                print(json.dumps(entry), file=fp)

    def check(op, path, query, expected=None):
        begin = time.monotonic()
        status, ok = 0, False
        answer = None
        try:
            status, data = request(path)
            if status == 200:
                if op == "detail":
                    ok = data["work_id"] == expected[0] and data["updated_at"] == expected[1]
                elif op == "stats":
                    ok = (data["data_version"] == version and data["denominator"] == count
                          and sum(group["count"] for group in data["groups"]) == count)
                else:
                    ok = data["data_version"] == version and 0 <= data["total"] <= count
                    if data["items"]:
                        answer = (data["items"][0]["work_id"], data["updated_at"])
                    ok = ok and bool(data["total"]) == bool(answer)
        except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError, IndexError, AttributeError):
            pass
        if begin >= start:
            result = dict(op=op, query=query, status=status, ok=ok, start=round(begin-start, 4),
                          ms=round((time.monotonic()-begin)*1000, 3))
            with lock:
                samples.append(result)
                print(json.dumps(result), file=log)
        return answer

    def worker(i):
        last = None
        while time.monotonic() < end:
            found = check("search", "/api/v1/works?page_size=20&q=" + quote(queries[i], safe=""), i)
            last = found or last
            if last and time.monotonic() < end:
                check("detail", "/api/v1/works/" + quote(last[0], safe=""), i, last)
            if time.monotonic() < end:
                check("stats", "/api/v1/statistics/distributions?dimension=type", i)
            i = (i + 10) % 100

    start = time.monotonic() + warmup
    end = start + seconds
    thread = Thread(target=monitor, daemon=True)
    thread.start()
    try:
        with (output / "samples.jsonl").open("x", encoding="utf8", buffering=1) as log, ThreadPoolExecutor(10) as pool:
            list(pool.map(worker, range(10)))
    finally:
        stop.set()
        thread.join()
    ready()
    report = summarize(samples, seconds)
    report.update(data_version=version, concurrency=10, warmup=warmup, simulated=simulated, records=count,
                  queries_sha256=hashlib.sha256(json.dumps(queries, separators=(",", ":")).encode()).hexdigest())
    (output / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report), flush=True)
    return report


def local_run(base, version, count, output):
    return measure(base, version, count, [f"graph 合成样本 {i}" for i in range(100)], output, simulated=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8088")
    parser.add_argument("--queries", required=True, type=Path)
    parser.add_argument("--release-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    release = json.loads(args.release_report.read_text("utf-8-sig"))
    if not (release.get("formal") and release.get("ids_match") and release.get("manifest_sha256")
            and release.get("simulated") == 0):
        parser.error("Supply a successful formal check-cloud report.")
    result = measure(args.base, release["data_version"], release["real"],
                     json.loads(args.queries.read_text("utf-8-sig")), args.output)
    raise SystemExit(0 if result["within_limits"] else 1)
