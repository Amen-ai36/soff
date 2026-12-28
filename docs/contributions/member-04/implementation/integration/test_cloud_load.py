import unittest
from cloud_load import valid, summarize, plan, keyword_valid
from check_https import target


class LoadTest(unittest.TestCase):
    def test_statistics(self):
        data = dict(data_version="v", total=1000000, by_type={"paper": 1000000})
        self.assertTrue(valid(data, 0, "v"))
        self.assertFalse(valid(data, 0, "w"))
        self.assertFalse(valid(data, 1, "v"))

    def test_pages(self):
        data = dict(data_version="v", total=1000000, page=1,
                    items=[{"is_simulated": False}] * 5)
        self.assertTrue(valid(data, 1, "v"))
        self.assertFalse(valid(data, 2, "v"))
        data["items"][0]["is_simulated"] = True
        self.assertFalse(valid(data, 1, "v"))

    def test_keyword(self):
        data = dict(data_version="v", total=59670, page=2,
                    items=[{"is_simulated": False}] * 5)
        self.assertTrue(keyword_valid(data, 2, "v", 59670))
        self.assertFalse(keyword_valid(data, 2, "v", 59671))
        self.assertFalse(keyword_valid(data, 2, "v", 0))

    def test_public_root(self):
        self.assertEqual(target("https://example.org/"), "example.org")
        for bad in ("http://example.org", "https://example.org:444",
                    "https://example.org/x", "https://u@example.org",
                    "https://example.org/?q=1", "https://example.org/#test"):
            with self.assertRaises(ValueError):
                target(bad)

    def test_limits(self):
        self.assertEqual(len(plan(30, 1)), 30)
        self.assertIn(200000, plan(10, 0))
        self.assertEqual(summarize(list(range(1, 101)))["p95"], 95)
