"""Offline shape and failure tests only. No cloud calls or real records."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit_cloud as subject

VERS='dblp-real-'+'1'*16
REPORT=dict(prefix_sha256='1'*64,scope='dblp-real',rule='dblp-paper-1',real=3,simulated=0,unique_doi=3)
ROWS=[(hashlib.sha256(str(i).encode()).hexdigest(),'s'+str(i),None,'Test','test',2024,'[]') for i in range(3)]
IDS=hashlib.sha256(''.join(row[0]+'\n' for row in ROWS).encode()).hexdigest()


class Result:
    def __init__(self,rows):self.rows=rows
    def fetchone(self):return self.rows[0]
    def fetchall(self):return self.rows


class DB:
    def __init__(self,fail=''):
        self.fail=fail
        self.starts=0
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def rollback(self):pass
    def execute(self,sql,params=None):
        if sql.startswith('SET TRANSACTION'):
            assert 'READ ONLY' in sql and 'REPEATABLE READ' in sql
            self.starts+=1
            return
        if sql.startswith('SHOW '):return Result([('on',)])
        assert sql.startswith('SELECT ')
        if 'pg_stat_ssl' in sql:return Result([(self.fail!='tls',)])
        if 'current_batch' in sql:
            if self.fail=='stale' and self.starts==2:return Result([])
            return Result([(VERS,3,REPORT)])
        if 'count(*)' in sql:return Result([(4 if self.fail=='rds_extra' else 3,)])
        rows=[r for r in ROWS if r[0] in params[1]]
        if self.fail=='rdsmissing':return Result(rows[:-1])
        if self.fail=='bad_rds':return Result([rows[0][:-1]+('oops',)]+rows[1:])
        return Result(rows[::-1])


class CSS:
    def __init__(self,fail=''):
        self.fail=fail
        self.n=0
        self.url='https://example.invalid/soff-dev-a-m3-'+VERS
    def request(self,path,data=None,timeout=0):
        if path=='/_count':
            self.n+=1
            return {'_shards':{'successful':int(self.fail!='shards'),'failed':0,'total':1},
                    'count':4 if self.n==2 and self.fail=='css_extra' else 3}
        assert path=='/_mget?realtime=false'
        assert len(data['ids'])<=2
        docs=[{'_id':r[0],'_source':dict(work_id=r[0],year=r[5],doi=r[2],folded=r[4]),
               '_index':'soff-dev-a-m3-'+VERS,'found':True} for r in ROWS if r[0] in data['ids']]
        if self.fail=='duplicate' and len(docs)>1:docs[0]=docs[1]
        if self.fail=='csscontent':docs[0]['_source']['year']=1900
        if self.fail=='wrongindex':docs[0]['_index']='other'
        if self.fail=='notfound':docs[0]['found']=False
        return {'docs':docs}


class Tests(unittest.TestCase):
    def trial(self,fail='',n=3):
        out=io.StringIO()
        with tempfile.TemporaryDirectory() as folder, patch.multiple(subject,N=3,STEP=2,VERSION=VERS,ORIGINAL=IDS), \
             patch.dict(os.environ,{'PGSSLMODE':'verify-full','PGDATABASE':'soff_a_m3'}, clear=True):
            path=Path(folder)/'dummy.db'
            with contextlib.closing(sqlite3.connect(path)) as src:
                src.executescript('create table real_release(report); create table paper('+subject.FIELDS+');')
                src.execute('insert into real_release values (?)',(json.dumps(REPORT),))
                src.executemany('insert into paper values (?,?,?,?,?,?,?)',ROWS)
                src.commit()
            with contextlib.redirect_stdout(out):
                subject.audit(path,n,lambda:DB(fail),lambda v:CSS(fail))
        self.assertTrue(all(row[0] not in out.getvalue() for row in ROWS))
        return json.loads(out.getvalue().splitlines()[-1])

    def test_full(self):
        a=self.trial()
        self.assertTrue(a['full'] and a['passed'] and a['source_digest_matched'])
        self.assertEqual(a['id_differences'],0)

    def test_sample(self):
        a=self.trial(n=1)
        self.assertTrue(a['passed'] and not a['full'])
        self.assertIsNone(a['id_differences'])

    def test_failures(self):
        for problem in ('tls','stale','rds_extra','rdsmissing','bad_rds','shards','css_extra','duplicate',
                        'csscontent','wrongindex','notfound'):
            with self.subTest(problem=problem),self.assertRaises(subject.Mismatch):self.trial(problem)


if __name__=='__main__':
    unittest.main()
