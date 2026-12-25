import gzip
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from etl.real import build
from etl.real_catalog import search


class RealTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / "records.gz"
        self.out = Path(tmp.name) / "out.db"

    def test_catalog(self):
        def row(i, title, identifier, year=2024):
            return (f'<article key="a/{i}"><title>{title}</title><year>{year}</year>'
                    '<author orcid="0000-0002-1825-0097">Example</author><author>Example</author>'
                    f'<ee>{identifier}</ee></article>')
        xml = ("<dblp>" + row(1, "", "10.1234/zero") + row(2, "bad", "bad") +
               row(3, "Data &amp; <i>AI</i>", "https://doi.org/10.1234/ONE") +
               row(4, "Data &amp; AI", "10.1234/one") + row(5, "Other", "10.1234/one") +
               row(6, "Daten &uuml;ber Data", "10.1234/two", 2023) + "</dblp>")
        self.src.write_bytes(gzip.compress(xml.encode()))
        info = build(self.src, self.out, 2)
        for key in ("invalid", "no_doi", "duplicate", "conflict"):
            self.assertEqual(info["counts"][key], 1)
        with closing(sqlite3.connect(self.out)) as db:
            db.row_factory = sqlite3.Row
            a, b = search(db, "data", None, None, None, 1, 2, "relevance")["items"]
            self.assertEqual(a["title"], "Data & AI")
            self.assertEqual(b["title"], "Daten über Data")
            self.assertEqual(a["authors"][0]["scholar_id"], b["authors"][0]["scholar_id"])
            self.assertNotEqual(a["authors"][1]["scholar_id"], b["authors"][1]["scholar_id"])
            self.assertEqual(search(db, "ai", None, 2024, None, 1, 2, "year_desc")["total"], 1)
            self.assertEqual(search(db, "", "award", None, None, 1, 2, "year_desc")["items"], [])
        with self.assertRaises(ValueError):
            build(self.src, self.out, 2)

    def test_no_partial_release(self):
        self.src.write_bytes(gzip.compress(b"<dblp/>"))
        with self.assertRaises(ValueError):
            build(self.src, self.out, 1)
        self.assertFalse(self.out.exists())
