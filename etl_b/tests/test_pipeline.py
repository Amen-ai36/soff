"""端到端与故障注入测试，对应设计稿 03 的 B-C01～B-C17（逐项映射见 etl_b/README.md）。"""
import hashlib
import json
import unittest
from types import SimpleNamespace

from etl_b.pipeline import _resolve, approve_title, ledger_errors, public_works
from etl_b.sources import MAX_LINE_CHARS, SourceError, digest, load_manifest
from etl_b.store import dumps
from etl_b.tasks import MAX_AUTO_RETRIES, TaskError
from etl_b.tests.helpers import EtlTestCase, paper, write_csv_source, write_manifest, write_source


def basic_rows():
    return [
        paper("P1", "Graph Learning", "10.1000/a", authors=[
            {"name": "示例作者", "orcid": "0000-0002-1825-0097",
             "institutions": [{"name": "北方示例大学"}]}]),
        paper("P2", " graph   learning ", "https://doi.org/10.1000/A", year=2020),   # 与 P1 同 DOI → 合并
        paper("P3", "Other Work", "10.1000/b", citation_count=0),
        paper("P4", "", "10.1000/c"),                                                 # 空标题 → 隔离
        paper("P5", "Bad DOI", "oops"),                                               # 非法 DOI → 隔离
        paper("P6", "No Strong Key"),                                                 # 无强键 → 新成果
    ]


