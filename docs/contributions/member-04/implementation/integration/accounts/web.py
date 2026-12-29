"""A HTTPS-only account service. No write access to the research catalogue."""
import getpass
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from threading import BoundedSemaphore
import urllib.request
from pathlib import Path

from flask import Flask, Response, abort, g, request
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.exceptions import HTTPException

app = Flask(__name__)
app.config['COLLECTION'] = None
app.config.update(MAX_CONTENT_LENGTH=2400000, DB=os.getenv('ACCOUNT_DB'), ORIGIN=os.getenv('SITE_ORIGIN'))
COOKIE = '__Host-soff-account'
METHOD = 'pbkdf2:sha256:600000'


def db():
    if 'con' not in g:
        g.con = sqlite3.connect(app.config['DB'], timeout=6, isolation_level=None)
        g.con.row_factory = sqlite3.Row
        g.con.execute('PRAGMA secure_delete=ON')
    return g.con


def sql(query, *args):
    return db().execute(query, args)


def rows(query, *args):
    return [dict(r) for r in sql(query, *args)]


def require(ok, msg='没有操作权限', code=403):
    if not ok:
        abort(code, description=msg)


def text(key, limit=100, minimum=1):
    val = request.form.get(key, '').strip()
    require(minimum <= len(val) <= limit, '请检查输入长度', 400)
    return val


def password(value):
    require(12 <= len(value.strip()) and len(value) <= 128, '请使用 12 至 128 位密码', 400)
    return generate_password_hash(value, method=METHOD)


def token_id(token):
    return hashlib.sha256(token.encode()).hexdigest()


def audit(action, target):
    sql('INSERT INTO audit(actor,action,target) VALUES(?,?,?)', g.user['name'], action, target)


@app.before_request
def start():
    if request.method != 'GET':
        require(request.method == 'POST' and app.config['ORIGIN'] and
                request.headers.get('Origin') == app.config['ORIGIN'] and
                request.headers.get('X-Soff') == 'member')
    g.key = token_id(request.cookies.get(COOKIE, ''))
    g.user = sql('''SELECT u.name,nickname,role FROM users u JOIN sessions s ON u.name=s.name
        WHERE s.id=? AND s.expires>? AND u.enabled=1''', g.key, int(time.time())).fetchone()


def actor(admin=False):
    require(g.user, '请重新登录', 401)
    if admin:
        require(g.user['role'] == 'admin')
    return g.user['name']


def lock():
    sql('BEGIN IMMEDIATE')
    require(sql('''SELECT 1 FROM sessions s JOIN users u ON u.name=s.name
        WHERE s.id=? AND s.expires>? AND u.enabled=1''', g.key, int(time.time())).fetchone(), '登录已失效', 401)


@app.after_request
def finish(response):
    if 'con' in g and g.con.in_transaction:
        if response.status_code < 400:
            db().commit()
        else:
            db().rollback()
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@app.teardown_appcontext
def close(_):
    if 'con' in g:
        g.con.close()


@app.errorhandler(HTTPException)
def problem(e):
    return {'message': e.description if e.code in (400,401,403,409,422,503) else '请求无效或文件过大'}, e.code


@app.errorhandler(sqlite3.IntegrityError)
def conflict(_):
    return {'message':'账号、授权或待审申请已存在'}, 409


@app.get('/member/session')
def session():
    return {'user':dict(g.user) if g.user else None}


@app.post('/member/<any(login,register,logout,password):op>')
def auth(op):
    if op == 'logout':
        sql('DELETE FROM sessions WHERE id=?', g.key)
        res = app.json.response(user=None)
        res.delete_cookie(COOKIE, secure=True, httponly=True, samesite='Lax')
        return res
    name = actor() if op == 'password' else text('username',40).lower()
    require(re.fullmatch('[a-z0-9_][a-z0-9_.-]{2,39}',name), '账号需 3–40 位英文字母、数字或 _.-，不能以点或短横线开头',400)
    raw = request.form.get('password','')
    if op == 'register':
        require(not g.user and set(request.form) == {'username','password','nickname'})
        digest = password(raw)
        sql('BEGIN IMMEDIATE')
        sql('INSERT INTO users(name,nickname,secret) VALUES(?,?,?)',name,text('nickname',30),digest)
    else:
        item = sql('SELECT secret FROM users WHERE name=? AND enabled=1',name).fetchone()
        ok = check_password_hash(item[0] if item else METHOD+'$unknown$0',raw[:128])
        require(item and ok and len(raw)<=128, '账号或密码错误',401)
        digest = password(request.form.get('newPassword','')) if op=='password' else item[0]
        sql('BEGIN IMMEDIATE')
        require(sql('SELECT 1 FROM users WHERE name=? AND secret=? AND enabled=1',name,item[0]).fetchone())
        if op == 'password':
            sql('UPDATE users SET secret=? WHERE name=?',digest,name)
            sql('DELETE FROM sessions WHERE name=?',name)
    token = secrets.token_urlsafe(40)
    sql('DELETE FROM sessions WHERE id=? OR expires<=?',g.key,int(time.time()))
    sql('INSERT INTO sessions VALUES(?,?,?)',token_id(token),name,int(time.time())+28800)
    user = dict(sql('SELECT name,nickname,role FROM users WHERE name=?',name).fetchone())
    res = app.json.response(user=user)
    res.set_cookie(COOKIE,token,max_age=28800,secure=True,httponly=True,samesite='Lax')
    return res


