"""fetch_crossref 的离线测试：字段映射、请求参数、断点续抓、重试、清单。不联网，全部是合成响应。"""
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from etl_b import fetch_crossref as fc
from etl_b.sources import SourceError, load_manifest
from etl_b.tests.helpers import EtlTestCase

JSON_HEADERS = {"Content-Type": "application/json"}


def work(i, **extra):
    row = {"DOI": f"10.1000/x{i}", "title": [f"Title {i}"], "issued": {"date-parts": [[2020, 1, 2]]},
           "is-referenced-by-count": i, "container-title": ["Nature"], "type": "journal-article",
           "author": [{"given": "Ada", "family": "Lovelace", "ORCID": "https://orcid.org/0000-0002-1825-0097"}]}
    row.update(extra)
    return row


def page(works, next_cursor):
    body = {"status": "ok", "message-type": "work-list",
            "message": {"next-cursor": next_cursor, "items": works, "total-results": 41000000}}
    return 200, JSON_HEADERS, json.dumps(body).encode("utf-8")


class FakeApi:
    """按游标返回页面；``overrides`` 指定某个游标返回的响应（覆盖正常页）。"""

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
        row = fc.map_work(work(7))
        self.assertEqual(row["id"], "10.1000/x7")
        self.assertEqual(row["doi"], "10.1000/x7")
        self.assertEqual(row["title"], "Title 7")
        self.assertEqual(row["year"], 2020)
        self.assertEqual(row["publication_date"], "2020-01-02")
        self.assertEqual(row["citation_count"], 7)
        self.assertEqual(row["venue"], "Nature")
        self.assertEqual(row["authors"], [{"name": "Ada Lovelace", "orcid": "https://orcid.org/0000-0002-1825-0097",
                                           "institutions": []}])

    def test_missing_doi_gives_empty_id_and_no_doi(self):
        row = fc.map_work(work(1, DOI=None))
        self.assertEqual(row["id"], "")
        self.assertNotIn("doi", row)
        self.assertEqual(fc.map_work({})["id"], "")

    def test_missing_title_and_venue_are_omitted(self):
        row = fc.map_work(work(1, title=[], **{"container-title": None}))
        self.assertNotIn("title", row)
        self.assertNotIn("venue", row)

    def test_date_parts_variants(self):
        self.assertEqual(fc.map_work(work(1, issued={"date-parts": [[2019]]}))["publication_date"], "2019")
        self.assertEqual(fc.map_work(work(1, issued={"date-parts": [[2019, 5]]}))["publication_date"], "2019-05")
        row = fc.map_work(work(1, issued={"date-parts": [[]]}))
        self.assertNotIn("year", row)
        self.assertNotIn("publication_date", row)
        row = fc.map_work(work(1, issued=None))
        self.assertNotIn("year", row)
        row = fc.map_work(work(1, issued={"date-parts": [["2020"]]}))
        self.assertNotIn("year", row)

    def test_citation_count_must_be_non_negative_int(self):
        for bad in (None, -1, "5", True):
            self.assertNotIn("citation_count", fc.map_work(work(1, **{"is-referenced-by-count": bad})))

    def test_author_name_variants_and_bad_entries(self):
        row = fc.map_work(work(1, author=[
            {"given": "Ada", "family": "Lovelace"},
            {"family": "Turing"},
            {"name": "Institute of X"},
            {"given": "Only"},
            {"given": " ", "family": " "},
            "junk"]))
        self.assertEqual([a["name"] for a in row["authors"]], ["Ada Lovelace", "Turing", "Institute of X", "Only"])
        self.assertEqual(row["authors"][0]["orcid"], None)

    def test_missing_author_list_is_none_not_empty(self):
        self.assertIsNone(fc.map_work(work(1, author=None))["authors"])
        w = work(1)
        del w["author"]
        self.assertIsNone(fc.map_work(w)["authors"])

    def test_author_list_without_usable_entries_is_empty(self):
        self.assertEqual(fc.map_work(work(1, author=[{"given": "", "family": ""}, None]))["authors"], [])