class PipelineTests(EtlTestCase):
    def manifest(self, rows=None, **source_kwargs):
        src = write_source(self.dir, "papers", rows if rows is not None else basic_rows(), **source_kwargs)
        return write_manifest(self.dir, [src], aliases={"北方示例大学": "I-NORTH"})

    def test_end_to_end_counts_and_ledger(self):
        task_id, result = self.run_all(self.manifest())
        self.assertEqual(result, "SUCCEEDED")
        task = self.sched.get(task_id)
        c = task["counts"]
        self.assertEqual((c["read"], c["valid"], c["quarantine"], c["filtered"]), (6, 4, 2, 0))
        self.assertEqual((c["new"], c["duplicate"], c["updated"], c["unchanged"]), (3, 1, 0, 0))
        self.assertEqual(ledger_errors(c), [])
        self.assertEqual(task["stage"], "published")
        self.assertEqual(len(self.rows("SELECT * FROM work WHERE active=1")), 3)          # 按成果 ID 去重
        self.assertEqual({r["reasons"] for r in self.rows("SELECT reasons FROM quarantine")},
                         {'["EMPTY_TITLE"]', '["INVALID_DOI"]'})

    def test_duplicate_merges_evidence_and_keeps_source_values(self):
        self.run_all(self.manifest())
        works = self.rows("SELECT work_id FROM observation WHERE source_record_id IN ('P1','P2')")
        self.assertEqual(len({w["work_id"] for w in works}), 1)

    def test_author_and_institution_resolution(self):
        self.run_all(self.manifest())
        work = self.rows("SELECT fields FROM work WHERE title_key='graph learning'")[0]
        author = json.loads(work["fields"])["authors"][0]
        self.assertEqual(author["identity"], "strong")
        self.assertEqual(author["institutions"][0]["institution_id"], "I-NORTH")

    def test_same_name_authors_without_evidence_stay_separate(self):
        rows = [paper("A", "Alpha", "10.1000/a", authors=[{"name": "示例作者"}]),
                paper("B", "Beta", "10.1000/b", authors=[{"name": "示例作者"}])]
        self.run_all(self.manifest(rows))
        ids = {json.loads(w["fields"])["authors"][0]["scholar_id"] for w in self.rows("SELECT fields FROM work")}
        self.assertEqual(len(ids), 2)

    def test_unapproved_source_is_filtered_not_public(self):          # B-C09 权限闸门
        task_id, result = self.run_all(self.manifest(approved=False))
        c = self.sched.get(task_id)["counts"]
        self.assertEqual((c["filtered"], c["valid"]), (4, 0))
        self.assertEqual(public_works(self.sched.conn), [])

    def test_public_fields_follow_display_whitelist(self):
        self.run_all(self.manifest(display_fields=["title"]))
        item = public_works(self.sched.conn)[0]
        self.assertEqual(set(item) - {"work_id", "type", "simulated"}, {"title"})

    def test_simulated_flag_is_preserved_and_counted_separately(self):
        self.run_all(self.manifest(simulated=True))
        version = self.rows("SELECT * FROM data_version WHERE status='active'")[0]
        self.assertEqual((version["canonical_real"], version["canonical_simulated"]), (0, 3))

    def test_strong_conflict_goes_to_review_not_overwrite(self):     # B-C10
        rows = [paper("A", "Same Title", "10.1000/x", doi_alt="1"),
                {**paper("B", "Totally Different Title", "10.1000/x")}]
        task_id, _ = self.run_all(self.manifest(rows))
        c = self.sched.get(task_id)["counts"]
        self.assertEqual((c["review"], c["new"]), (1, 1))
        reviews = self.rows("SELECT * FROM review WHERE kind='title_conflict'")
        self.assertEqual(len(reviews), 1)
        self.assertEqual(len(self.rows("SELECT * FROM work WHERE active=1")), 1)
        detail = json.loads(reviews[0]["detail"])                    # §2.1 复核记录含整簇与冲突明细
        self.assertEqual(detail["cluster"], json.loads(reviews[0]["work_ids"]))
        self.assertEqual(detail["conflicts"], {})
        self.assertEqual(detail["strong"], {"doi": "10.1000/x", "src:papers": "B"})

    def test_weak_match_only_proposes(self):
        rows = [paper("A", "Shared Title", "10.1000/a", authors=[{"name": "Zed"}]),
                paper("B", "Shared Title", "10.1000/b", authors=[{"name": "Zed"}])]
        self.run_all(self.manifest(rows))
        self.assertEqual(len(self.rows("SELECT * FROM work WHERE active=1")), 2)
        self.assertEqual(len(self.rows("SELECT * FROM review WHERE kind='weak_match'")), 1)

    def test_stable_ids_across_order_and_rerun(self):                # B-C12
        self.run_all(self.manifest())
        first = {r["source_record_id"]: r["work_id"] for r in self.rows("SELECT * FROM observation WHERE disposition='valid'")}
        manifest2 = self.manifest(list(reversed(basic_rows())))
        self.run_all(manifest2, key="k2")
        second = {r["source_record_id"]: r["work_id"] for r in self.rows("SELECT * FROM observation WHERE disposition='valid'")}
        self.assertEqual(first, second)

    def test_bad_row_is_quarantined_with_locator(self):
        src = write_source(self.dir, "papers", [paper("P1", "OK", "10.1000/a")])
        path = self.dir / "papers.jsonl"
        text = path.read_text(encoding="utf-8") + "{not json\n"
        path.write_text(text, encoding="utf-8")
        import hashlib
        src["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        task_id, _ = self.run_all(write_manifest(self.dir, [src]))
        row = self.rows("SELECT * FROM quarantine")[0]
        self.assertEqual((row["locator"], row["reasons"]), ("papers#2", '["BAD_ROW"]'))


class SourceContractTests(EtlTestCase):
    def test_hash_mismatch_fails_not_retried(self):                  # B-C02
        src = write_source(self.dir, "papers", basic_rows())
        manifest = write_manifest(self.dir, [src])
        task_id = self.sched.create("admin", str(manifest), request_key="k")
        (self.dir / "papers.jsonl").write_text('{"id":"x"}\n', encoding="utf-8")
        self.assertEqual(self.sched.work_once(), "FAILED")
        task = self.sched.get(task_id)
        self.assertEqual((task["status"], task["error_code"], task["auto_retries"]),
                         ("FAILED", "SOURCE_CONTRACT_MISMATCH", 0))
        self.assertEqual(self.rows("SELECT * FROM data_version"), [])

    def test_csv_source_reads_coerces_and_isolates_bad_rows(self):      # B-C01
        header = ["id", "title", "year", "doi"]
        lines = ["C1,CSV Paper One,2021,10.1000/csv.1",
                 "C2,CSV Paper Two,,10.1000/csv.2",
                 "C3,Too,Many,Cols,Here,Extra"]
        src = write_csv_source(self.dir, "csvsrc", header, lines, bom=False)
        manifest = write_manifest(self.dir, [src])
        task_id, result = self.run_all(manifest)
        self.assertEqual(result, "SUCCEEDED")
        counts = self.sched.get(task_id)["counts"]
        self.assertEqual(ledger_errors(counts), [])
        self.assertEqual(counts["read"], 3)
        self.assertEqual(counts["new"], 2)
        self.assertEqual(counts["quarantine"], 1)

    def test_oversized_line_is_quarantined_without_parsing(self):         # 超大输入
        src = write_source(self.dir, "papers", basic_rows())
        path = self.dir / "papers.jsonl"
        big = '{"id":"BIG","title":"' + "x" * (MAX_LINE_CHARS + 10) + '"}\n'
        path.write_text(path.read_text(encoding="utf-8") + big, encoding="utf-8")
        src["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        task_id, result = self.run_all(write_manifest(self.dir, [src]))
        self.assertEqual(result, "SUCCEEDED")
        counts = self.sched.get(task_id)["counts"]
        self.assertEqual(ledger_errors(counts), [])
        self.assertEqual((counts["read"], counts["quarantine"]), (7, 3))   # 基础数据已有 P4、P5 两条隔离

    def test_invalid_utf8_fails_contract_not_retried(self):               # 坏编码
        src = write_source(self.dir, "papers", basic_rows())
        path = self.dir / "papers.jsonl"
        path.write_bytes(path.read_bytes() + b'{"id":"X","title":"\xff\xfe bad"}\n')
        src["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        task_id, result = self.run_all(write_manifest(self.dir, [src]))
        self.assertEqual(result, "FAILED")
        task = self.sched.get(task_id)
        self.assertEqual((task["error_code"], task["auto_retries"]), ("SOURCE_CONTRACT_MISMATCH", 0))

    def test_utf8_bom_is_accepted_in_csv(self):
        src = write_csv_source(self.dir, "bom", ["id", "title", "year", "doi"],
                               ["B1,Bom Paper,2020,10.1000/bom.1"], bom=True)
        task_id, result = self.run_all(write_manifest(self.dir, [src]))
        self.assertEqual((result, self.sched.get(task_id)["counts"]["new"]), ("SUCCEEDED", 1))

    def test_source_rows_works_on_python_310(self):
        """服务器为 Python 3.10：SpooledTemporaryFile 在 3.11 前没有 readable()，TextIOWrapper 需要它。"""
        import io
        from etl_b.sources import _SpooledTemp, source_rows
        src = write_source(self.dir, "papers", [paper("P1", "Compat", "10.1000/compat")])
        manifest = load_manifest(write_manifest(self.dir, [src]))
        with _SpooledTemp(max_size=1024) as spool:
            self.assertTrue(spool.readable() and spool.writable() and spool.seekable())
        with _SpooledTemp(max_size=1024) as spool:
            spool.write(b"a\n")
            spool.seek(0)
            with io.TextIOWrapper(spool, encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(list(stream), ["a\n"])
        self.assertEqual(sum(1 for _ in source_rows(manifest.sources[0])), 1)

    def test_csv_bad_header_fails_contract(self):
        src = write_csv_source(self.dir, "nohdr", ["title", "year"], ["A,2020"])
        manifest = write_manifest(self.dir, [src])
        task_id, result = self.run_all(manifest)
        self.assertEqual(result, "FAILED")
        self.assertEqual(self.sched.get(task_id)["error_code"], "SOURCE_CONTRACT_MISMATCH")

    def test_policy_blocked_source_cannot_create_task(self):
        src = write_source(self.dir, "papers", basic_rows())
        src["policy"]["collect"] = False
        with self.assertRaises(SourceError) as ctx:
            self.sched.create("admin", str(write_manifest(self.dir, [src])), request_key="k")
        self.assertEqual(ctx.exception.code, "SOURCE_POLICY_BLOCKED")

    def test_manifest_rejects_http_and_path_escape(self):
        for mutate in (lambda s: s.update(url="http://example.invalid/x"),
                       lambda s: s.update(path="../escape.jsonl"),
                       lambda s: s["policy"].update(display_fields=["title", "nope"]),
                       lambda s: s["policy"].update(store_fields=["year"])):
            with self.subTest():
                src = write_source(self.dir, "papers", basic_rows())
                mutate(src)
                with self.assertRaises(SourceError):
                    load_manifest(write_manifest(self.dir, [src]))

    def test_non_admin_is_forbidden(self):
        manifest = write_manifest(self.dir, [write_source(self.dir, "papers", basic_rows())])
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("u", str(manifest), request_key="k", is_admin=False)
        self.assertEqual(ctx.exception.status, 403)


class TaskControlTests(EtlTestCase):
    def setUp(self):
        super().setUp()
        src = write_source(self.dir, "papers", [paper(f"P{i}", f"Title {i}", f"10.1000/{i}") for i in range(10)])
        self.manifest = write_manifest(self.dir, [src])

    def test_idempotent_create_and_conflicts(self):                  # B-C04
        first = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        self.assertEqual(self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3), first)
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(self.manifest), request_key="k", batch_size=4)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "IDEMPOTENCY_CONFLICT"))
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(self.manifest), request_key="other", batch_size=3)
        self.assertEqual(ctx.exception.code, "SCOPE_BUSY")

    def test_scope_released_after_terminal_state(self):
        task_id, result = self.run_all(self.manifest, batch_size=3)
        self.assertEqual(result, "SUCCEEDED")
        self.assertTrue(self.sched.create("admin", str(self.manifest), request_key="again"))

    def test_lease_takeover_and_stale_writer_rejected(self):         # B-C05
        task_id = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        claimed = self.sched.claim()
        self.assertEqual(self.sched.run_task(*claimed, stop_after_batches=1), "RUNNING")
        self.assertEqual(self.sched.get(task_id)["checkpoint"], 3)
        self.clock.now += 100                                         # 租约过期
        other = self.scheduler("B")
        claimed_b = other.claim()
        self.assertEqual(claimed_b[0], task_id)
        self.assertGreater(claimed_b[1], claimed[1])
        self.assertEqual(self.sched.run_task(*claimed), "STALE")      # 旧执行者被拒绝
        self.assertEqual(other.run_task(*claimed_b), "SUCCEEDED")
        c = other.get(task_id)["counts"]
        self.assertEqual((c["read"], c["new"]), (10, 10))             # 不重复计账
        self.assertEqual(len(self.rows("SELECT * FROM work")), 10)

    def test_crash_before_commit_redoes_batch(self):
        task_id = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        with self.assertRaises(RuntimeError):
            self.sched.run_task(*self.sched.claim(), fail_before_commit=2)
        self.assertEqual(self.sched.get(task_id)["checkpoint"], 3)    # 第 2 批整批回滚
        self.assertEqual(len(self.rows("SELECT * FROM observation")), 3)
        self.clock.now += 100
        other = self.scheduler("B")
        self.assertEqual(other.run_task(*other.claim()), "SUCCEEDED")
        self.assertEqual(other.get(task_id)["counts"]["new"], 10)

    def test_crash_after_commit_returns_original_receipt(self):
        task_id = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        with self.assertRaises(RuntimeError):
            self.sched.run_task(*self.sched.claim(), fail_after_commit=2)
        self.assertEqual(self.sched.get(task_id)["checkpoint"], 6)
        self.clock.now += 100
        other = self.scheduler("B")
        self.assertEqual(other.run_task(*other.claim()), "SUCCEEDED")
        c = other.get(task_id)["counts"]
        self.assertEqual((c["read"], c["new"]), (10, 10))

    def test_stop_semantics(self):                                    # B-C06
        task_id = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        self.assertEqual(self.sched.stop(task_id), "STOPPED")         # PENDING 直接停止
        self.assertEqual(self.sched.stop(task_id), "STOPPED")
        self.assertIsNone(self.sched.claim())

    def test_stop_running_settles_at_batch_boundary(self):
        task_id = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        claimed = self.sched.claim()
        self.assertEqual(self.sched.stop(task_id), "STOPPING")
        self.assertEqual(self.sched.run_task(*claimed), "STOPPED")
        task = self.sched.get(task_id)
        self.assertEqual((task["status"], task["checkpoint"]), ("STOPPED", 3))
        self.assertEqual(self.rows("SELECT * FROM data_version"), [])  # 部分版本不会公开

    def test_stop_after_success_keeps_success(self):
        task_id, _ = self.run_all(self.manifest)
        self.assertEqual(self.sched.stop(task_id), "SUCCEEDED")
        self.assertEqual(self.sched.get(task_id)["status"], "SUCCEEDED")

    def test_stopped_cannot_retry_but_failed_can(self):               # B-C07
        task_id = self.sched.create("admin", str(self.manifest), request_key="k")
        self.sched.stop(task_id)
        with self.assertRaises(TaskError) as ctx:
            self.sched.retry(task_id)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "STOPPED_IS_TERMINAL"))
        src = write_source(self.dir, "p2", [paper("X", "x", "10.1000/x")])
        manifest2 = write_manifest(self.dir, [src], scope="s2", name="m2.json")
        failing = self.sched.create("admin", str(manifest2), request_key="k2")
        (self.dir / "p2.jsonl").write_text("changed\n", encoding="utf-8")
        self.assertEqual(self.sched.work_once(), "FAILED")
        (self.dir / "p2.jsonl").write_text(json.dumps(paper("X", "x", "10.1000/x")) + "\n", encoding="utf-8")
        self.assertEqual(self.sched.retry(failing), 2)
        self.assertEqual(self.sched.get(failing)["status"], "PENDING")
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        self.assertEqual(len(self.rows("SELECT * FROM task_run WHERE task_id=?", failing)) >= 4, True)

    def test_retry_requires_matching_expected_version(self):
        src = write_source(self.dir, "p2", [paper("X", "x", "10.1000/x")])
        manifest2 = write_manifest(self.dir, [src], scope="s2", name="m2.json")
        task_id = self.sched.create("admin", str(manifest2), request_key="k2")
        (self.dir / "p2.jsonl").write_text("changed\n", encoding="utf-8")
        self.sched.work_once()
        with self.assertRaises(TaskError) as ctx:
            self.sched.retry(task_id, expected_version=999)
        self.assertEqual(ctx.exception.code, "VERSION_CONFLICT")


