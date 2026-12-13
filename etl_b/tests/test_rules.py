"""规则级测试：直接读取成员 7 的 rule-cases.json（AC07-01～16），再补 SPEC 里夹具没覆盖的边界。"""
import json
import unittest

from etl_b import clean, gate, resolve
from etl_b.tests.helpers import RULE_CASES


class RuleCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(RULE_CASES.read_text(encoding="utf-8"))

    def test_text_key(self):
        for case in self.cases["text"]:
            with self.subTest(case["input"]):
                self.assertEqual(clean.text_key(case["input"]), case["expected"])

    def test_doi(self):
        for case in self.cases["doi"]:
            with self.subTest(case["input"]):
                self.assertEqual(clean.normalize_doi(case["input"])[0], case["expected"])

    def test_year(self):
        for case in self.cases["year"]:
            with self.subTest(case["input"]):
                self.assertEqual(clean.check_year(case["input"]), case["valid"])

    def test_citation(self):
        for case in self.cases["citation"]:
            with self.subTest(case["input"]):
                self.assertEqual(clean.check_citation(case["input"]), case["valid"])

    def test_date(self):
        for case in self.cases["date"]:
            with self.subTest(case["input"]):
                self.assertEqual(clean.parse_date(case["input"])[2] == "ok", case["valid"])

    def test_required(self):
        for case in self.cases["required"]:
            with self.subTest(case["record"]):
                self.assertEqual(not clean.required_issues(case["record"]), case["valid"])

    def test_pair(self):
        for case in self.cases["pair"]:
            with self.subTest(case["ac"], a=case["a"], b=case["b"]):
                self.assertEqual(resolve.compare_pair(case["a"], case["b"]), case["expected"])

    def test_cluster(self):
        for case in self.cases["cluster"]:
            with self.subTest(case["records"]):
                clusters = resolve.cluster_records(case["records"])
                self.assertEqual(len(clusters), 1)
                self.assertEqual(clusters[0]["conflict"], case["conflict"])

    def test_author(self):
        for case in self.cases["author"]:
            with self.subTest(case["a"], b=case["b"]):
                self.assertEqual(resolve.compare_authors(case["a"], case["b"]), case["expected"])

    def test_institution(self):
        for case in self.cases["institution"]:
            with self.subTest(case["name"]):
                aliases = resolve.institution_alias_table(case["aliases"])
                self.assertEqual(resolve.resolve_institution(case["name"], aliases), case["expected"])

    def test_visibility(self):
        for case in self.cases["visibility"]:
            with self.subTest(case):
                self.assertEqual(gate.is_public(case["record_approval"], case["field_approval"], case["public"]),
                                 case["expected"])


