"""Snapshot validation and paging tests for SPEC-M4-005."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import million


class PublishedFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "input.db"
        self.target = Path(temp.name) / "output.db"
        with closing(sqlite3.connect(self.source)) as db, db:
            db.executescript("""
                CREATE TABLE etl_published(scope, snapshot_id);
                CREATE TABLE etl_snapshot(id, scope, version, manifest_hash, published_at);
                CREATE TABLE etl_task(id, status);
                CREATE TABLE etl_snapshot_entry(snapshot_id, work_id, work_type, simulated, projection);
                INSERT INTO etl_published VALUES('bench', 'one');
                INSERT INTO etl_snapshot VALUES('one', 'bench', 1, 'digest', 'time');
                INSERT INTO etl_task VALUES('one','SUCCEEDED');
            """)
            for n in range(11):
                row = dict(external_id=str(n), work_id=str(n), type="paper", is_simulated=True,
                           source_id="synthetic", license_ref="course-synthetic",
                           title=f"Simulated work {n}", doi=f"10.9999/bench-{n}")
                db.execute("INSERT INTO etl_snapshot_entry VALUES('one',?,'paper',1,?)",
                           (str(n), json.dumps(row)))

    def test_wrong_volume(self):
        with self.assertRaises(ValueError):
            million.build(self.source, self.target)
        self.assertFalse(self.target.exists())

    @patch.object(million, "TOTAL", 11)
    def test_paging(self):
        million.build(self.source, self.target)
        with closing(million.read_only(self.target)) as db:
            self.assertEqual(million.search(db, "", 3, 11)["items"][0]["n"], 10)
            self.assertEqual(million.search(db, "10.9999/bench-1", 1, 11)["total"], 1)
            self.assertEqual(million.search(db, "Simulated", 1, 11)["total"], 11)
            self.assertEqual(million.search(db, "' OR 1=1", 1, 11)["total"], 0)
            for page in [0, 4]:
                with self.assertRaises(ValueError):
                    million.search(db, "", page, 11)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM papers")
        with self.assertRaises(FileExistsError):
            million.build(self.source, self.target)

    @patch.object(million, "TOTAL", 11)
    def test_invalid_snapshot(self):
        for sql in [
            "UPDATE etl_task SET status='STOPPED'",
            "UPDATE etl_snapshot_entry SET simulated=0 WHERE work_id='1'",
            "UPDATE etl_snapshot_entry SET projection='{}' WHERE work_id='2'",
            "INSERT INTO etl_snapshot_entry SELECT * FROM etl_snapshot_entry LIMIT 1",
        ]:
            with self.subTest(sql=sql):
                other = self.source.with_name("invalid.db")
                other.write_bytes(self.source.read_bytes())
                with closing(sqlite3.connect(other)) as db, db:
                    db.execute(sql)
                with self.assertRaises((ValueError, KeyError, sqlite3.IntegrityError)):
                    million.build(other, self.target)
                self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
