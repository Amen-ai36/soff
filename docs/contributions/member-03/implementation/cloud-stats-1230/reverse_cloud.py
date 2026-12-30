"""Stream a read-only verification of A's DBLP paper release, not the joint four-type dataset.
Run in the deployed A project directory with its existing read-role environment:
    python -B -u - <paper-sqlite> [sample-size] < reverse_cloud.py
Only aggregate status and classified errors go to stdout. No files created.
"""
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import ExitStack, closing
from pathlib import Path

N = 1_000_000
VERSION = 'dblp-real-8eb60dc02b60a315'
ORIGINAL = '8c18c2374a3672d5ccc39ef0bef6b36da7f4fa6f9e827c314b72cfc659c0fe72'
FIELDS = 'work_id,external_id,doi,title,folded,year,authors'
STEP = 1000
START = time.monotonic()
STAGE = 'arguments'
DONE = 0


class Mismatch(Exception):
    pass


def check(ok, code):
    if not ok:
        raise Mismatch(code)


def emit(stage, **fields):
    print(json.dumps(dict(stage=stage,checked=DONE,seconds=round(time.monotonic()-START,3),**fields),
                     separators=(',',':')),flush=True)


def stage(name):
    global STAGE
    STAGE = name


def source_db(path):
    p=Path(path).resolve(strict=True)
    check(p.is_file() and not any(Path(str(p)+suffix).exists() for suffix in ('-wal','-journal')),
          'source_not_frozen')
    return p,(p.stat().st_dev,p.stat().st_ino,p.stat().st_size,p.stat().st_mtime_ns)


def source_report(src):
    reports=src.execute('SELECT report FROM real_release LIMIT 2').fetchall()
    check(len(reports)==1,'release_count')
    report=json.loads(reports[0][0])
    prefix=report['prefix_sha256']
    check(report.get('scope')=='dblp-real' and report.get('rule')=='dblp-paper-1' and
          re.fullmatch('[0-9a-f]{64}',prefix) and 'dblp-real-'+prefix[:16]==VERSION,'source_version')
    check(report['real']==N and report['simulated']==0 and report['unique_doi']==N,'source_report')
    count=src.execute('SELECT count(*) FROM paper').fetchone()[0]
    unique=src.execute('SELECT count(*) FROM (SELECT DISTINCT work_id FROM paper WHERE work_id IS NOT NULL)').fetchone()[0]
    check(count==unique==N,'source_cardinality')
    return report


def rds_begin(db):
    # No writes, temp tables, schema changes or server-side persistent settings.
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
    check(db.execute("SHOW transaction_read_only").fetchone()[0]=='on','transaction_not_readonly')
    if getattr(getattr(db,'pgconn',None),'ssl_in_use',None) is None:
        row=db.execute("SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()").fetchone()
        check(row and row[0] is True,'rds_tls')
    else:
        check(bool(db.pgconn.ssl_in_use),'rds_tls')


def rds_check(db,report):
    rows=db.execute("""SELECT version,total,report FROM soff_a_read.current_batch
        JOIN soff_a_read.batch USING(version) WHERE scope='dblp-real' AND verified""").fetchall()
    check(rows==[(VERSION,N,report)],'rds_pointer_or_report')
    total=db.execute('SELECT count(*) FROM soff_a_read.paper WHERE version=%s',(VERSION,)).fetchone()[0]
    check(total==N,'rds_count')


def count_check(index):
    data=index.request('/_count',timeout=20)
    s=data['_shards']
    check(s['total']>0 and s['total']==s['successful'] and s['failed']==0 and not data.get('terminated_early'),
          'css_partial_shards')
    check(data['count']==N,'css_count')
    return s['total']


