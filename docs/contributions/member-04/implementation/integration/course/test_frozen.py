import sqlite3
import tempfile
import unittest
from pathlib import Path

import frozen
from freeze_build import build


class FrozenChecks(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
            CREATE TABLE work(wid,kind,year,source,folded,ref,body);
            INSERT INTO work VALUES('B','project',2021,'test','beta alpha','11','{}');
            INSERT INTO work VALUES('A','project',2021,'test','alpha','10','{}');
            INSERT INTO work VALUES('C','award',2022,'test','beta','12','{}');
            CREATE VIRTUAL TABLE titles USING fts5(folded,content='work',content_rowid='rowid',tokenize='trigram');
            INSERT INTO titles(titles) VALUES('rebuild');
        """)

    def test_title_and_identifier(self):
        for term in ['１１','ALPHA beta','beta   alpha','be al']:
            self.assertEqual([x['work_id'] for x in frozen.search(self.db,dict(q=term))['items']],['B'])
        self.assertEqual(frozen.search(self.db,dict(type='award',year_to='2021'))['total'],0)

    def test_sort_and_page(self):
        for page,expected in [(1,'A'),(2,'B')]:
            result=frozen.search(self.db,dict(page=page,page_size=1,type='project'))
            self.assertEqual(result['items'][0]['work_id'],expected)
        self.assertEqual(frozen.search(self.db,dict(sort='year_asc'))['items'][0]['year'],2021)
        with self.assertRaises(ValueError):
            frozen.search(self.db,dict(page_size=101))

    def test_scope_version_and_simulation(self):
        url='/api/v1/works?scope='+frozen.VERSION+'&simulated=false'
        for query,status in [('',409),('&data_version=other',409),('&simulated=true',400)]:
            self.assertEqual(frozen.dispatch(self.db,url+query)[0],status)
        self.assertEqual(frozen.dispatch(self.db,'/member/admin')[0],404)

    def test_unverified_and_modified(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            (root/'freeze.json').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError,'freeze'):
                build(root,root/'input.zip',root/'new.db')
            self.assertFalse((root/'new.db').exists())
            path=root/'untrusted.db'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE verified(lock,scope,counts,source_hash)')
            db.close()
            with self.assertRaises(ValueError):
                frozen.connect(path)
