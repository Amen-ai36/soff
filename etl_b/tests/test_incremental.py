"""incremental 的离线测试：UTC 时间解析、水位只读、窗口计算、续抓窗口复用。不联网。"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from etl_b import incremental as inc
from etl_b.sources import SourceError


def make_watermark_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE watermark (source TEXT PRIMARY KEY, watermark TEXT NOT NULL, task_id TEXT NOT NULL,"
                 " version_id INTEGER, updated_at REAL NOT NULL)")
    for source, watermark in rows:
        conn.execute("INSERT INTO watermark VALUES (?,?,?,?,?)", (source, watermark, "T1", 1, 1.0))
    conn.commit()
    conn.close()


class TimeTests(unittest.TestCase):
    def test_parse_and_format_roundtrip(self):
        moment = inc.parse_utc("2026-12-28T01:02:03Z")
        self.assertEqual(inc.format_utc(moment), "2026-12-28T01:02:03Z")

    def test_invalid_time_is_rejected(self):
        for bad in (None, "", "2026-12-28", "2026-12-28 01:02:03", "2026-12-28T01:02:03+08:00", "2026-13-40T00:00:00Z"):
            with self.assertRaises(SourceError) as ctx:
                inc.parse_utc(bad)
            self.assertEqual(ctx.exception.code, "INCREMENTAL_WINDOW_INVALID")


class WindowTests(unittest.TestCase):
    def test_window_subtracts_overlap_and_uses_utc_dates(self):
        window = inc.build_window("2026-12-20T10:00:00Z", overlap_days=7, until="2026-12-28T00:00:00Z")
        self.assertEqual(window, {"mode": "incremental", "watermark": "2026-12-20T10:00:00Z",
                                  "since": "2026-12-13", "until": "2026-12-28",
                                  "until_at": "2026-12-28T00:00:00Z", "overlap_days": 7})

    def test_zero_overlap_starts_at_watermark_date(self):
        window = inc.build_window("2026-12-20T23:59:59Z", overlap_days=0, until="2026-12-21T00:00:00Z")
        self.assertEqual(window["since"], "2026-12-20")
        self.assertEqual(window["until"], "2026-12-21")

    def test_default_until_is_now_truncated_to_seconds(self):
        window = inc.build_window("2026-12-20T10:00:00Z", now=1_800_000_000.9)
        self.assertEqual(window["until_at"], inc.format_utc(inc.parse_utc("2026-12-20T10:00:00Z")
                                                           .fromtimestamp(1_800_000_000, inc.timezone.utc)))
        self.assertTrue(window["until_at"].endswith("Z"))

    def test_upper_bound_must_be_after_watermark(self):
        for until in ("2026-12-20T10:00:00Z", "2026-12-19T00:00:00Z"):
            with self.assertRaises(SourceError) as ctx:
                inc.build_window("2026-12-20T10:00:00Z", until=until)
            self.assertEqual(ctx.exception.code, "INCREMENTAL_WINDOW_INVALID")

    def test_negative_or_non_integer_overlap_is_rejected(self):
        for bad in (-1, "7", True, None):
            with self.assertRaises(SourceError) as ctx:
                inc.build_window("2026-12-20T10:00:00Z", overlap_days=bad, until="2026-12-28T00:00:00Z")
            self.assertEqual(ctx.exception.code, "INCREMENTAL_WINDOW_INVALID")


class WatermarkReadTests(unittest.TestCase):
    def test_reads_watermark_by_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "etl.sqlite3"
            make_watermark_db(db, [("crossref", "2026-12-20T10:00:00Z"), ("openalex", "2026-12-19T00:00:00Z")])
            self.assertEqual(inc.read_watermark(db, "crossref"), "2026-12-20T10:00:00Z")
            self.assertEqual(inc.read_watermark(db, "openalex"), "2026-12-19T00:00:00Z")
            self.assertIsNone(inc.read_watermark(db, "missing"))

    def test_missing_database_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SourceError) as ctx:
                inc.read_watermark(Path(tmp) / "nope.sqlite3", "crossref")
            self.assertEqual(ctx.exception.code, "INCREMENTAL_WATERMARK_MISSING")

    def test_database_without_watermark_table_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "other.sqlite3"
            sqlite3.connect(db).close()
            with self.assertRaises(SourceError) as ctx:
                inc.read_watermark(db, "crossref")
            self.assertEqual(ctx.exception.code, "INCREMENTAL_WATERMARK_MISSING")


class ResolveWindowTests(unittest.TestCase):
    def test_reads_watermark_from_db_when_since_is_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = tmp / "etl.sqlite3"
            make_watermark_db(db, [("crossref", "2026-12-20T10:00:00Z")])
            window, resumed = inc.resolve_window(tmp / "fetch_state.json", db=db, source_id="crossref",
                                                 overlap_days=3, until="2026-12-28T00:00:00Z")
            self.assertFalse(resumed)
            self.assertEqual(window["watermark"], "2026-12-20T10:00:00Z")
            self.assertEqual(window["since"], "2026-12-17")
            self.assertEqual(window["until_at"], "2026-12-28T00:00:00Z")

    def test_explicit_since_wins_over_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = tmp / "etl.sqlite3"
            make_watermark_db(db, [("crossref", "2026-12-01T00:00:00Z")])
            window, _ = inc.resolve_window(tmp / "fetch_state.json", since="2026-12-20T10:00:00Z", db=db,
                                           source_id="crossref", until="2026-12-28T00:00:00Z")
            self.assertEqual(window["watermark"], "2026-12-20T10:00:00Z")

    def test_requires_since_or_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SourceError) as ctx:
                inc.resolve_window(Path(tmp) / "fetch_state.json")
            self.assertEqual(ctx.exception.code, "INCREMENTAL_WATERMARK_MISSING")

    def test_missing_watermark_for_source_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = tmp / "etl.sqlite3"
            make_watermark_db(db, [("openalex", "2026-12-20T10:00:00Z")])
            with self.assertRaises(SourceError) as ctx:
                inc.resolve_window(tmp / "fetch_state.json", db=db, source_id="crossref")
            self.assertEqual(ctx.exception.code, "INCREMENTAL_WATERMARK_MISSING")

    def test_resume_reuses_window_stored_in_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            state = tmp / "fetch_state.json"
            first, resumed = inc.resolve_window(state, since="2026-12-20T10:00:00Z", until="2026-12-28T00:00:00Z")
            self.assertFalse(resumed)
            state.write_text(json.dumps({"version": 1, "fingerprint": "fp", "cursor": "c1", "written": 1,
                                         "bytes": 1, "exhausted": False, "window": first}), encoding="utf-8")
            # 续抓时即使当前时间变化、水位库已前进，也复用进度文件里的窗口（until_at 不变）
            again, resumed = inc.resolve_window(state, since="2026-12-20T10:00:00Z", now=1_900_000_000)
            self.assertTrue(resumed)
            self.assertEqual(again, first)

    def test_resume_with_different_since_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            state = tmp / "fetch_state.json"
            first, _ = inc.resolve_window(state, since="2026-12-20T10:00:00Z", until="2026-12-28T00:00:00Z")
            state.write_text(json.dumps({"window": first}), encoding="utf-8")
            with self.assertRaises(SourceError) as ctx:
                inc.resolve_window(state, since="2026-12-21T00:00:00Z", until="2026-12-28T00:00:00Z")
            self.assertEqual(ctx.exception.code, "FETCH_STATE_MISMATCH")

    def test_resume_with_different_until_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            state = tmp / "fetch_state.json"
            first, _ = inc.resolve_window(state, since="2026-12-20T10:00:00Z", until="2026-12-28T00:00:00Z")
            state.write_text(json.dumps({"window": first}), encoding="utf-8")
            with self.assertRaises(SourceError) as ctx:
                inc.resolve_window(state, since="2026-12-20T10:00:00Z", until="2026-12-29T00:00:00Z")
            self.assertEqual(ctx.exception.code, "FETCH_STATE_MISMATCH")

    def test_corrupt_window_in_state_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "fetch_state.json"
            state.write_text(json.dumps({"window": {"mode": "incremental", "since": 1}}), encoding="utf-8")
            with self.assertRaises(SourceError) as ctx:
                inc.resolve_window(state, since="2026-12-20T10:00:00Z", until="2026-12-28T00:00:00Z")
            self.assertEqual(ctx.exception.code, "FETCH_STATE_CORRUPT")


if __name__ == "__main__":
    unittest.main()
