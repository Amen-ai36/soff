import io
import tempfile
import unittest
from unittest.mock import patch
import web


class AccountFlow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = 'https://example.invalid'
        web.app.config.update(TESTING=True, DB=folder.name+'/state.db', ORIGIN=self.base)
        with web.app.app_context():
            web.db().executescript(web.Path(web.__file__).with_name('001.sql').read_text())
        self.user, self.admin = web.app.test_client(), web.app.test_client()
        for client,name in [(self.user,'reader'),(self.admin,'reviewer')]:
            r=self.post(client,'register',username=name,password='testing-only-123',nickname=name)
            self.assertEqual(r.status_code,200)
        with web.app.app_context():
            web.sql("UPDATE users SET role='admin' WHERE name='reviewer'")

    def post(self,c,path,**values):
        return c.post('/member/'+path,base_url=self.base,data=values,
                      headers={'Origin':self.base,'X-Soff':'member'})

    def get(self,c,path):
        return c.get('/member/'+path,base_url=self.base)

    def test_collection(self):
        import hashlib
        import json
        import time
        from collection import Collection
        root=web.Path(web.app.config['DB']).parent
        path=root/'inputs'/'unit'
        path.mkdir(parents=True)
        content=b'{"id":"1","title":"test","publication_date":"2025"}'
        (path/'input.jsonl').write_bytes(content)
        source=dict(id='unit',type='paper',path='input.jsonl',format='jsonl',
                    sha256=hashlib.sha256(content).hexdigest(),url='https://example.invalid/input',
                    approved=True,license_ref='unit-test-only',is_simulated=False,
                    policy=dict(access=True,collect=True,store=True,store_fields=['title'],display_fields=['title']))
        manifest=path/'manifest.json'
        manifest.write_text(json.dumps(dict(scope='test',version=1,sources=[source])))
        service=Collection(root/'inputs',root/'jobs.sqlite')
        self.addCleanup(service.jobs.close)
        self.addCleanup(web.app.config.update,COLLECTION=None)
        web.app.config.update(COLLECTION=service)
        url='admin/tasks'
        self.assertEqual(self.get(self.user,url).status_code,403)
        self.assertEqual(self.post(self.user,url+'/create',target='unit').status_code,403)
        nonce=self.get(self.admin,url).json['nonce']
        def act(op,target):
            return self.post(self.admin,url+'/'+op,target=target,nonce=nonce)
        self.assertEqual(act('create','../bad').status_code,409)
        job=act('create','unit').json['id']
        self.assertEqual(act('create','unit').json['id'],job)
        self.assertEqual(act('start',job).status_code,200)
        for _ in range(120):
            status=self.get(self.admin,url).json['items'][0]
            if status['status']=='SUCCEEDED':
                break
            time.sleep(0.05)
        self.assertEqual(status['status'],'SUCCEEDED')
        self.assertEqual(status['real'],1)
        self.assertNotIn('path',status)
        self.assertFalse(act('start',job).json['accepted'])
        source['is_simulated']=True
        manifest.write_text(json.dumps(dict(scope='test',version=1,sources=[source])))
        with self.assertRaises(ValueError):
            Collection(root/'inputs',root/'disabled.sqlite')

    def test_session(self):
        self.assertEqual(self.user.post('/member/logout',base_url=self.base).status_code,403)
        self.assertEqual(self.get(self.user,'admin').status_code,403)
        self.assertEqual(self.post(self.user,'register',role='admin',username='bob').status_code,403)
        self.post(self.user,'logout')
        self.assertEqual(self.get(self.user,'me').status_code,401)
        self.assertEqual(self.post(self.user,'login',username='reader',password='bad').status_code,401)
        self.assertEqual(self.post(self.user,'login',username='reader',password='testing-only-123').status_code,200)
        self.post(self.admin,'admin/toggle',username='reader',enabled='1')
        self.assertEqual(self.get(self.user,'me').status_code,401)

    @patch('web.lookup',return_value={'name':'Scholar','title':'Article'})
    @patch('web.proof',return_value=b'test')
    def test_review(self,*_):
        u=self.user
        c=dict(sid='p1',note='test application')
        self.assertEqual(self.post(u,'claim',**c).status_code,200)
        self.assertEqual(self.post(u,'claim',**c).status_code,409)
        self.assertEqual(self.get(u,'proof/1').status_code,403)
        self.assertEqual(self.get(self.admin,'proof/1').status_code,200)
        data=dict(version='1',bio='updated')
        self.assertEqual(self.post(u,'portal/p1',**data).status_code,403)
        d=dict(id='1',reason='checked',decision='APPROVED',verified='yes')
        self.assertEqual(self.post(self.admin,'admin/review',**d).status_code,200)
        self.assertEqual(self.post(self.admin,'admin/review',**d).status_code,409)
        self.assertEqual(self.get(self.admin,'proof/1').status_code,403)
        self.assertEqual(self.post(u,'portal/p1',**data).status_code,200)
        self.assertEqual(self.post(u,'portal/p1',**data).status_code,409)
        self.assertEqual(self.post(self.admin,'portal/p1',**data).status_code,403)
        self.assertEqual(self.get(u,'portal/p1').json['bio'],'updated')
        self.post(u,'save',wid='w1')
        self.assertEqual(len(self.get(u,'me').json['saved']),1)
        self.assertFalse(self.get(self.admin,'me').json['saved'])
        self.post(self.admin,'claim',sid='p2',note='self review')
        self.assertEqual(self.post(self.admin,'admin/review',**dict(d,id='2')).status_code,403)

    @patch('web.lookup',return_value={'name':'Scholar','title':'Article'})
    @patch('web.proof',return_value=b'test')
    def test_rejection_and_private_history(self,*_):
        u=self.user
        self.post(u,'claim',sid='s3',note='my test proof')
        self.assertEqual(self.post(self.admin,'admin/review',id='1',decision='APPROVED',reason='ok').status_code,400)
        self.assertEqual(self.post(self.admin,'admin/review',id='1',decision='REJECTED',reason='insufficient').status_code,200)
        self.assertEqual(self.get(u,'me').json['claims'][0]['status'],'REJECTED')
        self.assertEqual(self.post(u,'claim',sid='s3',note='revised proof').status_code,200)
        self.post(u,'feedback',wid='w',note='test correction')
        self.post(self.admin,'admin/reply',id='1',reason='recorded')
        self.assertEqual(self.get(u,'me').json['feedback'][0]['reply'],'recorded')
        self.post(u,'search',term='learning')
        self.assertFalse(self.get(self.admin,'me').json['searches'])
        self.post(u,'clear')
        self.assertFalse(self.get(u,'me').json['searches'])
        self.assertEqual(self.post(u,'password',password='testing-only-123',newPassword='new-testing-only').status_code,200)
        self.assertEqual(self.post(u,'login',username='reader',password='testing-only-123').status_code,401)
