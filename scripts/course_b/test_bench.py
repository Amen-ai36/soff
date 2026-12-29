"""Synthetic fixtures only. Never consult live manifests, settings or login files."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from . import bench as b


QUERIES = ["图 数据", "A/B", "C++"] + [f"synthetic {i}" for i in range(97)]
TYPES = {"paper": 1_000_000, "award": 1, "project": 2, "patent": 3}
REL = {"real": sum(TYPES.values()), "simulated": 0, "formal": True, "ids_match": True, "types": TYPES,
       "dataset": "synthetic", "rule_version": "fixture", "data_version": "dv_"+"e"*32,
       "outbox_events": sum(TYPES.values()), "manifest_sha256": "a"*64, "b_manifest_sha256": "b"*64}


def fixture(folder, *, queries=None, rel=None, workload=None):
    def save(name, data):
        raw = json.dumps(data, separators=(",", ":")).encode()
        (folder/name).write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    qhash = save("queries.json", QUERIES if queries is None else queries)
    freeze = dict(status="frozen", scope="course-internal-only", dataset_version=REL["dataset"],
                  real=REL["real"], simulated=0, by_type=TYPES, rules={"b": "fixture"},
                  workload=workload or b.WORKLOAD, b_queries_sha256=qhash,
                  sha256={"queries.json": qhash, "manifest.json": "a"*64, "manifest-b.json": "b"*64})
    return {"input_dir": folder, "freeze_sha256": save("freeze.json", freeze),
            "receipt_sha256": save("release.json", rel or REL)}


def profile(settings):
    return b.inputs(settings["input_dir"], settings["freeze_sha256"], settings["receipt_sha256"])


STAMP = "2026-12-30T01:00:00Z"
VERSION = REL["data_version"]
META = {"data_version": VERSION, "updated_at": STAMP}
CATALOG = {"real_count": REL["real"], "simulation_count": 0}
DETAIL = {"work_id": "W00000001", "simulation": False, "updated_at": STAMP, "version": 1, "type": "paper"}
FIRST = {**META, "items": [DETAIL], "page": 1, "page_size": 1, "total": REL["real"]}
SEARCH = {**FIRST, "page_size": 20, "total": 1}
STATS = {**META, "dimension": "type", "denominator": REL["real"],
         "groups": [{"id": k, "count": v} for k, v in REL["types"].items()]}


def response(path):
    if path == b.STATUS:
        return CATALOG
    if path == b.FIRST:
        return FIRST
    if path == b.STATS:
        return STATS
    if path == "/api/v1/works/W00000001":
        return DETAIL
    if path.startswith("/api/v1/works?page=1&page_size=20&sort=relevance&q="):
        return SEARCH
    raise AssertionError


class TestBench(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root/"out"
        self.out.mkdir()
        self.options = fixture(self.root)
        self.profile = profile(self.options)

    def test_pin_all_three_inputs_and_reject_duplicates(self):
        self.assertEqual(len(self.profile.queries), 100)
        for name in ("freeze.json", "queries.json", "release.json"):
            opts = fixture(self.root)
            (self.root/name).write_bytes(b"{}")
            with self.assertRaises(b.Stop):
                profile(opts)
        with self.assertRaises(b.Stop):
            b.unique([("key", 1), ("key", 2)])

    def test_approved_profile_still_requires_valid_scope(self):
        for args in (dict(queries=QUERIES[:-1]), dict(queries=["duplicate"]*100),
                     dict(queries=[""] + QUERIES[1:]), dict(queries=["x"*201] + QUERIES[1:]),
                     dict(rel={**REL, "simulated": 1}), dict(rel={**REL, "formal": False}),
                     dict(rel={**REL, "manifest_sha256": "c"*64}),
                     dict(workload={**b.WORKLOAD, "search": "/private"}),
                     dict(workload={**b.WORKLOAD, "concurrency": 11})):
            with self.assertRaises(b.Stop):
                profile(fixture(self.root, **args))

    def test_precheck_order_and_counts(self):
        read = Mock(side_effect=response)
        with patch.object(b.time, "sleep"):
            self.assertEqual(b.precheck(read, REL, 1), STAMP)
            self.assertEqual([c.args[0] for c in read.call_args_list], [b.STATUS, b.FIRST, b.STATS])
        for op, data in (("status", {**CATALOG, "simulation_count": 1}),
                         ("first", {**FIRST, "data_version": "other"}),
                         ("first", {**FIRST, "total": 10000}),
                         ("stats", {**STATS, "groups": 4*[STATS["groups"][0]]}),
                         ("stats", {**STATS, "updated_at": "other"}),
                         ("search", {**SEARCH, "items": [{**DETAIL, "simulation": True}]}),
                         ("search", {**SEARCH, "items": [{**DETAIL, "work_id": "../bad"}]}),
                         ("detail", {**DETAIL, "version": 2})):
            with self.subTest(op=op), self.assertRaises(b.Stop):
                b.verify(op, data, REL, STAMP, ("W00000001", "paper", 1))

    def test_worker_routes_and_fallback(self):
        ref = b.verify("search", SEARCH, REL, STAMP)
        self.assertIsNone(b.verify("search", {**SEARCH, "items": [], "total": 0}, REL, STAMP))
        seen = set()
        for worker in range(10):
            gen = b.workload(worker, QUERIES)
            for n in range(11):
                idx, op, path, _ = next(gen)
                self.assertEqual((idx, op), ((worker + n*10) % 100, "search"))
                seen.add(idx)
                self.assertEqual(parse_qs(urlsplit(path).query)["q"], [QUERIES[idx]])
                self.assertEqual(gen.send(ref if n == 0 else None)[1:],
                                 ("detail", "/api/v1/works/W00000001", ref))
                self.assertEqual(next(gen)[1:3], ("stats", b.STATS))
        self.assertEqual(len(seen), 100)
        gen = b.workload(0, QUERIES)
        next(gen)
        self.assertEqual(gen.send(None)[1], "stats")

    def test_nearest_rank_and_no_partial_pass(self):
        rows = [dict(op=op, ok=True, status=200, ms=i) for op in b.P95_LIMIT_MS for i in range(1, 101)]
        result = b.summary(rows, set(range(100)), 300)
        self.assertTrue(result["within_limits"])
        self.assertEqual([result["search"][f"p{i}_ms"] for i in (50, 95, 99)], [50, 95, 99])
        self.assertFalse(b.summary(rows, set(range(99)), 300)["within_limits"])
        self.assertFalse(b.summary(rows, set(range(100)), 299.999)["within_limits"])
        self.assertFalse(b.summary([], set(), 0)["within_limits"])
        rows.append(dict(op="search", ok=False, status=429, ms=0))
        self.assertFalse(b.summary(rows, set(range(100)), 300)["within_limits"])

    def test_abort_on_first_error(self):
        read = Mock(side_effect=b.Stop("http_error", 429))
        with patch.object(b, "precheck", return_value=STAMP):
            result = b.measure(self.profile, self.out, read)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(result["failure"], {"stage": "warmup", "reason": "http_error", "http": 429})
        self.assertFalse(result["passed"] or result["postcheck"])

    def test_full_schedule_on_virtual_clock(self):
        # Interleave-independent check of all ten schedules with no wall time.
        class Clock:
            now = 0.0
            stopped = False

            def wait(self, sec):
                self.now += sec
                return self.stopped

            def set(self):
                self.stopped = True

            def is_set(self):
                return self.stopped

        clock = Clock()
        starts = []

        class Pool:
            def __init__(self, n):
                self.size = n

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def map(self, worker, indices):
                initial = clock.now
                for i in indices:
                    clock.now = initial
                    starts.append([])
                    yield worker(i)

        def fetch(path):
            starts[-1].append(clock.now)
            return response(path)

        with patch.object(b, "ThreadPoolExecutor", Pool), patch.object(b.threading, "Event", return_value=clock), \
                patch.object(b.time, "monotonic", side_effect=lambda: clock.now), \
                patch.object(b.time, "sleep", side_effect=clock.wait), \
                patch.object(b, "precheck", return_value=STAMP):
            result = b.measure(self.profile, self.out, fetch)
        self.assertTrue(result["passed"])
        self.assertEqual(result["requests"], 285)
        self.assertEqual(result["warmup_requests"], 29)
        self.assertEqual(result["completed_queries"], 100)
        self.assertEqual(result["seconds"], 300)
        self.assertEqual(len(starts), 10)
        for i, times in enumerate(starts):
            self.assertAlmostEqual(times[0], i / (b.WORKERS*b.RPS))
            for a, z in zip(times, times[1:]):
                self.assertAlmostEqual(z-a, 1/b.RPS)
        rows = (self.out/"samples.jsonl").read_text().splitlines()
        self.assertEqual(len(rows), 285)
        for line in rows:
            parsed = json.loads(line)
            fields = {"op", "ok", "status", "start_s", "ms", "worker", "query_index"}
            if parsed["op"] == "search":
                fields.update(("hit", "detail_skipped"))
            self.assertEqual(set(parsed), fields)
            self.assertEqual(parsed["worker"], parsed["query_index"] % 10)
        for private in ["W00000001", VERSION, QUERIES[-1], STAMP]:
            self.assertNotIn(private, json.dumps(result) + "".join(rows))


if __name__ == "__main__":
    unittest.main()
