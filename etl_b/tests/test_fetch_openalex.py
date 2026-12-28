"""fetch_openalex 的离线测试：字段映射、key 检查、断点续抓、重试、清单。不联网，全部是合成响应。"""
import contextlib
import io
import json
import tempfile
import sqlite3
import unittest
from unittest import mock
from pathlib import Path

from etl_b import fetch_openalex as fo
from etl_b.sources import SourceError, load_manifest

JSON_HEADERS = {"Content-Type": "application/json"}


def work(i, **extra):
    row = {"id": f"https://openalex.org/W{i}", "title": f"Title {i}", "doi": f"https://doi.org/10.1000/x{i}",
           "publication_year": 2020, "publication_date": "2020-01-01", "cited_by_count": i,
           "authorships": [], "primary_location": None}
    row.update(extra)
    return row


def page(works, next_cursor):
    body = {"meta": {"next_cursor": next_cursor}, "results": works}
    return 200, JSON_HEADERS, json.dumps(body).encode("utf-8")


class FakeApi:
    """按游标返回页面；``fail_at`` 指定某个游标返回的响应（覆盖正常页）。"""

    def __init__(self, pages, overrides=None):
        self.pages, self.overrides, self.calls = pages, dict(overrides or {}), []

    def __call__(self, cursor):
        self.calls.append(cursor)
        override = self.overrides.get(cursor)
        if override:
            return override.pop(0) if isinstance(override, list) else override
        return self.pages[cursor]


def three_pages():
    return {"*": page([work(1), work(2)], "c1"), "c1": page([work(3), work(4)], "c2"),
            "c2": page([work(5), work(6)], None)}


class MapWorkTests(unittest.TestCase):
    def test_full_record(self):
        row = fo.map_work(work(7, authorships=[{"author": {"id": "https://openalex.org/A9", "display_name": "Ada"},
                                                "institutions": [{"display_name": "MIT"}]}],
                               primary_location={"source": {"display_name": "Nature"}}))
        self.assertEqual(row["id"], "W7")
        self.assertEqual(row["doi"], "https://doi.org/10.1000/x7")
        self.assertEqual(row["venue"], "Nature")
        self.assertEqual(row["citation_count"], 7)
        self.assertEqual(row["authors"], [{"name": "Ada", "id": "A9", "institutions": [{"name": "MIT"}]}])

    def test_missing_doi_is_omitted(self):
        for doi in (None, ""):
            self.assertNotIn("doi", fo.map_work(work(1, doi=doi)))
        w = work(1)
        del w["doi"]
        self.assertNotIn("doi", fo.map_work(w))

    def test_missing_or_null_authors(self):
        self.assertEqual(fo.map_work(work(1, authorships=None))["authors"], [])
        w = work(1)
        del w["authorships"]
        self.assertEqual(fo.map_work(w)["authors"], [])

    def test_author_without_name_is_skipped_and_null_id_kept_as_none(self):
        row = fo.map_work(work(1, authorships=[
            {"author": {"id": "https://openalex.org/A1", "display_name": None}},
            {"author": None},
            {"author": {"id": None, "display_name": "Bo"}}]))
        self.assertEqual(row["authors"], [{"name": "Bo", "id": None, "institutions": []}])

    def test_institutions_without_name_are_dropped(self):
        row = fo.map_work(work(1, authorships=[{"author": {"display_name": "Cy"},
                                                "institutions": [{"display_name": None}, {"display_name": "ETH"}]}]))
        self.assertEqual(row["authors"][0]["institutions"], [{"name": "ETH"}])

    def test_institution_ror_is_passed_through(self):
        row = fo.map_work(work(1, authorships=[{"author": {"display_name": "Cy"},
                                                "institutions": [{"display_name": "ETH",
                                                                  "ror": "https://ror.org/05a28rw58"}]}]))
        self.assertEqual(row["authors"][0]["institutions"],
                         [{"name": "ETH", "ror": "https://ror.org/05a28rw58"}])

    def test_missing_location_gives_no_venue(self):
        self.assertIsNone(fo.map_work(work(1, primary_location=None))["venue"])
        self.assertIsNone(fo.map_work(work(1, primary_location={"source": None}))["venue"])

    def test_missing_id_gives_empty_id(self):
        self.assertEqual(fo.map_work({"title": "x"})["id"], "")