class BackoffTests(EtlTestCase):
    def setUp(self):
        super().setUp()
        src = write_source(self.dir, "papers", [paper("P1", "T", "10.1000/a")])
        self.task_id = self.sched.create("admin", str(write_manifest(self.dir, [src])), request_key="k")

    def settle(self, exc):
        claimed = self.sched.claim()
        return self.sched._settle_error(self.task_id, claimed[1], exc)

    def test_retry_after_is_honored(self):                            # B-C03
        self.assertEqual(self.settle(SourceError("RATE", "429", retryable=True, retry_after=120)), "RETRY_WAIT")
        self.assertEqual(self.sched.get(self.task_id)["next_attempt_at"], self.clock.now + 120)
        self.assertIsNone(self.sched.claim())                         # 到期前零新请求
        self.clock.now += 119
        self.assertIsNone(self.sched.claim())
        self.clock.now += 2
        self.assertIsNotNone(self.sched.claim())

    def test_exponential_backoff_is_reproducible_and_capped(self):
        import random
        self.sched.rng = random.Random(7)
        delays = []
        for attempt in range(MAX_AUTO_RETRIES):
            self.assertEqual(self.settle(SourceError("NET", "timeout", retryable=True)), "RETRY_WAIT")
            delays.append(self.sched.get(self.task_id)["next_attempt_at"] - self.clock.now)
            self.clock.now += delays[-1] + 1
        for delay, base in zip(delays, (1, 2, 4, 8)):
            self.assertTrue(base <= delay <= base * 1.25, (delay, base))
        self.assertEqual(self.settle(SourceError("NET", "timeout", retryable=True)), "FAILED")   # 第 5 次转 FAILED

    def test_non_retryable_fails_immediately(self):
        self.assertEqual(self.settle(SourceError("AUTH", "401")), "FAILED")
        self.assertEqual(self.sched.get(self.task_id)["auto_retries"], 0)

    def test_stop_in_retry_wait(self):
        self.settle(SourceError("RATE", "429", retryable=True, retry_after=300))
        self.assertEqual(self.sched.stop(self.task_id), "STOPPED")


