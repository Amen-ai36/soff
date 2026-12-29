import copy
import unittest
from check_public_b import validate

class Gate(unittest.TestCase):
    def setUp(self):
        self.h=('a'*64,'b'*64)
        types={'paper':1000000,'award':36,'project':25,'patent':8}
        n=sum(types.values())
        self.r=dict(formal=True, ids_match=True,real=n,simulated=0,data_version='fixture',types=types,
                    manifest_sha256=self.h[0],b_manifest_sha256=self.h[1])
        def stats(k):
            return dict(denominator=n,data_version='fixture',groups=[{k:t,'count':i} for t,i in types.items()])
        self.p=[dict(real_count=n,simulation_count=0),
                dict(total=n,data_version='fixture',items=[dict(id='W1')]),stats('type'),
                dict(total=n,data_version='fixture',items=[dict(work_id='W1',simulation=False)]),stats('id')]

    def test_success(self):
        validate(self.r,self.h,self.p)

    def test_release_rejections(self):
        for k,v in [('formal',False),('simulated',1),('real',999999),('ids_match',False),
                    ('manifest_sha256','d'*64),('b_manifest_sha256','e'*64),('types',{'paper':1000069})]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                validate({**self.r,k:v},self.h,self.p)

    def test_route_rejections(self):
        for i,k,v in [(1,'total',6),(1,'items',[]),(2,'data_version','changed'),(0,'simulation_count',1),
                      (4,'groups',[]),(3,'items',[dict(work_id='W1',simulation=True)]),
                      (3,'items',[dict(work_id='W2',simulation=False)])]:
            pages=copy.deepcopy(self.p)
            pages[i][k]=v
            with self.subTest(i=i,k=k), self.assertRaises(ValueError):
                validate(self.r,self.h,pages)
