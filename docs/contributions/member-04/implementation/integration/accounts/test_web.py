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
