"""容量基准：合成数据，不读网络。用法：python -B -m etl_b.tests.benchmark --rows 10000

数据是合成的（is_simulated=true），只用于测导入吞吐、规范成果数和账目，不代表真实公开成果。
约 10% 的行与前面某行同 DOI（duplicate），约 1% 为非法 DOI（quarantine）。
"""
import argparse
import hashlib
import json
import platform
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from etl_b.pipeline import ledger_errors
from etl_b.tasks import Scheduler
from etl_b.tests.helpers import ALL_FIELDS, DISPLAY, write_manifest


def build(directory, rows):
    path = directory / "bench.jsonl"
    with path.open("w", encoding="utf-8") as out:
        for i in range(rows):
            origin = i
            if i % 100 == 99:
                doi = "bad-doi"
            elif i % 10 == 9:
                origin = i - 9                           # 与前面某行同 DOI 且同标题 → duplicate
                doi = f"10.5555/bench.{origin}"
            else:
                doi = f"10.5555/bench.{i}"
            out.write(json.dumps({
                "id": f"B{i}", "title": f"Benchmark Paper {origin}", "doi": doi, "year": 2000 + i % 25,
                "citation_count": i % 50,
                "authors": [{"name": f"Author {i % 997}", "id": f"A{i % 997}",
                             "institutions": [{"name": f"Institute {i % 40}"}]}],
            }, ensure_ascii=False) + "\n")
    return {"id": "bench", "type": "paper", "path": path.name, "format": "jsonl",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "url": "https://example.invalid/bench",
            "license_ref": "SYNTHETIC", "is_simulated": True, "approved": True,
            "acquired_at": "2026-12-13T00:00:00Z",
            "policy": {"access": True, "collect": True, "store": True,
                       "store_fields": ALL_FIELDS, "display_fields": DISPLAY}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10000)
    parser.add_argument("--batch-size", type=int, default=1000)
    args = parser.parse_args()
    directory = Path(tempfile.mkdtemp(prefix="etl-b-bench-"))
    try:
        source = build(directory, args.rows)
        manifest = write_manifest(directory, [source])
        sched = Scheduler(str(directory / "bench.sqlite3"))
        task_id = sched.create("admin", str(manifest), request_key="bench", batch_size=args.batch_size)
        started = time.perf_counter()
        result = sched.work_once()
        elapsed = time.perf_counter() - started
        task = sched.get(task_id)
        version = sched.conn.execute("SELECT * FROM data_version WHERE status='active'").fetchone()
        print(json.dumps({
            "result": result, "rows": args.rows, "seconds": round(elapsed, 2),
            "rows_per_second": round(args.rows / elapsed), "counts": task["counts"],
            "ledger_errors": ledger_errors(task["counts"]),
            "canonical_real": version["canonical_real"], "canonical_simulated": version["canonical_simulated"],
            "db_bytes": (directory / "bench.sqlite3").stat().st_size,
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "note": "合成数据，真实公开成果计数为 0",
        }, ensure_ascii=False, indent=2))
    finally:
        shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    main()