class IncrementalTests(EtlTestCase):
    def run_version(self, rows, key, version):
        src = write_source(self.dir, "papers", rows)
        manifest = write_manifest(self.dir, [src], version=version, name=f"m{version}.json")
        task_id = self.sched.create("admin", str(manifest), request_key=key)
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        return self.sched.get(task_id)["counts"]

    def base(self):
        return [paper("P1", "Manual Title", "10.1000/1"), paper("P2", "Stay", "10.1000/2"),
                paper("P3", "Will Withdraw", "10.1000/3"), paper("P4", "Plain", "10.1000/4")]

    def test_incremental_classification_and_idempotent_replay(self):  # B-C13
        self.run_version(self.base(), "v1", 1)
        work = self.rows("SELECT work_id FROM observation WHERE source_record_id='P1'")[0]["work_id"]
        approve_title(self.sched.conn, work, "Approved Title", "m7", "审核")
        rows2 = [paper("P1", "Source Changed Title", "10.1000/1"), paper("P2", "Stay", "10.1000/2"),
                 {"id": "P3", "deleted": True}, paper("P4", "Plain", "10.1000/4", citation_count=9),
                 paper("P5", "Brand New", "10.1000/5")]
        c = self.run_version(rows2, "v2", 2)
        self.assertEqual((c["new"], c["updated"], c["unchanged"], c["withdrawn"]), (1, 2, 1, 1))
        self.assertEqual(ledger_errors(c), [])
        fields = json.loads(self.rows("SELECT fields FROM work WHERE work_id=?", work)[0]["fields"])
        self.assertEqual(fields["title"], "Approved Title")           # 人工值保留
        self.assertEqual(len(self.rows("SELECT * FROM review WHERE kind='manual_title_conflict'")), 1)
        before = len(self.rows("SELECT * FROM work WHERE active=1"))
        c2 = self.run_version(rows2, "v2-replay", 3)                  # 完整重放
        self.assertEqual((c2["new"], c2["updated"]), (0, 0))
        self.assertEqual(len(self.rows("SELECT * FROM work WHERE active=1")), before)

    def test_missing_rows_are_not_deletions(self):
        self.run_version(self.base(), "v1", 1)
        self.run_version(self.base()[:2], "v2", 2)                    # P3、P4 本轮缺失
        self.assertEqual(len(self.rows("SELECT * FROM work WHERE active=1")), 4)

    def test_withdrawal_takes_effect_in_authoritative_view_immediately(self):   # B-C15
        self.run_version(self.base(), "v1", 1)
        self.run_version([{"id": "P3", "deleted": True}], "v2", 2)
        titles = {w["title"] for w in public_works(self.sched.conn)}
        self.assertNotIn("Will Withdraw", titles)
        active = self.rows("SELECT id FROM data_version WHERE status='active'")[0]["id"]
        self.assertNotIn("Will Withdraw", {w["title"] for w in public_works(self.sched.conn, active)})
        self.assertEqual(len(self.rows("SELECT * FROM data_version")), 2)

    def test_publish_swaps_versions_and_reconciles(self):             # B-C14 / B-C16
        self.run_version(self.base(), "v1", 1)
        self.run_version([paper("P9", "Later", "10.1000/9")], "v2", 2)
        versions = self.rows("SELECT status FROM data_version ORDER BY id")
        self.assertEqual([v["status"] for v in versions], ["superseded", "active"])
        active = self.rows("SELECT id FROM data_version WHERE status='active'")[0]["id"]
        snap = {r["work_id"] for r in self.rows("SELECT work_id FROM snapshot WHERE version_id=?", active)}
        auth = {r["work_id"] for r in self.rows("SELECT work_id FROM work WHERE active=1")}
        self.assertEqual(snap, auth)

    def test_snapshot_hash_and_public_match_reference_algorithm(self):
        rows = [paper("P1", "中文 标题 — Example", "10.1000/1", authors=[
            {"name": "示例作者", "orcid": "0000-0002-1825-0097", "institutions": []}]),
            paper("P2", "Plain", "10.1000/2")]
        self.run_version(rows, "v1", 1)
        active = self.rows("SELECT id,snapshot_hash,code FROM data_version WHERE status='active'")[0]
        works = self.sched.conn.execute("SELECT work_id,simulated,fields,public_fields FROM work "
                                        "WHERE active=1 ORDER BY work_id").fetchall()
        items = []
        for w in works:
            fields, public = json.loads(w["fields"]), json.loads(w["public_fields"])
            item = {"work_id": w["work_id"], "simulated": bool(w["simulated"])}
            item.update({k: fields[k] for k in public if k in fields})
            items.append((w["work_id"], dumps(item)))
        self.assertEqual(active["snapshot_hash"], digest(items))
        self.assertEqual(active["code"][-12:], active["snapshot_hash"][:12])
        snap = {r["work_id"]: r["public"] for r in
                self.rows("SELECT work_id,public FROM snapshot WHERE version_id=?", active["id"])}
        self.assertEqual(snap, dict(items))

    def test_public_works_limit_matches_full_view_prefix(self):
        self.run_version(self.base(), "v1", 1)
        everything = public_works(self.sched.conn)
        self.assertEqual(public_works(self.sched.conn, limit=2), everything[:2])
        active = self.rows("SELECT id FROM data_version WHERE status='active'")[0]["id"]
        snap_all = public_works(self.sched.conn, active)
        self.assertEqual(public_works(self.sched.conn, active, limit=2), snap_all[:2])
        self.assertEqual(public_works(self.sched.conn, limit=0), [])

    def test_stop_wins_over_publish(self):
        src = write_source(self.dir, "papers", self.base())
        task_id = self.sched.create("admin", str(write_manifest(self.dir, [src])), request_key="k", batch_size=100)
        claimed = self.sched.claim()
        self.sched.stop(task_id)
        self.assertEqual(self.sched.run_task(*claimed), "STOPPED")
        self.assertEqual(self.rows("SELECT * FROM data_version"), [])