class KeyTests(unittest.TestCase):
    def test_multi_page_without_key_is_refused_before_any_request(self):
        with self.assertRaises(SourceError) as ctx:
            fo.check_key(10000, None)
        self.assertEqual(ctx.exception.code, "SOURCE_AUTH_OR_POLICY")
        with self.assertRaises(SourceError):
            fo.check_key(201, "")

    def test_single_page_without_key_and_any_count_with_key_are_allowed(self):
        fo.check_key(200, None)
        fo.check_key(10000, "k")

    def test_key_does_not_change_fingerprint(self):
        base = {"filter": "a", "per-page": 200}
        self.assertEqual(fo.params_fingerprint(base), fo.params_fingerprint({**base, "api_key": "secret"}))
        self.assertNotEqual(fo.params_fingerprint(base), fo.params_fingerprint({**base, "filter": "b"}))


class FetchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "out"
        self.slept = []

    def run_fetch(self, api, count=100, fp="fp"):
        return fo.fetch_to_jsonl(api, self.out, count=count, fingerprint=fp, sleep=self.slept.append)

    def ids(self):
        text = (self.out / "papers.jsonl").read_text(encoding="utf-8")
        return [json.loads(line)["id"] for line in text.splitlines()]

    def test_reads_all_pages_until_cursor_ends(self):
        api = FakeApi(three_pages())
        self.assertEqual(self.run_fetch(api), 6)
        self.assertEqual(self.ids(), [f"W{i}" for i in range(1, 7)])
        self.assertEqual(api.calls, ["*", "c1", "c2"])

    def test_stops_after_the_page_that_reaches_count(self):
        api = FakeApi(three_pages())
        self.assertEqual(self.run_fetch(api, count=3), 4)  # 整页写入，向上取整
        self.assertEqual(api.calls, ["*", "c1"])

    def test_resume_continues_from_saved_cursor_without_duplicates(self):
        pages = three_pages()
        bad = FakeApi(pages, {"c1": (401, JSON_HEADERS, b"{}")})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(bad)
        self.assertEqual(ctx.exception.code, "SOURCE_AUTH_OR_POLICY")
        self.assertEqual(self.ids(), ["W1", "W2"])
        good = FakeApi(pages)
        self.assertEqual(self.run_fetch(good), 6)
        self.assertEqual(good.calls, ["c1", "c2"])
        self.assertEqual(self.ids(), [f"W{i}" for i in range(1, 7)])

    def test_resume_discards_partial_bytes_left_by_a_crash(self):
        pages = three_pages()
        with self.assertRaises(SourceError):
            self.run_fetch(FakeApi(pages, {"c1": (401, JSON_HEADERS, b"{}")}))
        with (self.out / "papers.jsonl").open("ab") as fh:
            fh.write(b'{"id": "W99", "title": "half')
        self.assertEqual(self.run_fetch(FakeApi(pages)), 6)
        self.assertEqual(self.ids(), [f"W{i}" for i in range(1, 7)])

    def test_truncated_data_file_is_reported_not_papered_over(self):
        pages = three_pages()
        with self.assertRaises(SourceError):
            self.run_fetch(FakeApi(pages, {"c1": (401, JSON_HEADERS, b"{}")}))
        (self.out / "papers.jsonl").write_bytes(b"")
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(FakeApi(pages))
        self.assertEqual(ctx.exception.code, "FETCH_STATE_CORRUPT")

    def test_resume_with_different_filter_is_refused(self):
        self.run_fetch(FakeApi(three_pages()), fp="one")
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(FakeApi(three_pages()), fp="two")
        self.assertEqual(ctx.exception.code, "FETCH_STATE_MISMATCH")

    def test_finished_run_makes_no_more_requests(self):
        self.run_fetch(FakeApi(three_pages()))
        again = FakeApi(three_pages())
        self.assertEqual(self.run_fetch(again), 6)
        self.assertEqual(again.calls, [])

    def test_larger_count_on_resume_continues_the_same_run(self):
        pages = three_pages()
        self.assertEqual(self.run_fetch(FakeApi(pages), count=2), 2)
        api = FakeApi(pages)
        self.assertEqual(self.run_fetch(api, count=100), 6)
        self.assertEqual(api.calls, ["c1", "c2"])

    def test_corrupt_state_file_is_reported(self):
        self.out.mkdir(parents=True)
        (self.out / fo.STATE_NAME).write_text("not json", encoding="utf-8")
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(FakeApi(three_pages()))
        self.assertEqual(ctx.exception.code, "FETCH_STATE_CORRUPT")

    def test_rate_limit_is_retried_with_retry_after(self):
        api = FakeApi(three_pages(), {"*": [(429, {"Retry-After": "3"}, b""), page([work(1)], None)]})
        self.assertEqual(self.run_fetch(api), 1)
        self.assertEqual(self.slept, [3.0])

    def test_server_error_backoff_grows_and_gives_up(self):
        api = FakeApi(three_pages(), {"*": (503, {}, b"")})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(api)
        self.assertEqual(ctx.exception.code, "HTTP_503")
        self.assertEqual(self.slept, [2, 4, 8, 16, 32])
        self.assertEqual(len(api.calls), fo.MAX_RETRIES + 1)

    def test_retry_wait_is_capped(self):
        api = FakeApi(three_pages(), {"*": [(429, {"Retry-After": "99999"}, b""), page([work(1)], None)]})
        self.run_fetch(api)
        self.assertEqual(self.slept, [fo.MAX_WAIT])

    def test_challenge_page_is_not_retried(self):
        api = FakeApi(three_pages(), {"*": (200, {"Content-Type": "text/html"}, b"<html>")})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(api)
        self.assertEqual(ctx.exception.code, "SOURCE_CONTRACT_MISMATCH")
        self.assertEqual(len(api.calls), 1)

    def test_response_without_results_list_is_a_contract_mismatch(self):
        api = FakeApi({}, {"*": (200, JSON_HEADERS, b'{"meta": {}}')})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(api)
        self.assertEqual(ctx.exception.code, "SOURCE_CONTRACT_MISMATCH")

    def test_repeated_cursor_stops_the_loop(self):
        pages = {"*": page([work(1)], "c1"), "c1": page([work(2)], "c1")}
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(FakeApi(pages))
        self.assertEqual(ctx.exception.code, "SOURCE_CURSOR_LOOP")

    def test_works_without_id_are_not_written(self):
        pages = {"*": page([work(1), {"title": "no id"}, "junk"], None)}
        self.assertEqual(self.run_fetch(FakeApi(pages)), 1)

    def test_progress_file_never_contains_the_api_key(self):
        self.run_fetch(FakeApi(three_pages()), fp=fo.params_fingerprint({"filter": "a", "api_key": "SECRET-KEY"}))
        for p in self.out.iterdir():
            self.assertNotIn(b"SECRET-KEY", p.read_bytes())


