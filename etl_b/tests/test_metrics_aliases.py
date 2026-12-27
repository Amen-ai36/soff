"""SPEC-M7-RESOLVE §5.1 机构 ROR 对照表与 §6.1 作者消歧指标的测试（合成数据，不联网）。"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from etl_b import aliases, metrics
from etl_b.tests.helpers import EtlTestCase, paper, write_manifest, write_source


class PairwisePrfTests(unittest.TestCase):
    def test_perfect_partition(self):
        out = metrics.pairwise_prf([("a", "1"), ("a", "1"), ("b", "2")])
        self.assertEqual((out["tp"], out["fp"], out["fn"]), (1, 0, 0))
        self.assertEqual((out["precision"], out["recall"], out["f1"]), (1.0, 1.0, 1.0))

    def test_all_singletons_reports_not_applicable(self):
        out = metrics.pairwise_prf([("a", "1"), ("b", "2")])
        self.assertEqual((out["tp"], out["fp"], out["fn"]), (0, 0, 0))
        self.assertEqual((out["precision"], out["recall"], out["f1"]), ("不适用", "不适用", "不适用"))

    def test_empty_sample_reports_not_applicable(self):
        out = metrics.pairwise_prf([])
        self.assertEqual((out["precision"], out["recall"], out["f1"]), ("不适用", "不适用", "不适用"))

    def test_false_merge_and_split(self):
        # gold: a a | b b；pred: 1 1 | 1 2 → TP=1（a 对），FP=2（预测 1 跨 gold 的对），FN=1（b 对被拆开）
        out = metrics.pairwise_prf([("a", "1"), ("a", "1"), ("b", "1"), ("b", "2")])
        self.assertEqual((out["tp"], out["fp"], out["fn"]), (1, 2, 1))
        self.assertAlmostEqual(out["precision"], 1 / 3)
        self.assertAlmostEqual(out["recall"], 1 / 2)
        self.assertAlmostEqual(out["f1"], 0.4)


class AuthorMetricsTests(EtlTestCase):
    def setUp(self):
        super().setUp()
        rows = [
            paper("P1", "One", "10.1000/a", authors=[
                {"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097", "institutions": [{"name": "North U"}]},
                {"name": "Same Name"}]),
            paper("P2", "Two", "10.1000/b", authors=[
                {"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097"},
                {"name": "Same Name"}]),
        ]
        src = write_source(self.dir, "papers", rows)
        self.run_all(write_manifest(self.dir, [src], aliases={"North U": "https://ror.org/05abc1234"}))

    def test_descriptive_metrics_without_labels(self):
        out = metrics.author_metrics(self.sched.conn)
        self.assertEqual(out["mentions"], {"total": 4, "orcid": 2, "source_author_id": 0, "none": 2})
        self.assertEqual(out["scholars"]["strong"], 1)
        self.assertEqual(out["scholars"]["none"], 2)
        self.assertEqual(out["scholars"]["strong_mentions_per_scholar"], {"2": 1})
        self.assertEqual(out["name_keys"], {"total": 2, "single_scholar": 1, "multiple_scholars": 1})
        self.assertEqual(out["institutions"], {"entries": 1, "resolved": 1})
        self.assertEqual(out["labeled"]["precision"], "不适用")
        self.assertEqual(out["labeled"]["recall"], "不适用")
        self.assertEqual(out["labeled"]["f1"], "不适用")
        self.assertIn("标注", out["labeled"]["reason"])

    def test_labeled_metrics_use_predicted_scholar_id(self):
        labels = [
            {"source": "papers", "source_record_id": "P1", "position": 1, "gold": "ada"},
            {"source": "papers", "source_record_id": "P2", "position": 1, "gold": "ada"},
            {"source": "papers", "source_record_id": "P1", "position": 2, "gold": "same-1"},
            {"source": "papers", "source_record_id": "P2", "position": 2, "gold": "same-2"},
            {"source": "papers", "source_record_id": "P1", "position": 9, "gold": "missing"},
        ]
        out = metrics.author_metrics(self.sched.conn, labels=labels)
        self.assertEqual((out["labeled"]["tp"], out["labeled"]["fp"], out["labeled"]["fn"]), (1, 0, 0))
        self.assertEqual((out["labeled"]["precision"], out["labeled"]["recall"], out["labeled"]["f1"]),
                         (1.0, 1.0, 1.0))
        self.assertEqual(out["labeled"]["missing_labels"], 1)
        self.assertEqual(out["labeled"]["sample_size"], 4)

    def test_cli_prints_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = metrics.main(["--db", self.db])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["mentions"]["total"], 4)


class AliasTableTests(unittest.TestCase):
    def test_builds_table_from_ror_names_format(self):
        records = [
            {"id": "https://ror.org/05abc1234", "status": "active",
             "names": [{"value": "North University", "types": ["ror_display"]},
                       {"value": "North Univ.", "types": ["alias"]},
                       {"value": "NU", "types": ["acronym"]}]},
            {"id": "https://ror.org/02def5678", "status": "active",
             "names": [{"value": "North University", "types": ["ror_display"]}]},      # 同名冲突 → 整键丢弃
            {"id": "https://ror.org/03ghi9012", "status": "inactive",
             "names": [{"value": "Old College", "types": ["ror_display"]}]},           # 非 active 不收录
            {"id": "not-a-ror", "status": "active",
             "names": [{"value": "Bad", "types": ["ror_display"]}]},                   # ROR 格式非法
        ]
        self.assertEqual(aliases.build_alias_table(records),
                         {"north univ.": "https://ror.org/05abc1234"})

    def test_old_dump_format_and_text_key(self):
        records = [{"id": "https://ror.org/05abc1234", "name": "  North   University ", "aliases": ["North Uni"]}]
        self.assertEqual(aliases.build_alias_table(records),
                         {"north university": "https://ror.org/05abc1234",
                          "north uni": "https://ror.org/05abc1234"})

    def test_alias_table_round_trips_through_manifest(self):
        from etl_b import resolve
        from etl_b.sources import load_manifest
        table = aliases.build_alias_table(
            [{"id": "https://ror.org/05abc1234", "status": "active",
              "names": [{"value": "North University", "types": ["ror_display"]}]}])
        with tempfile.TemporaryDirectory() as d:
            src = write_source(Path(d), "papers", [paper("P1", "T", "10.1000/a")])
            manifest = load_manifest(write_manifest(Path(d), [src], aliases=table))
            self.assertEqual(manifest.organization_aliases, table)
            self.assertEqual(resolve.resolve_institution("North University", manifest.organization_aliases),
                             "https://ror.org/05abc1234")

    def test_cli_writes_sorted_table_and_reports_stats(self):
        records = [{"id": "https://ror.org/05abc1234", "status": "active",
                    "names": [{"value": "Zeta U", "types": ["ror_display"]},
                              {"value": "Alpha U", "types": ["alias"]}]}]
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d) / "ror.json", Path(d) / "aliases.json"
            src.write_text(json.dumps(records), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = aliases.main(["--ror", str(src), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual(out.read_text(encoding="utf-8"),
                             '{\n "alpha u": "https://ror.org/05abc1234",\n "zeta u": "https://ror.org/05abc1234"\n}\n')
            stats = json.loads(buf.getvalue())
            self.assertEqual(stats, {"records": 1, "keys": 2, "dropped_ambiguous": 0, "dropped_inactive": 0})


if __name__ == "__main__":
    unittest.main()
