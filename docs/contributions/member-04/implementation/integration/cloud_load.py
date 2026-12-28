"""Bounded, read-only benchmark for the member 4 loopback HTTPS proxy."""
import http.client
import json
import math
import shutil
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def keyword_valid(data, page, version, hits):
    return 50 <= hits < 1000000 and page > 0 and valid(data, page, version, hits)


def valid(data, page, version, total=1000000):
    if data.get("total") != total or data.get("data_version") != version:
        return False
    if not page:
        return data.get("by_type", {}).get("paper") == 1000000
    rows = data.get("items", [])
    return (data.get("page") == page and len(rows) == 5
            and all(row.get("is_simulated") is False for row in rows))


def plan(size, step):
    return [0 if i % 5 == 0 else 1 if i == 1 else 200000 if i == 2
            else 1 + ((step * 31 + i) * 7919) % 200000 for i in range(size)]


def summarize(values):
    ordered = sorted(values)
    return {"count": len(values), **{
        f"p{p}": round(ordered[math.ceil(p * len(values) / 100) - 1], 2)
        for p in (50, 95, 99) if values}}


def get(context, page, version="", hits=None):
    path = "statistics" if not page else "works"
    path += "?scope=dblp-real&simulated=false"
    if page:
        path += f"&page_size=5&page={page}"
    if hits is not None:
        path += "&q=learning"
    conn = http.client.HTTPSConnection("localhost", 17443, timeout=6, context=context)
    try:
        conn.request("GET", "/sample-api/" + path)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"HTTP{response.status}")
        data = json.loads(response.read(1048576))
        current = data.get("data_version", "")
        if hits is not None:
            count = hits or data["total"]
            if not keyword_valid(data, page, version, count):
                raise ValueError("keyword mismatch")
            return count
        if not current.startswith("dblp-real-") or not valid(data, page, version or current):
            raise ValueError("inconsistent")
        return current
    finally:
        conn.close()


def resources():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    mem = next(line for line in Path("/proc/meminfo").read_text().splitlines()
               if line.startswith("MemAvailable:"))
    return sum(cpu), cpu[3], int(mem.split()[1]) // 1024, shutil.disk_usage("/").free // 1048576


def run(context, version, size, steps, hits=None):
    results = {"works": [], "statistics": []}
    errors = []
    samples = []
    spans = []

    def request(page):
        barrier.wait(timeout=10)
        start = time.monotonic()
        error = None
        try:
            get(context, page, version, hits)
        except Exception as exc:
            error = str(exc) if type(exc) is ValueError else type(exc).__name__
        return page, (time.monotonic() - start) * 1000, error

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=size) as pool:
        for step in range(steps):
            before = resources()
            barrier = threading.Barrier(size)
            tick = time.monotonic()
            pages = plan(size, step) if hits is None else range(1, size + 1)
            for page, ms, error in pool.map(request, pages):
                if error:
                    errors.append(error)
                else:
                    results["works" if page else "statistics"].append(ms)
            spans.append(time.monotonic() - tick)
            after = resources()
            samples.append((100 * (1 - (after[1] - before[1]) / max(1, after[0] - before[0])),
                            after[2], after[3]))
            metrics = {key: summarize(vals) for key, vals in results.items()}
            ok = (not errors and metrics["works"]["p95"] <= 2000
                  and metrics["statistics"].get("p95", 0) <= 3000)
            print(json.dumps(dict(step=step + 1, seconds=round(spans[-1], 3),
                                  failures=len(errors))), flush=True)
            if not ok:
                break
            if steps > 1:
                time.sleep(max(0, 12.5 - spans[-1]))
    elapsed = time.monotonic() - started
    n = (step + 1) * size
    print(json.dumps(dict(clients=size, keyword_hits=hits, attempts=n, elapsed_s=round(elapsed, 3),
                          success_per_s=round((n - len(errors)) / elapsed, 3),
                          errors=errors, failure_pct=round(len(errors) * 100 / n, 3),
                          max_wave_s=round(max(spans), 3), ms=metrics,
                          peak_wave_cpu_pct=round(max(s[0] for s in samples), 2),
                          min_available_mib=min(s[1] for s in samples),
                          min_disk_free_mib=min(s[2] for s in samples), passed=ok)), flush=True)
    return ok


def main():
    import fcntl
    with Path("/run/lock/soff-m4-load.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        context = ssl.create_default_context(cafile="/etc/soff-m4/localhost.crt")
        version = get(context, 0)
        get(context, 1, version)
        print(time.strftime("%F %T %Z"), version, flush=True)
        ok = run(context, version, 10, 24)
        if ok:
            time.sleep(25)
            hits = get(context, 1, version, 0)
            ok = run(context, version, 10, 1, hits)
        if ok:
            time.sleep(60)
            ok = run(context, version, 30, 1)
        time.sleep(5)
        get(context, 0, version)
        get(context, 200000, version)
        print(time.strftime("%F %T %Z"), "recovery ok", flush=True)
        if not ok:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