class ManifestTests(unittest.TestCase):
    def test_manifest_is_accepted_by_the_loader_and_defaults_to_unapproved(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            api = FakeApi(three_pages())
            fo.fetch_to_jsonl(api, tmp, count=100, fingerprint="fp", sleep=lambda s: None)
            manifest = fo.build_manifest(tmp / "papers.jsonl", approved=False)
            (tmp / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            loaded = load_manifest(tmp / "manifest.json")
            self.assertEqual(len(loaded.sources), 1)
            self.assertFalse(loaded.sources[0].approved)
            self.assertFalse(loaded.sources[0].is_simulated)
            self.assertTrue(fo.build_manifest(tmp / "papers.jsonl", approved=True)["sources"][0]["approved"])

    def test_main_refuses_multi_page_without_key(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()),                 self.assertRaises(SystemExit) as ctx:
            fo.main(["--out", tmp, "--count", "1000", "--api-key", ""])
        self.assertEqual(ctx.exception.code, 2)



class IncrementalTests(unittest.TestCase):
    def run_main(self, args, api):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(fo, "http_fetch_factory", return_value=api), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fo.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_incremental_params_use_updated_date_window(self):
        window = {"mode": "incremental", "watermark": "2026-12-20T10:00:00Z", "since": "2026-12-13",
                  "until": "2026-12-28", "until_at": "2026-12-28T00:00:00Z", "overlap_days": 7}
        params = fo.incremental_params(window)
        self.assertEqual(params["filter"], "type:article,has_doi:true,from_updated_date:2026-12-13,"
                                           "to_updated_date:2026-12-28")
        self.assertEqual(params["per-page"], fo.PER_PAGE)
        self.assertNotIn("api_key", params)
        self.assertEqual(fo.incremental_params(window, api_key="k")["api_key"], "k")
        later = fo.incremental_params({**window, "until": "2026-12-29"})
        self.assertNotEqual(fo.params_fingerprint(params), fo.params_fingerprint(later))

    def test_build_manifest_records_incremental_window(self):
        window = {"mode": "incremental", "watermark": "2026-12-20T10:00:00Z", "since": "2026-12-13",
                  "until": "2026-12-28", "until_at": "2026-12-28T00:00:00Z", "overlap_days": 7}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "papers.jsonl"
            path.write_text("", encoding="utf-8")
            manifest = fo.build_manifest(path, approved=False, acquired_at=window["until_at"], incremental=window)
            self.assertEqual(manifest["sources"][0]["incremental"], window)
            self.assertEqual(manifest["sources"][0]["acquired_at"], "2026-12-28T00:00:00Z")
            self.assertNotIn("incremental", fo.build_manifest(path, approved=False)["sources"][0])

    def test_main_incremental_with_since_writes_manifest_and_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            code, out, err = self.run_main(
                ["--out", str(tmp), "--count", "1000", "--api-key", "k", "--incremental",
                 "--since", "2026-12-20T10:00:00Z", "--until", "2026-12-28T00:00:00Z"], FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            window = {"mode": "incremental", "watermark": "2026-12-20T10:00:00Z", "since": "2026-12-13",
                      "until": "2026-12-28", "until_at": "2026-12-28T00:00:00Z", "overlap_days": 7}
            manifest = json.loads((tmp / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sources"][0]["acquired_at"], "2026-12-28T00:00:00Z")
            self.assertEqual(manifest["sources"][0]["incremental"], window)
            self.assertEqual(load_manifest(tmp / "manifest.json").sources[0].acquired_at, "2026-12-28T00:00:00Z")
            state = json.loads((tmp / "fetch_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["window"], window)
            self.assertEqual(json.loads(out)["incremental"], window)
            self.assertEqual(len((tmp / "papers.jsonl").read_text(encoding="utf-8").splitlines()), 6)

    def test_main_incremental_reads_watermark_from_etl_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = tmp / "etl.sqlite3"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE watermark (source TEXT PRIMARY KEY, watermark TEXT NOT NULL,"
                         " task_id TEXT NOT NULL, version_id INTEGER, updated_at REAL NOT NULL)")
            conn.execute("INSERT INTO watermark VALUES ('openalex','2026-12-20T10:00:00Z','T1',1,1.0)")
            conn.commit()
            conn.close()
            out = tmp / "out"
            code, _, err = self.run_main(
                ["--out", str(out), "--count", "1000", "--api-key", "k", "--db", str(db),
                 "--until", "2026-12-28T00:00:00Z", "--overlap-days", "0"], FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sources"][0]["incremental"]["watermark"], "2026-12-20T10:00:00Z")
            self.assertEqual(manifest["sources"][0]["incremental"]["since"], "2026-12-20")
            self.assertEqual(manifest["sources"][0]["acquired_at"], "2026-12-28T00:00:00Z")

    def test_main_incremental_without_watermark_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = tmp / "etl.sqlite3"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE watermark (source TEXT PRIMARY KEY, watermark TEXT NOT NULL,"
                         " task_id TEXT NOT NULL, version_id INTEGER, updated_at REAL NOT NULL)")
            conn.commit()
            conn.close()
            api = FakeApi(three_pages())
            code, _, err = self.run_main(["--out", str(tmp / "out"), "--count", "1000", "--api-key", "k",
                                          "--db", str(db), "--until", "2026-12-28T00:00:00Z"], api)
            self.assertEqual(code, 1)
            self.assertIn("INCREMENTAL_WATERMARK_MISSING", err)
            self.assertEqual(api.calls, [])

    def test_incremental_resume_reuses_window_and_refuses_changed_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            base = ["--out", str(tmp), "--api-key", "k", "--incremental",
                    "--since", "2026-12-20T10:00:00Z", "--until", "2026-12-28T00:00:00Z"]
            code, _, err = self.run_main(base + ["--count", "1000"], FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            self.assertEqual(len((tmp / "papers.jsonl").read_text(encoding="utf-8").splitlines()), 6)
            api = FakeApi(three_pages())
            code, _, err = self.run_main(["--out", str(tmp), "--api-key", "k", "--incremental",
                                          "--since", "2026-12-21T00:00:00Z", "--until", "2026-12-28T00:00:00Z",
                                          "--count", "1000"], api)
            self.assertEqual(code, 1)
            self.assertIn("FETCH_STATE_MISMATCH", err)
            self.assertEqual(api.calls, [])


if __name__ == "__main__":
    unittest.main()