class ParamsTests(unittest.TestCase):
    def test_mailto_is_required(self):
        for bad in (None, "", "no-at-sign", "a b@c.d", "   "):
            with self.assertRaises(SourceError) as ctx:
                fc.check_mailto(bad)
            self.assertEqual(ctx.exception.code, "SOURCE_AUTH_OR_POLICY")
        self.assertEqual(fc.check_mailto(" etl@example.org "), "etl@example.org")

    def test_mailto_does_not_change_fingerprint(self):
        base = {"filter": "a", "rows": 200, "select": "DOI"}
        self.assertEqual(fc.params_fingerprint(base), fc.params_fingerprint({**base, "mailto": "a@b.c"}))
        self.assertNotEqual(fc.params_fingerprint(base), fc.params_fingerprint({**base, "filter": "b"}))

    def test_build_params_uses_until_pub_date_and_mailto(self):
        # 2026-12-25 实测 Crossref 不认 to-pub-date（filter-not-available），合法的是 until-pub-date
        params = fc.build_params(2015, 2023, "a@b.c")
        self.assertEqual(params["filter"],
                         "type:journal-article,from-pub-date:2015-01-01,until-pub-date:2023-12-31")
        self.assertNotIn("to-pub-date", params["filter"])
        self.assertEqual(params["rows"], fc.PER_PAGE)
        self.assertEqual(params["mailto"], "a@b.c")
        self.assertNotIn("mailto", fc.build_params(2015, 2023))

    def test_gzip_response_is_decoded(self):
        import gzip
        body = json.dumps({"message": {"items": [{"DOI": "10.1/x"}]}}).encode("utf-8")
        out = fc._decode_body({"Content-Encoding": "gzip"}, gzip.compress(body))
        self.assertEqual(json.loads(out)["message"]["items"][0]["DOI"], "10.1/x")
        self.assertEqual(fc._decode_body({}, body), body)
        with self.assertRaises(SourceError) as ctx:
            fc._decode_body({"Content-Encoding": "gzip"}, b"not gzip")
        self.assertEqual(ctx.exception.code, "SOURCE_CONTRACT_MISMATCH")


class FetchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "out"
        self.slept = []

    def run_fetch(self, api, count=100, fp="fp"):
        return fc.fetch_to_jsonl(api, self.out, count=count, fingerprint=fp, sleep=self.slept.append)

    def ids(self):
        text = (self.out / "papers.jsonl").read_text(encoding="utf-8")
        return [json.loads(line)["id"] for line in text.splitlines()]

    def test_reads_all_pages_until_cursor_ends(self):
        api = FakeApi(three_pages())
        self.assertEqual(self.run_fetch(api), 6)
        self.assertEqual(self.ids(), [f"10.1000/x{i}" for i in range(1, 7)])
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
        self.assertEqual(self.ids(), ["10.1000/x1", "10.1000/x2"])
        good = FakeApi(pages)
        self.assertEqual(self.run_fetch(good), 6)
        self.assertEqual(good.calls, ["c1", "c2"])
        self.assertEqual(self.ids(), [f"10.1000/x{i}" for i in range(1, 7)])

    def test_resume_discards_partial_bytes_left_by_a_crash(self):
        pages = three_pages()
        with self.assertRaises(SourceError):
            self.run_fetch(FakeApi(pages, {"c1": (401, JSON_HEADERS, b"{}")}))
        with (self.out / "papers.jsonl").open("ab") as fh:
            fh.write(b'{"id": "x99", "title": "half')
        self.assertEqual(self.run_fetch(FakeApi(pages)), 6)
        self.assertEqual(self.ids(), [f"10.1000/x{i}" for i in range(1, 7)])

    def test_truncated_data_file_is_reported(self):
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
        (self.out / fc.STATE_NAME).write_text("not json", encoding="utf-8")
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(FakeApi(three_pages()))
        self.assertEqual(ctx.exception.code, "FETCH_STATE_CORRUPT")

    def test_rate_limit_is_retried_with_retry_after(self):
        api = FakeApi(three_pages(), {"*": [(429, {"Retry-After": "3"}, b""), page([work(1)], None)]})
        self.assertEqual(self.run_fetch(api), 1)
        self.assertEqual(self.slept, [3.0])

    def test_transient_404_is_retried(self):
        # 2026-12-27 实测：游标翻页中途 Crossref 偶发 404，同游标重试即可继续
        api = FakeApi(three_pages(), {"c1": [(404, JSON_HEADERS, b"{}"), page([work(3), work(4)], "c2")]})
        self.assertEqual(self.run_fetch(api), 6)
        self.assertEqual(api.calls, ["*", "c1", "c1", "c2"])
        self.assertEqual(self.slept, [2])

    def test_persistent_404_gives_up_after_max_retries(self):
        api = FakeApi(three_pages(), {"c1": (404, JSON_HEADERS, b"{}")})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(api)
        self.assertEqual(ctx.exception.code, "HTTP_404")
        self.assertEqual(len(api.calls), 1 + fc.MAX_RETRIES + 1)

    def test_server_error_backoff_grows_and_gives_up(self):
        api = FakeApi(three_pages(), {"*": (503, {}, b"")})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(api)
        self.assertEqual(ctx.exception.code, "HTTP_503")
        self.assertEqual(self.slept, [2, 4, 8, 16, 32])
        self.assertEqual(len(api.calls), fc.MAX_RETRIES + 1)

    def test_retry_wait_is_capped(self):
        api = FakeApi(three_pages(), {"*": [(429, {"Retry-After": "99999"}, b""), page([work(1)], None)]})
        self.run_fetch(api)
        self.assertEqual(self.slept, [fc.MAX_WAIT])

    def test_challenge_page_is_not_retried(self):
        api = FakeApi(three_pages(), {"*": (200, {"Content-Type": "text/html"}, b"<html>")})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(api)
        self.assertEqual(ctx.exception.code, "SOURCE_CONTRACT_MISMATCH")
        self.assertEqual(len(api.calls), 1)

    def test_response_without_items_list_is_a_contract_mismatch(self):
        api = FakeApi({}, {"*": (200, JSON_HEADERS, b'{"message": {}}')})
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(api)
        self.assertEqual(ctx.exception.code, "SOURCE_CONTRACT_MISMATCH")

    def test_repeated_cursor_stops_the_loop(self):
        pages = {"*": page([work(1)], "c1"), "c1": page([work(2)], "c1")}
        with self.assertRaises(SourceError) as ctx:
            self.run_fetch(FakeApi(pages))
        self.assertEqual(ctx.exception.code, "SOURCE_CURSOR_LOOP")

    def test_works_without_doi_are_not_written(self):
        pages = {"*": page([work(1), {"title": ["no doi"]}, "junk"], None)}
        self.assertEqual(self.run_fetch(FakeApi(pages)), 1)

    def test_empty_items_page_with_cursor_continues(self):
        pages = {"*": page([], "c1"), "c1": page([work(2)], None)}
        self.assertEqual(self.run_fetch(FakeApi(pages)), 1)
        self.assertEqual(self.ids(), ["10.1000/x2"])

    def test_progress_file_never_contains_the_mailto(self):
        self.run_fetch(FakeApi(three_pages()), fp=fc.params_fingerprint({"filter": "a", "mailto": "SECRET@example.org"}))
        for p in self.out.iterdir():
            self.assertNotIn(b"SECRET@example.org", p.read_bytes())


class BalancedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "out"
        self.slept = []

    def run_balanced(self, pages_by_year, plan, fp="fp", sleep=None):
        def make_fetch(year):
            api = FakeApi(pages_by_year[year])
            self.apis[year] = api
            return api
        self.apis = {}
        return fc.fetch_balanced(make_fetch, self.out, plan=plan, fingerprint=fp,
                                 sleep=sleep or self.slept.append)

    def ids(self):
        text = (self.out / "papers.jsonl").read_text(encoding="utf-8")
        return [json.loads(line)["id"] for line in text.splitlines()]

    def test_bucket_plan_splits_evenly_and_rounds_to_pages(self):
        plan = fc.bucket_plan(2015, 2023, 1000000)
        self.assertEqual([y for y, _ in plan], list(range(2015, 2024)))
        self.assertEqual(sum(q for _, q in plan), 1000000)
        quotas = set(q for _, q in plan)
        self.assertEqual(max(quotas) - min(quotas), fc.PER_PAGE)   # 111 或 112 页
        self.assertTrue(all(q % fc.PER_PAGE == 0 for _, q in plan))
        self.assertEqual(fc.bucket_plan(2015, 2015, 2000), [(2015, 2000)])
        with self.assertRaises(ValueError):
            fc.bucket_plan(2020, 2015, 100)

    def test_balanced_fetches_quota_per_year_in_order(self):
        pages = {2018: {"*": page([work(1), work(2)], "a1"), "a1": page([work(3), work(4)], None)},
                 2019: {"*": page([work(5), work(6)], "b1"), "b1": page([work(7), work(8)], None)}}
        plan = [(2018, 4), (2019, 4)]
        written = self.run_balanced(pages, plan)
        self.assertEqual(written, 8)
        self.assertEqual(self.ids(), [f"10.1000/x{i}" for i in range(1, 9)])
        self.assertEqual(self.apis[2018].calls, ["*", "a1"])
        self.assertEqual(self.apis[2019].calls, ["*", "b1"])
        state = json.loads((self.out / fc.STATE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(state["mode"], "balanced")
        self.assertEqual([b["written"] for b in state["buckets"]], [4, 4])
        self.assertEqual(state["written"], 8)

    def test_balanced_resume_continues_from_saved_bucket_cursor(self):
        pages = {2018: {"*": page([work(1), work(2)], "a1"), "a1": page([work(3), work(4)], None)},
                 2019: {"*": page([work(5), work(6)], "b1"), "b1": page([work(7), work(8)], None)}}
        # 2019 的第二页持续 503：2018 的 2 条和 2019 第一页 2 条已落盘，2019 游标停在 b1
        pages_bad = dict(pages)
        pages_bad[2019] = {"*": page([work(5), work(6)], "b1"), "b1": (503, {}, b"")}
        with self.assertRaises(SourceError) as ctx:
            self.run_balanced(pages_bad, [(2018, 2), (2019, 4)])
        self.assertEqual(ctx.exception.code, "HTTP_503")
        self.assertEqual(self.ids(), ["10.1000/x1", "10.1000/x2", "10.1000/x5", "10.1000/x6"])
        good = self.run_balanced(pages, [(2018, 2), (2019, 4)])
        self.assertEqual(good, 6)
        self.assertEqual(self.ids(), ["10.1000/x1", "10.1000/x2", "10.1000/x5", "10.1000/x6",
                                      "10.1000/x7", "10.1000/x8"])
        self.assertEqual(self.apis[2019].calls, ["b1"])

    def test_balanced_resume_with_different_year_range_is_refused(self):
        pages = {2018: {"*": page([work(1)], None)}}
        self.run_balanced(pages, [(2018, 1)])
        with self.assertRaises(SourceError) as ctx:
            self.run_balanced(pages, [(2018, 1), (2019, 1)])
        self.assertEqual(ctx.exception.code, "FETCH_STATE_MISMATCH")

    def test_balanced_refuses_single_cursor_state_dir(self):
        fc.fetch_to_jsonl(FakeApi(three_pages()), self.out, count=2, fingerprint="fp", sleep=lambda s: None)
        with self.assertRaises(SourceError) as ctx:
            self.run_balanced({2018: {"*": page([work(1)], None)}}, [(2018, 1)])
        self.assertEqual(ctx.exception.code, "FETCH_STATE_MISMATCH")

    def test_balanced_larger_quota_on_resume_continues_same_bucket(self):
        pages = {2018: {"*": page([work(1), work(2)], "a1"), "a1": page([work(3), work(4)], None)}}
        self.run_balanced(pages, [(2018, 2)])
        # larger quota on resume continues the same bucket
        api = self.run_balanced(pages, [(2018, 4)])
        self.assertEqual(api, 4)
        self.assertEqual(self.ids(), [f"10.1000/x{i}" for i in range(1, 5)])


class ManifestTests(unittest.TestCase):
    def test_connection_reset_is_retryable_network_error(self):
        # 2026-12-25 实测：读到一半被对端 reset 抛 ConnectionResetError（OSError），必须按可重试网络错误处理
        import urllib.request
        from unittest import mock

        def boom(req, timeout=None):
            raise ConnectionResetError(10054, "remote reset")

        with mock.patch.object(urllib.request, "urlopen", side_effect=boom):
            fetch = fc.http_fetch_factory({"mailto": "x@y.z"}, pause=0)
            with self.assertRaises(SourceError) as ctx:
                fetch("*")
        self.assertEqual(ctx.exception.code, "SOURCE_NETWORK")
        self.assertTrue(ctx.exception.retryable)

    def test_manifest_is_accepted_by_the_loader_and_defaults_to_unapproved(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            api = FakeApi(three_pages())
            fc.fetch_to_jsonl(api, tmp, count=100, fingerprint="fp", sleep=lambda s: None)
            manifest = fc.build_manifest(tmp / "papers.jsonl", approved=False, acquired_at="2026-12-25T00:00:00Z")
            (tmp / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            loaded = load_manifest(tmp / "manifest.json")
            self.assertEqual(len(loaded.sources), 1)
            self.assertEqual(loaded.sources[0].id, "crossref")
            self.assertEqual(loaded.sources[0].work_type, "paper")
            self.assertFalse(loaded.sources[0].approved)
            self.assertFalse(loaded.sources[0].is_simulated)
            self.assertEqual(loaded.sources[0].acquired_at, "2026-12-25T00:00:00Z")
            self.assertEqual(manifest["sources"][0]["url"], "https://api.crossref.org/works")
            self.assertTrue(fc.build_manifest(tmp / "papers.jsonl", approved=True)["sources"][0]["approved"])

    def test_main_refuses_without_mailto(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as ctx:
            fc.main(["--out", tmp, "--count", "1000", "--mailto", ""])
        self.assertEqual(ctx.exception.code, 2)



class IncrementalTests(unittest.TestCase):
    def run_main(self, args, api):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(fc, "http_fetch_factory", return_value=api), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fc.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_incremental_params_use_deposited_date_window(self):
        window = {"mode": "incremental", "watermark": "2026-12-20T10:00:00Z", "since": "2026-12-13",
                  "until": "2026-12-28", "until_at": "2026-12-28T00:00:00Z", "overlap_days": 7}
        params = fc.incremental_params(window)
        self.assertEqual(params["filter"], "type:journal-article,from-deposited-date:2026-12-13,"
                                           "until-deposited-date:2026-12-28")
        self.assertEqual(params["rows"], fc.PER_PAGE)
        self.assertNotIn("mailto", params)
        self.assertEqual(fc.incremental_params(window, mailto="a@b.c")["mailto"], "a@b.c")
        later = fc.incremental_params({**window, "until": "2026-12-29"})
        self.assertNotEqual(fc.params_fingerprint(params), fc.params_fingerprint(later))

    def test_build_manifest_records_incremental_window(self):
        window = {"mode": "incremental", "watermark": "2026-12-20T10:00:00Z", "since": "2026-12-13",
                  "until": "2026-12-28", "until_at": "2026-12-28T00:00:00Z", "overlap_days": 7}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "papers.jsonl"
            path.write_text("", encoding="utf-8")
            manifest = fc.build_manifest(path, approved=False, acquired_at=window["until_at"], incremental=window)
            self.assertEqual(manifest["sources"][0]["incremental"], window)
            self.assertEqual(manifest["sources"][0]["acquired_at"], "2026-12-28T00:00:00Z")
            self.assertNotIn("incremental", fc.build_manifest(path, approved=False)["sources"][0])

    def test_main_incremental_with_since_writes_manifest_and_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            code, out, err = self.run_main(
                ["--out", str(tmp), "--count", "100", "--mailto", "a@b.c", "--incremental",
                 "--since", "2026-12-20T10:00:00Z", "--until", "2026-12-28T00:00:00Z", "--overlap-days", "7"],
                FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            window = {"mode": "incremental", "watermark": "2026-12-20T10:00:00Z", "since": "2026-12-13",
                      "until": "2026-12-28", "until_at": "2026-12-28T00:00:00Z", "overlap_days": 7}
            manifest = json.loads((tmp / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sources"][0]["acquired_at"], "2026-12-28T00:00:00Z")
            self.assertEqual(manifest["sources"][0]["incremental"], window)
            self.assertFalse(manifest["sources"][0]["approved"])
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
            conn.execute("INSERT INTO watermark VALUES ('crossref','2026-12-20T10:00:00Z','T1',1,1.0)")
            conn.commit()
            conn.close()
            out = tmp / "out"
            code, _, err = self.run_main(
                ["--out", str(out), "--count", "100", "--mailto", "a@b.c", "--db", str(db),
                 "--until", "2026-12-28T00:00:00Z", "--overlap-days", "3"], FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sources"][0]["incremental"]["watermark"], "2026-12-20T10:00:00Z")
            self.assertEqual(manifest["sources"][0]["incremental"]["since"], "2026-12-17")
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
            code, _, err = self.run_main(["--out", str(tmp / "out"), "--count", "100", "--mailto", "a@b.c",
                                          "--db", str(db), "--until", "2026-12-28T00:00:00Z"], api)
            self.assertEqual(code, 1)
            self.assertIn("INCREMENTAL_WATERMARK_MISSING", err)
            self.assertEqual(api.calls, [])

    def test_incremental_and_balanced_are_mutually_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as ctx:
            fc.main(["--out", tmp, "--mailto", "a@b.c", "--balanced", "--incremental",
                     "--since", "2026-12-20T10:00:00Z"])
        self.assertEqual(ctx.exception.code, 2)

    def test_incremental_resume_reuses_window_and_refuses_changed_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            base = ["--out", str(tmp), "--mailto", "a@b.c", "--incremental",
                    "--since", "2026-12-20T10:00:00Z", "--until", "2026-12-28T00:00:00Z"]
            code, _, err = self.run_main(base + ["--count", "2"], FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            self.assertEqual(len((tmp / "papers.jsonl").read_text(encoding="utf-8").splitlines()), 2)
            # 续抓：同窗口、更大 count，从游标 c1 继续，窗口与 acquired_at 不变
            code, _, err = self.run_main(base + ["--count", "100"], FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            self.assertEqual(len((tmp / "papers.jsonl").read_text(encoding="utf-8").splitlines()), 6)
            manifest = json.loads((tmp / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sources"][0]["acquired_at"], "2026-12-28T00:00:00Z")
            # 不同 --until 续抓同一目录被拒绝，且不发请求
            api = FakeApi(three_pages())
            code, _, err = self.run_main(["--out", str(tmp), "--mailto", "a@b.c", "--incremental",
                                          "--since", "2026-12-20T10:00:00Z", "--until", "2026-12-29T00:00:00Z",
                                          "--count", "100"], api)
            self.assertEqual(code, 1)
            self.assertIn("FETCH_STATE_MISMATCH", err)
            self.assertEqual(api.calls, [])

    def test_progress_file_never_contains_the_mailto_in_incremental_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            code, _, err = self.run_main(["--out", str(tmp), "--count", "100", "--mailto", "secret@example.com",
                                          "--incremental", "--since", "2026-12-20T10:00:00Z",
                                          "--until", "2026-12-28T00:00:00Z"], FakeApi(three_pages()))
            self.assertEqual(code, 0, err)
            for p in tmp.iterdir():
                self.assertNotIn(b"secret@example.com", p.read_bytes())



class IncrementalLoopTests(EtlTestCase):
    """水位驱动增量抓取闭环：发布推进水位 -> 下一次增量从 ETL 水位读取 -> 发布再推进。"""

    def fetch_run(self, out, args, api, captured=None):
        def factory(params, pause=0):
            if captured is not None:
                captured.append(dict(params))
            return api
        with mock.patch.object(fc, "http_fetch_factory", side_effect=factory), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = fc.main(["--out", str(out), "--mailto", "a@b.c"] + args)
        self.assertEqual(code, 0)

    def test_published_watermark_drives_next_incremental_fetch(self):
        out1, out2 = self.dir / "run1", self.dir / "run2"
        self.fetch_run(out1, ["--count", "100", "--incremental", "--since", "2026-12-01T00:00:00Z",
                              "--until", "2026-12-20T00:00:00Z", "--approve"],
                       FakeApi({"*": page([work(1), work(2)], None)}))
        _, result = self.run_all(out1 / "manifest.json", key="k1")
        self.assertEqual(result, "SUCCEEDED")
        self.assertEqual(self.sched.watermarks()["crossref"]["watermark"], "2026-12-20T00:00:00Z")
        captured = []
        self.fetch_run(out2, ["--count", "100", "--db", self.db, "--until", "2026-12-28T00:00:00Z",
                              "--overlap-days", "3", "--approve"],
                       FakeApi({"*": page([work(3)], None)}), captured)
        self.assertEqual(captured[0]["filter"], "type:journal-article,from-deposited-date:2026-12-17,"
                                                "until-deposited-date:2026-12-28")
        manifest = json.loads((out2 / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["sources"][0]["incremental"]["watermark"], "2026-12-20T00:00:00Z")
        _, result = self.run_all(out2 / "manifest.json", key="k2")
        self.assertEqual(result, "SUCCEEDED")
        self.assertEqual(self.sched.watermarks()["crossref"]["watermark"], "2026-12-28T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
