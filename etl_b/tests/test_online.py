"""在线响应分类与游标翻页：全部使用模拟响应，不联网（B-C02 / B-C03）。"""
import json
import unittest

from etl_b.online import classify_response, paginate, parse_retry_after
from etl_b.sources import SourceError

JSON_H = {"Content-Type": "application/json; charset=utf-8"}


def ok(obj):
    return 200, JSON_H, json.dumps(obj).encode()


class RetryAfterTests(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual(parse_retry_after("7"), 7.0)

    def test_http_date_relative_to_now(self):
        # 2026-12-13 00:01:00 GMT 的时间戳
        now = 1797120000.0 - 0  # 2026-12-13 00:00:00 UTC
        self.assertEqual(parse_retry_after("Sun, 13 Dec 2026 00:01:00 GMT", now), 60.0)

    def test_past_date_is_zero(self):
        self.assertEqual(parse_retry_after("Sun, 13 Dec 2026 00:00:00 GMT", 1797120000.0 + 500), 0.0)

    def test_garbage_and_negative_are_none(self):
        for value in (None, "", "soon", "-5", "1.5"):
            self.assertIsNone(parse_retry_after(value), value)


class ClassifyTests(unittest.TestCase):
    def test_success(self):
        self.assertEqual(classify_response(*ok({"items": []})), {"items": []})

    def test_429_retryable_with_retry_after(self):
        with self.assertRaises(SourceError) as ctx:
            classify_response(429, {"retry-after": "3"}, b"")
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(ctx.exception.retry_after, 3.0)

    def test_200_html_challenge_is_contract_mismatch_not_retryable(self):
        for headers, body in (({"Content-Type": "text/html"}, b"<html>captcha</html>"),
                              ({}, b"  <!doctype html>"),
                              (JSON_H, b"not json")):
            with self.assertRaises(SourceError) as ctx:
                classify_response(200, headers, body)
            self.assertEqual(ctx.exception.code, "SOURCE_CONTRACT_MISMATCH")
            self.assertFalse(ctx.exception.retryable)

    def test_auth_and_other_4xx_not_retryable(self):
        for status in (401, 403, 404):
            with self.assertRaises(SourceError) as ctx:
                classify_response(status, {}, b"")
            self.assertFalse(ctx.exception.retryable)


class PaginateTests(unittest.TestCase):
    def test_follows_cursors_to_end(self):
        pages = {"*": {"items": [1, 2], "next_cursor": "a"}, "a": {"items": [3], "next_cursor": None}}
        self.assertEqual(list(paginate(lambda c: ok(pages[c]))), [1, 2, 3])

    def test_repeated_cursor_stops(self):
        pages = {"*": {"items": [1], "next_cursor": "a"}, "a": {"items": [2], "next_cursor": "a"}}
        with self.assertRaises(SourceError) as ctx:
            list(paginate(lambda c: ok(pages[c])))
        self.assertEqual(ctx.exception.code, "SOURCE_CURSOR_LOOP")

    def test_page_limit(self):
        counter = iter(range(100))
        fetch = lambda c: ok({"items": [], "next_cursor": str(next(counter))})
        with self.assertRaises(SourceError) as ctx:
            list(paginate(fetch, max_pages=5))
        self.assertEqual(ctx.exception.code, "SOURCE_PAGE_LIMIT")

    def test_challenge_page_mid_stream_fails(self):
        responses = iter([ok({"items": [1], "next_cursor": "a"}), (200, {"content-type": "text/html"}, b"<html>")])
        with self.assertRaises(SourceError):
            list(paginate(lambda c: next(responses)))


if __name__ == "__main__":
    unittest.main()
