"""Synthetic SQLite-free, offline unit tests. Never contact a deployment."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit_joint_cloud as a

K={'paper':3,'project':1,'patent':1,'award':1}
ROWS=[('synthetic-%05d'%i,t,2024,{'n':i,'values':[i,True],'title':'sim ' + str(i)}) for i,t in
      enumerate(['paper','award','patent','project','paper','paper'])]
DIGEST=hashlib.sha256(''.join(r[0]+'\n' for r in ROWS).encode()).hexdigest()


class Result:
    def __init__(self,rows):
        self.rows=rows
    def fetchone(self):
        return self.rows[0]
    def fetchall(self):
        return self.rows


class DB:
    def __init__(self,fail):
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
        if sql.startswith('SET LOCAL statement_timeout'):
            return
        if sql.startswith('SHOW '):return Result([('on',)])
        assert sql.startswith('SELECT ')
        if 'pg_stat_ssl' in sql:return Result([(self.fail!='tls',)])
        assert a.TABLE in sql
        if 'GROUP BY' in sql:
            if self.fail=='rds_changed' and self.starts==2:return Result([('paper',6)])
            return Result(list(K.items()))
        cut='' if len(params)==1 else params[0]
        rows=[r for r in ROWS if r[0]>cut][:params[-1]]
        if self.fail=='rds_duplicate':rows[1]=rows[0]
        if self.fail=='rds_extra' and not rows:rows=[ROWS[-1]]
        return Result(rows)


class CSS:
    def __init__(self,fail):
        self.url='https://example.invalid/soff-dev-a-m3-'+a.DBLP
        self.fail=fail
        self.counts=0
    def request(self,path,data=None,timeout=None):
        assert self.url=='https://example.invalid/'+a.INDEX
        assert path in ('/_count','/_search')
        result={'_shards':dict(total=2,successful=1 if self.fail=='shards' else 2,failed=0)}
        if path=='/_count':
            self.counts+=1
            return dict(result,count=7 if self.fail=='css_changed' and self.counts==2 else 6)
        result['hits']={'total':dict(value=6,relation='eq')}
        if data['size']==0:
            buckets=[dict(key=t,doc_count=n) for t,n in K.items()]
            if self.fail=='wrong_kind_totals':buckets[0]['doc_count']=0
            result['aggregations']=dict(k=dict(sum_other_doc_count=0,doc_count_error_upper_bound=0,buckets=buckets))
            return result
        after=data.get('search_after',[''])[0]
        assert data['sort']==[{'work_id':'asc'}] and data['track_total_hits']
        hits=[{'_id':i,'_index':a.INDEX,'sort':[i],
               '_source':dict(work_id=i,kind=k,year=y,body=dict(body),title=body['title'])}
              for i,k,y,body in ROWS if i>after][:data['size']]
        if self.fail=='duplicate' and len(hits)>1:hits[1]=hits[0]
        if self.fail=='body' and hits:hits[0]['_source']['body']['n']=99
        if self.fail=='title' and hits:hits[0]['_source']['title']='wrong'
        if self.fail=='partial':result['timed_out']=True
        if self.fail=='total':result['hits']['total']['relation']='gte'
        if self.fail=='different_id' and hits:hits[0]['_source']['work_id']='stale'
        if self.fail=='index' and hits:hits[0]['_index']='other'
        if self.fail=='sort' and hits:hits[0]['sort']=['wrong']
        if self.fail=='extra' and not hits:hits=[{}]
        if self.fail=='short' and hits:hits.pop()
        result['hits']['hits']=hits
        return result


class Tests(unittest.TestCase):
    def trial(self,fail='',count=6):
        f=io.StringIO()
        with patch.multiple(a,TYPES=K,TOTAL=6,SLICE=2,INDEX='soff-dev-a-fixture',TABLE='soff_a_read.fixture'),patch.dict(os.environ,
             {'PGSSLMODE':'verify-full','PGDATABASE':'soff_a_m3'},clear=True),contextlib.redirect_stdout(f):
            a.audit(count,lambda:DB(fail),lambda v:CSS(fail))
        self.assertNotIn('synthetic-',f.getvalue())
        return json.loads(f.getvalue().splitlines()[-1])

    def test_release_config(self):
        for table,index in [('', ''), ('soff_a_read.test;','soff-dev-a-fixture'),
                            ('soff_a_read.test','soff-dev-a-fixture/extra'),
                            ('soff_a_read.test','soff-dev-a-m3-'+a.DBLP)]:
            with self.subTest(table=table,index=index), patch.multiple(a,TABLE=table,INDEX=index), patch.dict(
                    os.environ,{'PGSSLMODE':'verify-full','PGDATABASE':'soff_a_m3'},clear=True):
                with self.assertRaisesRegex(a.Rejected,'invalid_release_identifiers'):
                    a.audit(1,None,None)

    def test_full(self):
        r=self.trial()
        self.assertTrue(r['full'] and r['passed'])
        self.assertEqual(r['id_sha256'],DIGEST)
        self.assertEqual(r['batches'],3)
        self.assertEqual(r['types'],K)
        self.assertEqual(r['css_only'],0)

    def test_sample(self):
        r=self.trial(count=3)
        self.assertTrue(r['passed'] and not r['full'])
        self.assertEqual(r['checked'],3)
        self.assertIsNone(r['rds_only'])

    def test_reject(self):
        for reason in ('tls','rds_changed','rds_duplicate','rds_extra','shards','css_changed',
                       'wrong_kind_totals','duplicate','body','partial','total','different_id','index','sort',
                       'extra','short','title'):
            with self.subTest(reason=reason),self.assertRaises(a.Rejected):
                self.trial(reason)


if __name__=='__main__':
    unittest.main()
