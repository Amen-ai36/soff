"""SPEC-M4-015 and the joint freeze. No HTTP server or live workload."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("perf_a", Path(__file__).with_name("perf_a.py"))
perf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(perf)


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.work = {"work_id": "item", "simulation": False}
        self.result = {"items": [self.work], "page": 1, "page_size": 20,
                       "total": 1, "data_version": perf.VERSION}
        self.stats = {"dimension": "type", "data_version": perf.VERSION,
                      "groups": [{"id": k, "count": v} for k, v in perf.TYPES.items()],
                      "denominator": sum(perf.TYPES.values()), "unknown_count": 0}

    def test_work_and_detail(self):
        self.assertEqual(perf.check("search", self.result, 1), "item")
        perf.check("detail", self.work, "item")
        for op, result, expected in (
            ("search", self.result, 0),
            ("search", dict(self.result, data_version="old"), 1),
            ("search", dict(self.result, items=[self.work] * 2, total=2), 2),
            ("detail", self.work, "other"),
            ("detail", dict(self.work, simulation=True), "item"),
            ("detail", dict(self.work, data_version="old"), "item"),
        ):
            with self.assertRaises(ValueError):
                perf.check(op, result, expected)

    def test_stats(self):
        perf.check("stats", self.stats, None)
        for key, value in (("groups", self.stats["groups"] + self.stats["groups"][:1]),
                           ("denominator", 1000000), ("dimension", "year"),
                           ("unknown_count", 1), ("data_version", "old")):
            with self.assertRaises(ValueError):
                perf.check("stats", dict(self.stats, **{key: value}), None)
        self.stats["groups"][1]["count"] += 1
        with self.assertRaises(ValueError):
            perf.check("stats", self.stats, None)

    def test_empty_reuse_and_skip(self):
        operations = []

        def hit(op, path, expected, reused=False):
            operations.append((op, path, reused))
            return None

        self.assertEqual(perf.round_trip(hit, "a + b", 0, None), (None, True))
        self.assertEqual([a[0] for a in operations], ["search", "stats"])
        self.assertIn("q=a+%2B+b", operations[0][1])
        operations.clear()
        self.assertEqual(perf.round_trip(hit, "b", 0, "work-1"), ("work-1", False))
        self.assertEqual(operations[1], ("detail", "/api/v1/works/work-1", True))
        self.assertEqual(operations[-1][1], "/api/v1/statistics/distributions?dimension=type")

    def test_p95_nearest_rank(self):
        summary = perf.distribution(list(range(100, 0, -1)), 300)
        self.assertEqual((summary["p50_ms"], summary["p95_ms"], summary["p99_ms"]), (50, 95, 99))
        self.assertIsNone(perf.distribution([], 300)["p95_ms"])

    def test_bad_inputs_no_connections(self):
        with tempfile.TemporaryDirectory() as name, patch.object(perf, "HTTPConnection") as mock:
            root = Path(name)
            (root / "freeze.json").write_bytes(b"{}")
            for port, token in [(0, "test"), ("host:80", "test"), (3000, "bad\n"), (3000, "test")]:
                with self.assertRaises(ValueError):
                    perf.run(port, token, root, root / "result")
            mock.assert_not_called()

    def test_preserves_prior_samples(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            sentinel = root / "samples.jsonl"
            sentinel.write_bytes(b"existing")
            with patch.object(perf, "inputs", return_value=([], [])), self.assertRaises(FileExistsError):
                perf.run(3000, "test", root, root)
            self.assertEqual(sentinel.read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
