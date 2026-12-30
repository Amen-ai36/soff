"""Synthetic offline checks for SPEC-A-STATS-01. No outside files or network."""
from datetime import datetime, timezone
import gzip
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("verify_perf_a", Path(__file__).with_name("verify_perf_a.py"))
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


def stamp(second):
    return datetime.fromtimestamp(second, timezone.utc).isoformat()


class VerifyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        self.pre = dict(freeze_sha256=v.LOCK, ordered_source_sha256=v.SOURCE, version=v.VERSION,
                        rds_css_verified=False, scope="A frozen SQLite/FTS5 private HTTP loopback",
                        types=dict(paper=1000000, project=25, patent=8, award=36), real=1000069,
                        simulated=0, sqlite_fts_missing=0, sqlite_fts_extra=0, duplicate_work_ids=0,
                        matched_queries=100, nonempty=90, empty=10, filters=[142306, 8, 25, 36],
                        denied_anonymous=True, old_context_conflict=True)
        self.pre.update(reference_differences=0, detail_matches=90, title_hits=[
            32748, 5146, 89608, 11161, 16075, 59670, 22621, 7707, 64868, 59909,
            50259, 12251, 19427, 3424, 7014, 18906, 16593, 8498, 1121, 17679,
            18891, 15293, 11348, 20451, 39504, 12890, 14097, 40302, 11524, 8178,
            18242, 4902, 4126, 1134, 8141, 17143, 15791, 18526, 43121, 16514,
            9225, 10023, 8379, 825, 1226, 1880, 2739, 1990, 447, 1267,
            486, 977, 3240, 3181, 297, 1692, 1830, 31, 2343, 998,
            358, 485, 607, 2104, 807, 1588, 626, 814, 703, 1791,
            420, 93, 787, 1399, 3705, 8023, 13918, 2898, 59, 1518,
            927, 32748, 32748, 194, 829, 799, 4201, 1329, 4812, 1941,
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ])
        self.resources = [dict(utc=stamp(i), host_ticks=100*i, host_idle=i, peak_rss_kib=20,
                               process_cpu_s=i, available_kib=64, free_bytes=91,
                               disk_read_bytes=2*i, disk_write_bytes=1, load1=0.9) for i in range(0, 331, 5)]
        self.samples = [dict(worker=i % 10, query_index=i, op=op, start_s=i//10*30+j*5, ms=100,
                             ok=True, status=200, reused=i >= 90 and op == "detail")
                        for i in range(100) for j, op in enumerate(v.LIMITS)]

        def metrics(n):
            return dict(success=n, rps=round(n/300, 4), p50_ms=100, p95_ms=100, p99_ms=100)

        base = dict(workers_completed=10, requests=300, statuses={"200": 300}, failures=0,
                    errors={}, content_errors=0, throttled=0, timeouts=0, service_errors=0,
                    server_error_rate=0, passed=True, search=metrics(100), detail=metrics(100),
                    stats=metrics(100), overall=metrics(300), peak_in_flight=10, skipped_details=0,
                    empty_searches=10, reused_details=10, within_limits=True,
                    completed_queries=100, coverage_percent=100)
        warmup = dict(base, wall_seconds=30, seconds=30, rps=10, started_utc=stamp(0), finished_utc=stamp(30))
        self.report = dict(base, warmup=warmup, freeze_sha256=v.LOCK, data_version=v.VERSION,
                           transport="HTTP loopback", workers=10, warmup_seconds_planned=30,
                           measure_seconds_planned=300, p95_limits_ms=v.LIMITS, warmup_requests=300,
                           seconds=300, wall_seconds=300, rps=1, started_utc=stamp(30), finished_utc=stamp(330))

    def verify(self):
        for name, values in (("preflight", self.pre), ("resources", self.resources), ("summary", self.report)):
            (self.out / (name + ".json")).write_text(json.dumps(values), encoding="utf8")
        with gzip.open(self.out / "samples.jsonl.gz", "wt", encoding="utf8") as output:
            for sample in self.samples:
                print(json.dumps(sample), file=output)
        return v.verify(self.out)

    def test_valid(self):
        self.assertTrue(self.verify()["passed"])

    def test_calibration_totals(self):
        self.pre["title_hits"][3] += 1
        with self.assertRaises(ValueError):
            self.verify()

    def test_stats_bad_p95_honest_failure_then_false_pass(self):
        for row in self.samples[-18:]:
            if row["op"] == "stats":
                row["ms"] = 3001
        self.report["stats"].update(p95_ms=3001, p99_ms=3001)
        self.report["overall"]["p99_ms"] = 3001
        self.report.update(passed=False, within_limits=False)
        self.assertFalse(self.verify()["passed"])
        self.report.update(passed=True)
        with self.assertRaises(ValueError):
            self.verify()

    def test_broken_resource_trace(self):
        del self.resources[8:10]
        with self.assertRaises(ValueError):
            self.verify()

    def test_error_rate(self):
        self.report["server_error_rate"] = 0.01
        with self.assertRaises(ValueError):
            self.verify()

    def test_mixed_versions(self):
        self.pre["version"] = "old"
        with self.assertRaises(ValueError):
            self.verify()

    def test_query_order(self):
        self.samples[0]["query_index"] = 10
        with self.assertRaises(ValueError):
            self.verify()

    def test_tampered_percentile(self):
        self.report["detail"]["p99_ms"] = 20
        with self.assertRaises(ValueError):
            self.verify()


if __name__ == "__main__":
    unittest.main()
