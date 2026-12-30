import unittest
import reverse_cloud as r
class Rows:
    def __init__(self,v):self.v=v
    def fetchall(self):return self.v
class FakeDB:
    def __init__(self,rows):self.rows=rows
    def execute(self,sql,args):
        lo=args[1] if len(args)>2 else ''
        return Rows([v for v in self.rows if v[0]>lo][:args[-1]])
class FakeCSS:
    def __init__(self,rows):self.rows=rows
    def request(self,path,query,timeout):
        lo=query.get('search_after',[''])[0]
        docs=[{'_id':k,'_index':'soff-dev-a-m3-'+r.VERSION,'sort':[k],
               '_source':dict(work_id=k,doi=doi,folded=f,year=y)}
              for k,doi,f,y in self.rows if k>lo][:query['size']]
        return {'_shards':dict(total=1,successful=1,failed=0),'hits':dict(total=dict(relation='eq',value=r.N),hits=docs)}
class Tests(unittest.TestCase):
    def test_scan(self):
        old=r.N
        try:
            r.N=4001
            items=[('%064x'%i,'a','b',2020) for i in range(r.N)]
            n,d1,d2=r.reverse_scan(FakeDB(items),FakeCSS(items),r.N,1)
            self.assertEqual(n,2)
            self.assertEqual(d1,d2)
            for bad in [items[:-1],items+ [('%064x'%9001,'c','a',0)],items[:5]+items[6:]+items[-1:],items[:8]+[(items[8][0],'c','a',0)]+items[9:]]:
                with self.assertRaises(r.Mismatch):r.reverse_scan(FakeDB(items),FakeCSS(bad),r.N,1)
                with self.assertRaises(r.Mismatch):r.reverse_scan(FakeDB(bad),FakeCSS(items),r.N,1)
        finally:r.N=old
if __name__=='__main__':unittest.main()