def lookup(kind, ident):
    require(re.fullmatch('[a-zA-Z0-9_-]{1,128}',ident), '编号无效',400)
    path = kind+'/'+ident+('?scope=dblp-real&simulated=false' if kind=='works' else '')
    try:
        with urllib.request.urlopen('http://127.0.0.1:8080/api/v1/'+path,timeout=6) as r:
            data=json.load(r)
        key='work_id' if kind=='works' else 'scholar_id'
        require(data[key]==ident,'目标不存在',400)
        return data
    except (OSError, KeyError, ValueError):
        abort(503,description='请确认公开目录中存在此记录，稍后重试')


scan_slot = BoundedSemaphore(1)


def proof():
    require(scan_slot.acquire(False), '正在检查其他材料，请稍后重试', 503)
    try:
        return scan_image()
    finally:
        scan_slot.release()


def scan_image():
    f=request.files.get('proof')
    require(f,'请选择脱敏证明图片',400)
    raw=f.read(2097153)
    require(len(raw)<=2097152,'图片不能超过 2 MiB',400)
    try:
        result=subprocess.run(['/usr/bin/clamscan','--no-summary','-'],input=raw,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=45)
    except (OSError,subprocess.TimeoutExpired):
        abort(503,description='材料检查服务不可用')
    require(result.returncode==0,'材料未通过安全检查',422)
    try:
        im=Image.open(io.BytesIO(raw),formats=['JPEG','PNG'])
        require(im.width*im.height<=8000000,'图片像素过大',400)
        im.thumbnail((1600,1600))
        out=io.BytesIO()
        im.convert('RGB').save(out,'JPEG',quality=88)
        return out.getvalue()
    except (OSError,ValueError,Image.DecompressionBombError):
        abort(400,description='请使用有效的 PNG 或 JPEG 图片')


CLAIMS='SELECT id,name,sid,title,status,reason,created FROM claims '


@app.get('/member/me')
def me():
    u=actor()
    return dict(claims=rows(CLAIMS+'WHERE name=? ORDER BY id DESC',u),
                saved=rows('SELECT wid,title FROM saved WHERE name=? ORDER BY rowid DESC',u),
                searches=rows('SELECT term FROM searches WHERE name=? ORDER BY rowid DESC LIMIT 15',u),
                feedback=rows('SELECT * FROM feedback WHERE name=? ORDER BY id DESC LIMIT 50',u))


@app.post('/member/<any(nickname,save,remove,search,clear,feedback,claim):op>')
def submit(op):
    u=actor()
    if op=='claim':
        sid=text('sid',128)
        scholar=lookup('scholars',sid)
        note=text('note',500,8)
        require(not sql('SELECT 1 FROM claims WHERE sid=? AND (status="APPROVED" OR (name=? AND status="PENDING"))',sid,u).fetchone(),'已经认领或申请待审',409)
        image=proof()
    if op in ('save','feedback'):
        wid=text('wid',128)
        title=lookup('works',wid)['title']
    lock()
    if op=='nickname':
        sql('UPDATE users SET nickname=? WHERE name=?',text('nickname',30),u)
    elif op=='claim':
        require(not sql('SELECT 1 FROM profiles WHERE sid=?',sid).fetchone(),'门户已认领',409)
        require(sql("SELECT count(*) FROM claims WHERE name=? AND status='PENDING'",u).fetchone()[0]<3,'请等待已有申请处理',409)
        rid=sql('INSERT INTO claims(name,sid,title,note,proof) VALUES(?,?,?,?,?)',u,sid,scholar['name'],note,image).lastrowid
        audit('提交认领',str(rid))
    elif op=='save':
        sql('INSERT OR IGNORE INTO saved VALUES(?,?,?)',u,wid,title)
    elif op=='remove':
        sql('DELETE FROM saved WHERE name=? AND wid=?',u,text('wid',128))
    elif op=='search':
        sql('INSERT OR REPLACE INTO searches VALUES(?,?)',u,text('term',200))
        sql('DELETE FROM searches WHERE name=? AND rowid NOT IN (SELECT rowid FROM searches WHERE name=? ORDER BY rowid DESC LIMIT 15)',u,u)
    elif op=='clear':
        sql('DELETE FROM searches WHERE name=?',u)
    else:
        sql('INSERT INTO feedback(name,wid,title,note) VALUES(?,?,?,?)',u,wid,title,text('note',1000))
    return {'ok':True}


@app.get('/member/portal/<sid>')
def portal(sid):
    p=sql('SELECT owner,bio,field,version FROM profiles WHERE sid=?',sid).fetchone()
    return dict(claimed=bool(p),canEdit=bool(p and g.user and p['owner']==g.user['name']),
                bio=p['bio'] if p else '',field=p['field'] if p else '',version=p['version'] if p else 0)