class CleanEdges(unittest.TestCase):
    def test_doi_prefix_percent_and_trailing_punctuation(self):
        self.assertEqual(clean.normalize_doi("DOI: 10.1234/ABC%2Fdef")[0], "10.1234/abc/def")
        self.assertEqual(clean.normalize_doi("https://dx.doi.org/10.1234/x.")[0], "10.1234/x.")

    def test_doi_query_fragment_and_non_string_are_invalid(self):
        for bad in ("10.1234/x?y=1", "10.1234/x#frag", "10.12/x", 123, True):
            with self.subTest(bad):
                self.assertEqual(clean.normalize_doi(bad), (None, "invalid"))
        self.assertEqual(clean.normalize_doi("   "), (None, "absent"))
        self.assertEqual(clean.normalize_doi(None), (None, "absent"))

    def test_invalid_strong_id_quarantines_instead_of_nulling(self):
        out = clean.clean_record({"type": "paper", "source": "s", "source_record_id": "1", "title": "T",
                                  "doi": "not-a-doi", "acquired_at": "x", "basis": "y"})
        self.assertEqual(out.disposition, "quarantine")
        self.assertIn("INVALID_DOI", out.reasons)

    def test_date_precision_and_leap_year(self):
        self.assertEqual(clean.parse_date("2024"), ("2024", "year", "ok"))
        self.assertEqual(clean.parse_date("2024-02"), ("2024-02", "month", "ok"))
        self.assertEqual(clean.parse_date("2024-02-29"), ("2024-02-29", "day", "ok"))
        self.assertEqual(clean.parse_date("2023-02-29")[2], "invalid")
        self.assertEqual(clean.parse_date("2024/02/29", "slash")[0], "2024-02-29")
        self.assertEqual(clean.parse_date(""), (None, None, "missing"))
        self.assertEqual(clean.parse_date(20240229)[2], "invalid")

    def test_year_unknown_is_not_filled_with_current_year(self):
        out = clean.clean_record({"type": "paper", "source": "s", "source_record_id": "1", "title": "T",
                                  "acquired_at": "x", "basis": "y"})
        self.assertIsNone(out.fields["year"])
        self.assertEqual(out.disposition, "valid")

    def test_missing_citation_is_not_zero(self):
        base = {"type": "paper", "source": "s", "source_record_id": "1", "title": "T", "acquired_at": "x", "basis": "y"}
        self.assertIsNone(clean.clean_record(base).fields["citation_count"])
        self.assertEqual(clean.clean_record({**base, "citation_count": 0}).fields["citation_count"], 0)
        self.assertIn("INVALID_CITATION", clean.clean_record({**base, "citation_count": -1}).issues)

    def test_project_date_range_and_future_start(self):
        base = {"type": "project", "source": "s", "source_record_id": "1", "title": "T", "acquired_at": "x",
                "basis": "y", "funder": "F", "funder_award_id": "9"}
        self.assertEqual(clean.clean_record({**base, "start_date": "2030-01-01", "end_date": "2031-01-01"}).disposition,
                         "valid")
        late = clean.clean_record({**base, "start_date": "2031-01-01", "end_date": "2030-01-01"})
        self.assertEqual((late.disposition, late.reasons), ("quarantine", ["DATE_RANGE"]))

    def test_amount_keeps_precision_and_requires_currency(self):
        self.assertEqual(clean.normalize_amount("1000.50", "usd"), (("1000.50", "USD"), "ok"))
        self.assertEqual(clean.normalize_amount("1000", None)[1], "invalid")
        self.assertEqual(clean.normalize_amount(True, "USD")[1], "invalid")
        self.assertEqual(clean.normalize_amount("NaN", "USD")[1], "invalid")

    def test_patent_kind_codes_are_distinct_keys(self):
        a1 = clean.normalize_patent_number("us 1234567 a1")[0]
        b1 = clean.normalize_patent_number("US1234567B1")[0]
        self.assertNotEqual(a1["key"], b1["key"])
        self.assertEqual(clean.normalize_patent_number("???")[1], "invalid")

    def test_orcid_checksum(self):
        self.assertEqual(clean.normalize_orcid("0000-0002-1825-0097")[0], "https://orcid.org/0000-0002-1825-0097")
        self.assertEqual(clean.normalize_orcid("0000-0002-1825-0098")[1], "invalid")
        self.assertEqual(clean.normalize_orcid(None)[1], "absent")

    def test_null_vs_empty_authors(self):
        base = {"type": "paper", "source": "s", "source_record_id": "1", "title": "T", "acquired_at": "x", "basis": "y"}
        self.assertIsNone(clean.clean_record(base).fields["authors"])
        self.assertEqual(clean.clean_record({**base, "authors": []}).fields["authors"], [])

    def test_unmapped_domain_goes_unknown_with_issue(self):
        base = {"type": "paper", "source": "s", "source_record_id": "1", "title": "T", "acquired_at": "x",
                "basis": "y", "domain_system": "T", "domain_code": "9"}
        out = clean.clean_record(base, domain_map={"T:1": "cs"})
        self.assertEqual(out.fields["domain"]["public"], "unknown")
        self.assertIn("UNMAPPED_DOMAIN", out.issues)

    def test_title_display_vs_key(self):
        out = clean.clean_record({"type": "paper", "source": "s", "source_record_id": "1", "title": "  Ｇraph   Ünit ",
                                  "acquired_at": "x", "basis": "y"})
        self.assertEqual(out.fields["title"], "Ｇraph Ünit")
        self.assertEqual(out.fields["title_key"], "graph ünit")

    def test_gate_hashes_strong_id_without_store_permission(self):
        cleaned = clean.clean_record({"type": "paper", "source": "s", "source_record_id": "1", "title": "T",
                                      "doi": "10.1234/x", "acquired_at": "x", "basis": "y"})
        _, stored, public, strong = gate.apply_gate(cleaned, approval="approved", store_fields=["title"],
                                                    display_fields=["title"])
        self.assertNotIn("doi", stored)
        self.assertTrue(strong["doi"].startswith("h:"))
        self.assertEqual(public, ["title"])

    def test_gate_filters_unapproved(self):
        cleaned = clean.clean_record({"type": "paper", "source": "s", "source_record_id": "1", "title": "T",
                                      "acquired_at": "x", "basis": "y"})
        self.assertEqual(gate.apply_gate(cleaned, approval="pending", store_fields=["title"],
                                         display_fields=["title"])[0], "filtered")


class ResolveEdges(unittest.TestCase):
    def test_transitive_conflict_marks_whole_cluster(self):
        records = [{"ids": {"doi": "a"}}, {"ids": {"doi": "a", "s": "B"}}, {"ids": {"doi": "c", "s": "B"}},
                   {"ids": {"doi": "z"}}]
        clusters = resolve.cluster_records(records)
        self.assertEqual([c["members"] for c in clusters], [[0, 1, 2], [3]])
        self.assertTrue(clusters[0]["conflict"])
        self.assertEqual(clusters[0]["conflicts"], {"doi": ["a", "c"]})
        self.assertFalse(clusters[1]["conflict"])

    def test_same_title_only_is_review_not_merge(self):
        a = {"type": "paper", "title": "X", "ids": {}}
        self.assertEqual(resolve.compare_pair(a, a), "review")

    def test_different_types_never_merge(self):
        a = {"type": "paper", "title": "X", "ids": {"k": "1"}}
        b = {"type": "award", "title": "X", "ids": {"k": "1"}}
        self.assertEqual(resolve.compare_pair(a, b), "separate")

    def test_institution_ror_wins_and_unknown_stays_unresolved(self):
        aliases = resolve.institution_alias_table({"北方示例大学": "I1"})
        self.assertEqual(resolve.resolve_institution("别的", aliases, ror="https://ror.org/05abc1234"),
                         "https://ror.org/05abc1234")
        self.assertIsNone(resolve.resolve_institution("北方示例大学医学院", aliases))
        self.assertEqual(resolve.resolve_institution("  北方示例大学 ", aliases), "I1")


if __name__ == "__main__":
    unittest.main()
