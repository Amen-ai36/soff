"""SPEC-M7-RESOLVE §3 / AC07-15：管理员合并、撤销合并（重定向）与拆分（B-C12 未实现部分）。"""
import json
import unittest

from etl_b.governance import GovernanceError, merge_works, redirect_target, split_work, undo_merge
from etl_b.pipeline import public_works
from etl_b.tests.helpers import EtlTestCase, paper, write_manifest, write_source


class GovernanceTests(EtlTestCase):
    def setUp(self):
        super().setUp()
        rows = [paper("A1", "Alpha", "10.1000/a"), paper("B1", "Beta", "10.1000/b"),
                paper("D1", "Yankee"), paper("N1", "No Key")]
        other = [paper("Q1", "Alpha", "10.1000/a")]
        third = [paper("Y1", "Yankee", "10.1000/y")]
        self.run_all(write_manifest(self.dir, [write_source(self.dir, "papers", rows),
                                               write_source(self.dir, "other", other),
                                               write_source(self.dir, "third", third)]))
        works = {r["source_record_id"]: r["work_id"]
                 for r in self.rows("SELECT source_record_id, work_id FROM observation WHERE disposition='valid'")}
        self.wa, self.wb, self.wd, self.wn, self.wq, self.wy = (
            works["A1"], works["B1"], works["D1"], works["N1"], works["Q1"], works["Y1"])
        self.conn = self.sched.conn

    def active_ids(self):
        return {r["work_id"] for r in self.rows("SELECT work_id FROM work WHERE active=1")}

    def registry(self):
        return {(r["ns"], r["value"]): r["work_id"] for r in self.rows("SELECT * FROM id_registry")}

    def obs_work(self, source, rid):
        return self.rows("SELECT work_id, withdrawn FROM observation WHERE source=? AND source_record_id=?",
                         source, rid)[0]["work_id"]

    def test_merge_moves_observations_ids_and_records_redirect(self):
        merge_id = merge_works(self.conn, self.wa, self.wd, "admin", "同一成果重复登记")
        self.assertEqual(self.obs_work("papers", "D1"), self.wa)
        reg = self.registry()
        self.assertEqual(reg[("src:papers", "D1")], self.wa)
        self.assertEqual(reg[("doi", "10.1000/a")], self.wa)
        self.assertNotIn(self.wd, self.active_ids())
        self.assertIn(self.wa, self.active_ids())
        self.assertEqual(redirect_target(self.conn, self.wd), self.wa)
        self.assertEqual(redirect_target(self.conn, self.wa), self.wa)
        self.assertNotIn(self.wd, {w["work_id"] for w in public_works(self.conn)})
        log = self.rows("SELECT * FROM work_merge_log WHERE id=?", merge_id)[0]
        self.assertEqual((log["survivor_id"], log["merged_id"], log["operator"]), (self.wa, self.wd, "admin"))
        self.assertEqual(json.loads(log["moved_observations"]), [["papers", "D1"]])
        self.assertEqual(json.loads(log["moved_ids"]), [["src:papers", "D1"]])

    def test_merge_refuses_conflicting_strong_ids_without_changes(self):
        before = self.registry()
        with self.assertRaises(GovernanceError) as ctx:
            merge_works(self.conn, self.wa, self.wb, "admin", "冲突")
        self.assertEqual(ctx.exception.code, "STRONG_ID_CONFLICT")
        self.assertEqual(self.registry(), before)
        self.assertEqual({self.wa, self.wb} - self.active_ids(), set())
        self.assertEqual(self.rows("SELECT * FROM work_merge_log"), [])

    def test_merge_requires_operator_and_reason(self):
        for operator, reason in (("", "r"), ("admin", " ")):
            with self.assertRaises(GovernanceError) as ctx:
                merge_works(self.conn, self.wa, self.wd, operator, reason)
            self.assertEqual(ctx.exception.code, "AUDIT_REQUIRED")
        with self.assertRaises(GovernanceError) as ctx:
            merge_works(self.conn, self.wa, "W99999999", "admin", "r")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")

    def test_undo_merge_restores_works_ids_and_audit(self):
        merge_id = merge_works(self.conn, self.wa, self.wd, "admin", "误合并")
        undo_merge(self.conn, merge_id, "admin", "复核后撤销")
        self.assertEqual(self.obs_work("papers", "D1"), self.wd)
        reg = self.registry()
        self.assertEqual(reg[("src:papers", "D1")], self.wd)
        self.assertEqual(reg[("doi", "10.1000/a")], self.wa)
        self.assertTrue({self.wa, self.wd} <= self.active_ids())
        self.assertEqual(redirect_target(self.conn, self.wd), self.wd)
        log = self.rows("SELECT * FROM work_merge_log WHERE id=?", merge_id)[0]
        self.assertIsNotNone(log["undone_at"])
        self.assertEqual((log["undone_by"], log["undo_reason"]), ("admin", "复核后撤销"))
        with self.assertRaises(GovernanceError) as ctx:
            undo_merge(self.conn, merge_id, "admin", "再次撤销")
        self.assertEqual(ctx.exception.code, "ALREADY_UNDONE")

    def test_undo_merge_refuses_when_later_records_depend_on_moved_id(self):
        merge_id = merge_works(self.conn, self.wd, self.wy, "admin", "合并无强键与有 DOI 成果")
        self.assertEqual(self.registry()[("doi", "10.1000/y")], self.wd)
        # 合并后又有新记录经 doi 10.1000/y 并入存续成果：此时撤销会把该 ID 的归属拆散
        src_c = write_source(self.dir, "more", [paper("M1", "Yankee", "10.1000/y")])
        self.run_all(write_manifest(self.dir, [src_c], name="m-more.json"), key="k-more")
        self.assertEqual(self.obs_work("more", "M1"), self.wd)
        with self.assertRaises(GovernanceError) as ctx:
            undo_merge(self.conn, merge_id, "admin", "撤销")
        self.assertEqual(ctx.exception.code, "STATE_CHANGED")
        self.assertEqual(self.obs_work("third", "Y1"), self.wd)
        self.assertEqual(self.registry()[("doi", "10.1000/y")], self.wd)

    def test_split_separates_observations_and_allocates_new_id(self):
        merge_works(self.conn, self.wa, self.wd, "admin", "合并")
        new_id = split_work(self.conn, self.wa, [("papers", "D1")], "admin", "复核后拆分为两个成果")
        self.assertNotIn(new_id, (self.wa, self.wd))
        self.assertEqual(self.obs_work("papers", "D1"), new_id)
        self.assertEqual(self.obs_work("papers", "A1"), self.wa)
        self.assertEqual(self.obs_work("other", "Q1"), self.wa)
        reg = self.registry()
        self.assertEqual(reg[("src:papers", "D1")], new_id)
        self.assertEqual(reg[("doi", "10.1000/a")], self.wa)
        self.assertTrue({self.wa, new_id} <= self.active_ids())
        self.assertEqual({w["work_id"] for w in public_works(self.conn)} & {self.wa, new_id},
                         {self.wa, new_id})
        log = self.rows("SELECT * FROM work_split_log ORDER BY id DESC")[0]
        self.assertEqual((log["source_work_id"], log["new_work_id"], log["operator"]),
                         (self.wa, new_id, "admin"))
        self.assertEqual(json.loads(log["moved_observations"]), [["papers", "D1"]])

    def test_split_refuses_shared_strong_id(self):
        # A1（papers）与 Q1（other）因相同 DOI 自动合并为同一成果，共享强标识不能拆分
        self.assertEqual(self.wa, self.wq)
        with self.assertRaises(GovernanceError) as ctx:
            split_work(self.conn, self.wa, [("other", "Q1")], "admin", "尝试拆分")
        self.assertEqual(ctx.exception.code, "SHARED_STRONG_ID")
        self.assertEqual(self.obs_work("other", "Q1"), self.wa)

    def test_split_requires_records_in_work(self):
        with self.assertRaises(GovernanceError) as ctx:
            split_work(self.conn, self.wa, [("papers", "B1")], "admin", "不属于该成果")
        self.assertEqual(ctx.exception.code, "RECORD_NOT_IN_WORK")
        with self.assertRaises(GovernanceError) as ctx:
            split_work(self.conn, self.wa, [], "admin", "空")
        self.assertEqual(ctx.exception.code, "RECORD_NOT_IN_WORK")

    def test_split_works_for_observation_without_cross_record_strong_id(self):
        merge_works(self.conn, self.wa, self.wn, "admin", "合并无强键成果")
        new_id = split_work(self.conn, self.wa, [("papers", "N1")], "admin", "拆回")
        self.assertEqual(self.obs_work("papers", "N1"), new_id)
        self.assertEqual(self.registry()[("src:papers", "N1")], new_id)
        self.assertEqual(self.obs_work("papers", "A1"), self.wa)


if __name__ == "__main__":
    unittest.main()