@app.post('/member/portal/<sid>')
def edit(sid):
    u=actor()
    lock()
    require(sql('SELECT 1 FROM profiles WHERE owner=? AND sid=?',u,sid).fetchone())
    require(sql('UPDATE profiles SET bio=?,field=?,version=version+1 WHERE owner=? AND sid=? AND version=?',
                text('bio',1000),text('field',300,0),u,sid,text('version')).rowcount,'资料已改变，请刷新后重试',409)
    audit('更新门户',sid)
    return dict(ok=True)


@app.get('/member/admin/tasks')
def tasks():
    actor(True)
    service = app.config['COLLECTION']
    if not service:
        return dict(enabled=False)
    return dict(enabled=True, nonce=secrets.token_hex(16), **service.overview())


@app.post('/member/admin/tasks/<any(create,start,stop,resume):op>')
def control(op):
    actor(True)
    lock()
    service = app.config['COLLECTION']
    require(service, '尚未登记采集清单', 503)
    from collection import INVALID
    try:
        job = service.change(op, text('target', 80), request.form.get('nonce', ''))
    except INVALID:
        abort(409, description='请核对登记的清单或刷新任务状态后重试')
    audit('etl.'+op, job['id'])
    return dict(id=job['id'], status=job['status'], accepted=job.get('execution_accepted', True))


@app.get('/member/admin')
def admin():
    actor(True)
    return dict(claims=rows("SELECT id,name,sid,title,note,created FROM claims WHERE status='PENDING' ORDER BY id LIMIT 50"),
                feedback=rows("SELECT * FROM feedback WHERE reply='' ORDER BY id LIMIT 50"),
                users=rows("SELECT name,nickname,enabled,role FROM users ORDER BY rowid DESC LIMIT 100"),
                audit=rows("SELECT * FROM audit ORDER BY id DESC LIMIT 50"),
                counts=[sql('SELECT count(*) FROM '+k).fetchone()[0] for k in ['users','profiles','saved']])


@app.get('/member/proof/<int:num>')
def evidence(num):
    u=actor(True)
    row=sql("SELECT proof FROM claims WHERE id=? AND status='PENDING' AND name<>?",num,u).fetchone()
    require(row)
    return Response(row[0],mimetype='image/jpeg')


@app.post('/member/admin/<any(review,reply,toggle):op>')
def decide(op):
    u=actor(True)
    lock()
    if op=='toggle':
        target=text('username',40)
        require(sql("UPDATE users SET enabled=1-enabled WHERE name=? AND role='user' AND enabled=?",target,text('enabled')).rowcount,'账号状态已变化',409)
        sql('DELETE FROM sessions WHERE name=?',target)
    else:
        target=text('id')
        reason=text('reason',500,2)
        if op=='reply':
            require(sql("UPDATE feedback SET reply=? WHERE id=? AND reply=''",reason,target).rowcount,'已经处理',409)
        else:
            c=sql("SELECT * FROM claims WHERE id=? AND status='PENDING'",target).fetchone()
            require(c,'申请状态已变化',409)
            require(c['name']!=u,'不能审核自己的申请')
            choice=text('decision')
            require(choice in ('APPROVED','REJECTED'),'无效决定',400)
            if choice=='APPROVED':
                require(request.form.get('verified')=='yes','请先核验申请人和证明',400)
                require(sql('SELECT enabled FROM users WHERE name=?',c['name']).fetchone()[0])
                sql('INSERT INTO profiles(sid,owner) VALUES(?,?)',c['sid'],c['name'])
                sql("UPDATE claims SET status='REJECTED',reason='门户已有授权',proof=NULL,reviewer=? WHERE sid=? AND id<>? AND status='PENDING'",u,c['sid'],target)
            sql('UPDATE claims SET status=?,reason=?,reviewer=?,proof=NULL WHERE id=?',choice,reason,u,target)
            op=choice
    audit(op,target)
    return dict(ok=True)


if __name__=='__main__':
    with app.app_context():
        if sys.argv[1]=='init':
            db().executescript(Path(__file__).with_name('001.sql').read_text())
        elif sys.argv[1]=='admin':
            name=input('Admin username: ').strip().lower()
            if not re.fullmatch('[a-z0-9_][a-z0-9_.-]{2,39}',name): sys.exit('Invalid name')
            pw=getpass.getpass('New password (12-128): ')
            if pw!=getpass.getpass('Repeat password: '):
                sys.exit('Password mismatch')
            sql("INSERT INTO users VALUES(?,?,?,'admin',1)",name,name,password(pw))
            print('Administrator created')
        elif sys.argv[1]=='serve':
            from waitress import serve
            if os.getenv('MEMBER_INPUTS'):
                from collection import Collection
                app.config['COLLECTION'] = Collection(os.environ['MEMBER_INPUTS'], os.environ['MEMBER_ETL_DB'])
            serve(app,host='127.0.0.1',port=int(os.getenv('PORT','17641')),threads=6,max_request_body_size=2500000)
