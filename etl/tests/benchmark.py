"""可复现的本地模拟导入测量。"""

import argparse
import hashlib
import json
import platform
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from time import perf_counter

from etl.pipeline import Pipeline


def measure(count, stop_after_batches=None):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        data = folder / "papers.jsonl"
        hasher = hashlib.sha256()
        with data.open("wb") as stream:
            for index in range(count):
                row = {"id": str(index), "title": f"Simulated work {index}", "doi": f"10.9999/bench-{index}"}
                line = (json.dumps(row) + "\n").encode("utf-8")
                stream.write(line)
                hasher.update(line)
        manifest = {
            "scope": "bench", "version": 1, "sources": [{
                "id": "synthetic", "type": "paper", "path": data.name, "format": "jsonl",
                "sha256": hasher.hexdigest(), "url": "https://fixture.example/papers",
                "license_ref": "course-synthetic", "is_simulated": True, "approved": True,
                "policy": {"access": True, "collect": True, "store": True,
                           "store_fields": ["title", "doi"], "display_fields": ["title", "doi"]},
            }],
        }
        config = folder / "manifest.json"
        config.write_text(json.dumps(manifest), encoding="utf-8")
        database = folder / "measure.sqlite3"
        recovery = {}
        with closing(Pipeline(database)) as pipeline:
            start = perf_counter()
            task_id = pipeline.create(config, batch_size=1000)
            state = pipeline.run(task_id, stop_after_batches=stop_after_batches)
            if stop_after_batches is None:
                elapsed = perf_counter() - start
                report = pipeline.quality_report(task_id)
        if stop_after_batches is not None:
            stopped_seconds = perf_counter() - start
            assert state["status"] == "STOPPED"
            assert state["checkpoint"] == stop_after_batches * 1000
            with closing(Pipeline(database)) as pipeline:
                assert pipeline.status(task_id)["checkpoint"] == state["checkpoint"]
                assert pipeline.preview("bench", simulated=True) == []
                resumed_at = perf_counter()
                pipeline.run(task_id, resume=True)
                resume_seconds = perf_counter() - resumed_at
                report = pipeline.quality_report(task_id)
            elapsed = stopped_seconds + resume_seconds
            recovery = {"stopped_checkpoint": state["checkpoint"], "stop_seconds": round(stopped_seconds, 3),
                        "resume_seconds": round(resume_seconds, 3)}
        assert report["status"] == "SUCCEEDED"
        assert report["published"]["simulated_count"] == count
        assert report["published"]["real_public_count"] == 0
        assert report["committed_batches"] == (count + 999) // 1000
        return {
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "system": platform.system(), "simulated_count": count, "real_public_count": 0,
            "batches": report["committed_batches"], "seconds": round(elapsed, 3),
            "sqlite_bytes": database.stat().st_size,
            **recovery,
        }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rows", type=int, default=10000)
    cli.add_argument("--stop-after-batches", type=int)
    args = cli.parse_args()
    if args.rows < 1:
        cli.error("--rows must be positive")
    if args.stop_after_batches is not None and not 0 < args.stop_after_batches * 1000 < args.rows:
        cli.error("the stop point must leave at least one row to resume")
    print(json.dumps(measure(args.rows, args.stop_after_batches), indent=2))