class CountingTests(EtlTestCase):
    def test_batch_ledger_example_from_design(self):                  # B-C17 / 设计稿 02 §2.3 的批次账目
        rows = [paper(f"P{i}", f"T{i}", f"10.1000/{i}") for i in range(3)]
        rows += [paper("D1", "T0", "10.1000/0")]                         # duplicate
        rows += [paper("Q1", "", "10.1000/q1"), paper("Q2", "x", "bad")]  # quarantine 2
        src = write_source(self.dir, "papers", rows)
        task_id, _ = self.run_all(write_manifest(self.dir, [src]))
        c = self.sched.get(task_id)["counts"]
        self.assertEqual(c, {"read": 6, "valid": 4, "quarantine": 2, "filtered": 0, "review": 0, "withdrawn": 0,
                             "new": 3, "updated": 0, "unchanged": 0, "duplicate": 1})
        self.assertEqual(ledger_errors(c), [])


class ClusterConflictTests(EtlTestCase):
    """SPEC-M7-RESOLVE §2.1：簇级冲突接入管线（多强标识命名空间的登记数据）。"""

    def setUp(self):
        super().setUp()
        rows = [paper("A", "Alpha", "10.1000/a"), paper("B", "Beta", "10.1000/b"), paper("N", "Gamma")]
        self.run_all(write_manifest(self.dir, [write_source(self.dir, "papers", rows)]))
        works = {r["source_record_id"]: r["work_id"]
                 for r in self.rows("SELECT source_record_id, work_id FROM observation WHERE disposition='valid'")}
        self.w1, self.w2, self.wn = works["A"], works["B"], works["N"]
        self.source = SimpleNamespace(id="papers", work_type="paper")
        self.conn = self.sched.conn

    def add_id(self, ns, value, wid):
        self.conn.execute("INSERT INTO id_registry (ns,value,work_id) VALUES (?,?,?)", (ns, value, wid))

    def test_multi_work_bridge_with_conflict_reviews_whole_cluster(self):
        self.add_id("pmid", "p1", self.w1)
        self.add_id("pmid", "p2", self.w2)
        outcome = _resolve(self.conn, self.source, "C", {"doi": "10.1000/a", "pmid": "p2"}, "gamma")
        self.assertEqual(outcome[0], "review")
        self.assertEqual(outcome[2], "CLUSTER_CONFLICT")
        self.assertEqual(outcome[1], sorted([self.w1, self.w2]))
        self.assertEqual(outcome[3]["conflicts"],
                         {"doi": ["10.1000/a", "10.1000/b"], "pmid": ["p1", "p2"]})

    def test_multi_work_bridge_without_conflict_still_reviews(self):
        self.add_id("openalex", "X2", self.wn)
        outcome = _resolve(self.conn, self.source, "C", {"doi": "10.1000/a", "openalex": "X2"}, "gamma")
        self.assertEqual(outcome[0], "review")
        self.assertEqual(outcome[2], "CLUSTER_CONFLICT")
        self.assertEqual(outcome[1], sorted([self.w1, self.wn]))
        self.assertEqual(outcome[3]["conflicts"], {})

    def test_single_work_conflict_keeps_reason_and_reports_conflicts(self):
        self.add_id("pmid", "p1", self.w1)
        outcome = _resolve(self.conn, self.source, "X", {"doi": "10.1000/a", "pmid": "p9"}, "alpha")
        self.assertEqual(outcome[:3], ("review", [self.w1], "STRONG_ID_CONFLICT"))
        self.assertEqual(outcome[3]["conflicts"], {"pmid": ["p1", "p9"]})

    def test_single_work_without_conflict_merges(self):
        self.assertEqual(_resolve(self.conn, self.source, "X", {"doi": "10.1000/a"}, "alpha"),
                         ("merge", self.w1))
        self.assertEqual(_resolve(self.conn, self.source, "X", {"doi": "10.1000/a", "pmid": "p9"}, "alpha"),
                         ("merge", self.w1))

    def test_src_namespace_is_ignored_for_cluster(self):
        self.assertEqual(_resolve(self.conn, self.source, "X", {"src:other": self.w2}, "alpha"), ("new",))