def reverse_scan(db,index,limit,ns):
    global DONE
    DONE=0
    last=None
    h1,h2=hashlib.sha256(),hashlib.sha256()
    batches=0
    while DONE<limit or limit==N:
        n=min(4000,limit-DONE) if DONE<limit else 1
        clause=' AND work_id>%s' if last else ''
        args=(VERSION,last,n) if last else (VERSION,n)
        stage('rds_scan')
        rows=db.execute('SELECT work_id,doi,folded,year FROM soff_a_read.paper WHERE version=%s'+clause+' ORDER BY work_id LIMIT %s',args).fetchall()
        stage('css_scan')
        query={'size':n,'sort':[{'work_id':'asc'}],'track_total_hits':True}
        if last:query['search_after']=[last]
        result=index.request('/_search',query,timeout=25)
        shards=result['_shards']
        check(shards['total']==shards['successful']==ns and shards['failed']==0 and not result.get('timed_out') and not result.get('terminated_early'),'partial_scan')
        check(result['hits']['total']=={'value':N,'relation':'eq'},'total')
        docs=result['hits']['hits']
        if DONE==limit:
            check(not rows and not docs,'extra_rows')
            break
        check(len(rows)==len(docs)==n,'short_page')
        stage('compare_ordered')
        for (wid,doi,folded,year),hit in zip(rows,docs):
            check(re.fullmatch('[0-9a-f]{64}',wid) and (last is None or wid>last),'id_order')
            check(hit['_index']=='soff-dev-a-m3-'+VERSION and 'error' not in hit,'wrong_index')
            check(hit['_id']==wid and hit['sort']==[wid],'different_id')
            check(hit['_source']==dict(work_id=wid,doi=doi,folded=folded,year=year),'projection')
            h1.update((wid+'\n').encode('ascii'))
            h2.update((hit['_id']+'\n').encode('ascii'))
            last=wid
            DONE+=1
        batches+=1
        if DONE%100000==0:emit('progress',batches=batches)
    check(DONE==limit and h1.digest()==h2.digest(),'sha_mismatch')
    return batches,h1.hexdigest(),h2.hexdigest()

def audit(path,limit,connect,index_factory):
    global DONE
    DONE=0
    stage('source')
    check(1<=limit<=N,'limit')
    p,initial=source_db(path)
    with closing(sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
        report=source_report(src)
        check(os.environ['PGSSLMODE']=='verify-full' and os.environ['PGDATABASE']=='soff_a_m3','db_conf')
        ix=index_factory(VERSION)
        check(ix.url.startswith('https://') and ix.url.endswith('/soff-dev-a-m3-'+VERSION),'index_conf')
        with connect() as db:
            stage('preflight')
            rds_begin(db)
            rds_check(db,report)
            ns=count_check(ix)
            emit('preflight',rds=N,css=N,real=N,simulated=0,requested=limit,rds_read_only=True,rds_tls_verified=True,css_tls_verified=True)
            batches,d1,d2=reverse_scan(db,ix,limit,ns)
            stage('after')
            db.rollback()
            rds_begin(db)
            rds_check(db,report)
            db.rollback()
            check(ns==count_check(ix) and source_db(p)==(p,initial),'changed')
        stage('source_sorted')
        h=hashlib.sha256()
        for wid, in src.execute('SELECT work_id FROM paper ORDER BY work_id LIMIT ?',(limit,)):
            h.update((wid+'\n').encode('ascii'))
        check(h.hexdigest()==d1==d2,'source_ordered_hash')
    full=limit==N
    emit('complete',full=full,passed=True,version=VERSION,batches=batches,unique_ids=full,counts_rechecked=True,
         rds_only=0 if full else None,css_only=0 if full else None,independent_reverse_scan=full,
         matched_ids=DONE,matched_projection=DONE,rds_id_sha256=d1,css_id_sha256=d2,source_id_sha256=h.hexdigest(),
         id_digest_order='ascending work_id + LF',assumes_immutable_index=True)

def main():
    try:
        check(len(sys.argv) in (2,3),'usage')
        limit=int(sys.argv[2]) if len(sys.argv)==3 else N
        stage('imports')
        sys.path.insert(0,str(Path.cwd()))
        from service.cloud import Index,connect
        audit(sys.argv[1],limit,connect,Index)
    except BaseException as exc:
        category=exc.args[0] if isinstance(exc,Mismatch) else {
            'KeyError':'missing_setting_or_field','ConnectionError':'connection','TimeoutError':'timeout',
            'OperationalError':'database_connection_or_statement','InsufficientPrivilege':'read_role_denied',
            'URLError':'https_unavailable','SSLCertVerificationError':'tls','HTTPError':'https_status',
            'ModuleNotFoundError':'dependency','KeyboardInterrupt':'interrupted',
            'FileNotFoundError':'source_or_certificate_missing','PermissionError':'file_permission',
            'RuntimeError':'upstream_or_configuration','QueryCanceled':'database_timeout'
        }.get(type(exc).__name__,'check_failed')
        extra={}
        if type(exc).__name__=='HTTPError' and type(getattr(exc,'code',None)) is int:
            extra['http_status']=exc.code
        emit('stopped',passed=False,where=STAGE,error=category,**extra)
        return 1
    return 0


if __name__=='__main__':
    sys.exit(main())
