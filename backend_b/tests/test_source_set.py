"""SPEC-INTEGRATION-01. Synthetic records exercise the real-only metadata path."""
import hashlib

from backend_b.joint import ordered_digest, verify_source_set
from etl_b.tests.helpers import EtlTestCase, paper, write_manifest, write_source


class SourceSetTests(EtlTestCase):
    def setUp(self):
        super().setUp()
        source = write_source(self.dir, 'fixture', [paper('x', 'Test', '10.5555/test')], simulated=False)
        self.assertEqual(self.run_all(write_manifest(self.dir, [source]))[1], 'SUCCEEDED')
        self.db_conn = self.sched.conn
        self.release = self.rows("SELECT * FROM data_version WHERE status='active'")[0]
        self.lock = dict(real=1, b_manifest_fingerprint=self.release['input_hash'],
                         rules={'b': self.release['rule_version']},
                         ordered_source_sha256=hashlib.sha256(b'["fixture","x","paper"]\n').hexdigest())

    def test_only_active_snapshot(self):
        self.db_conn.execute('INSERT INTO snapshot SELECT version_id+1,work_id,public FROM snapshot')
        verify_source_set(self.db_conn, self.release, self.lock)
        with self.assertRaises(ValueError):
            verify_source_set(self.db_conn, dict(self.release, status='inactive'), self.lock)

    def test_equal_counts_do_not_hide_substitution(self):
        self.db_conn.execute("UPDATE observation SET source_record_id='y'")
        with self.assertRaises(ValueError):
            verify_source_set(self.db_conn, self.release, self.lock)

    def test_duplicate_identity(self):
        with self.assertRaises(ValueError):
            ordered_digest([('fixture', 'x', 'paper'), ('fixture', 'x', 'award')])

    def test_missing_simulated_or_mismatched_data(self):
        for statement in ('UPDATE work SET active=0', 'UPDATE work SET simulated=1',
                          'UPDATE observation SET withdrawn=1', 'UPDATE observation SET simulated=1',
                          "UPDATE work SET work_type='award'", 'DELETE FROM snapshot'):
            with self.subTest(statement=statement):
                self.db_conn.execute('BEGIN')
                try:
                    self.db_conn.execute(statement)
                    with self.assertRaises(ValueError):
                        verify_source_set(self.db_conn, self.release, self.lock)
                finally:
                    self.db_conn.rollback()