class WatermarkTests(EtlTestCase):
    """SPEC-M7-INGEST §5 / AC07-22：成功水位只在发布成功后与 active 版本共同推进，检查点不是水位。"""

    def source(self, acquired_at, rows=None, name="papers"):
        src = write_source(self.dir, name, rows or [paper("P1", "Title", "10.1000/1")])
        src["acquired_at"] = acquired_at
        return src

    def active_version(self):
        rows = self.rows("SELECT id FROM data_version WHERE status='active'")
        return rows[0]["id"] if rows else None

    def test_publish_advances_watermark_with_active_version(self):
        manifest = write_manifest(self.dir, [self.source("2026-12-27T00:00:00Z")], name="m1.json")
        task_id = self.sched.create("admin", str(manifest), request_key="k1")
        self.assertEqual(self.sched.watermarks(), {})
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        wm = self.sched.watermarks()["papers"]
        self.assertEqual(wm["watermark"], "2026-12-27T00:00:00Z")
        self.assertEqual((wm["task_id"], wm["version_id"]), (task_id, self.active_version()))

    def test_checkpoint_and_stop_do_not_advance_watermark(self):
        rows = [paper("P1", "One", "10.1000/1"), paper("P2", "Two", "10.1000/2")]
        manifest = write_manifest(self.dir, [self.source("2026-12-27T00:00:00Z", rows)], name="m1.json")
        task_id = self.sched.create("admin", str(manifest), request_key="k1", batch_size=1)
        claimed = self.sched.claim()
        self.assertEqual(self.sched.run_task(*claimed, stop_after_batches=1), "RUNNING")
        task = self.sched.get(task_id)
        self.assertEqual((task["checkpoint"], task["batch_no"]), (1, 1))   # 检查点已保存
        self.assertEqual(self.sched.watermarks(), {})                       # 但水位未推进
        self.assertIsNone(self.active_version())
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")               # 续跑后发布
        self.assertEqual(self.sched.watermarks()["papers"]["watermark"], "2026-12-27T00:00:00Z")

        manifest2 = write_manifest(self.dir, [self.source("2026-12-28T00:00:00Z")], name="m2.json")
        self.sched.create("admin", str(manifest2), request_key="k2")
        claimed = self.sched.claim()
        self.sched.stop(claimed[0])
        self.assertEqual(self.sched.run_task(*claimed), "STOPPED")
        self.assertEqual(self.sched.watermarks()["papers"]["watermark"], "2026-12-27T00:00:00Z")

    def test_publish_failure_keeps_old_version_and_watermark_then_retry_advances(self):
        m1 = write_manifest(self.dir, [self.source("2026-12-27T00:00:00Z")], name="m1.json")
        self.sched.create("admin", str(m1), request_key="k1")
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        old_version = self.active_version()
        m2 = write_manifest(self.dir, [self.source("2026-12-28T00:00:00Z", [
            paper("P1", "Title", "10.1000/1"), paper("P2", "Second", "10.1000/2")])], name="m2.json")
        task_id = self.sched.create("admin", str(m2), request_key="k2")

        def boom():
            raise SourceError("PUBLISH_RECONCILE_FAILED", "injected")

        self.sched._snapshot_hash = boom
        try:
            self.assertEqual(self.sched.work_once(), "FAILED")
        finally:
            del self.sched._snapshot_hash
        self.assertEqual(self.active_version(), old_version)
        self.assertEqual(self.sched.watermarks()["papers"]["watermark"], "2026-12-27T00:00:00Z")
        self.assertEqual(self.sched.retry(task_id), 2)
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        self.assertNotEqual(self.active_version(), old_version)
        self.assertEqual(self.sched.watermarks()["papers"]["watermark"], "2026-12-28T00:00:00Z")

    def test_older_upper_bound_does_not_regress_watermark(self):
        self.sched.create("admin", str(write_manifest(self.dir, [self.source("2026-12-28T00:00:00Z")],
                                                      name="m1.json")), request_key="k1")
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        self.sched.create("admin", str(write_manifest(self.dir, [self.source("2026-12-27T00:00:00Z")],
                                                      name="m2.json")), request_key="k2")
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        self.assertEqual(self.sched.watermarks()["papers"]["watermark"], "2026-12-28T00:00:00Z")

    def test_watermarks_are_per_source(self):
        rows = [paper("P1", "One", "10.1000/1")]
        src_a = self.source("2026-12-27T00:00:00Z", rows, name="papers")
        src_b = self.source("2026-12-27T06:00:00Z", [paper("Q1", "Other", "10.1000/2")], name="other")
        manifest = write_manifest(self.dir, [src_a, src_b], name="m1.json")
        self.sched.create("admin", str(manifest), request_key="k1")
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        wm = self.sched.watermarks()
        self.assertEqual({k: v["watermark"] for k, v in wm.items()},
                         {"papers": "2026-12-27T00:00:00Z", "other": "2026-12-27T06:00:00Z"})


if __name__ == "__main__":
    unittest.main()
