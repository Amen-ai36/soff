"""Stream a read-only verification of A's DBLP paper release, not the joint four-type dataset.
Run in the deployed A project directory with its existing read-role environment:
    python -B -u - <paper-sqlite> [sample-size] < audit_cloud.py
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


def compare(rows,db,index,digest):
    keys=[row[0] for row in rows]
    check(len(keys)==len(set(keys)) and all(re.fullmatch('[0-9a-f]{64}',k) for k in keys),'source_keys')
    stage('rds_batch')
    actual=db.execute("SELECT "+FIELDS+" FROM soff_a_read.paper WHERE version=%s AND work_id=ANY(%s)",
                      (VERSION,keys)).fetchall()
    check(len(actual)==len(rows) and {r[0] for r in actual}==set(keys),'rds_key_difference')
    check(sorted(actual)==sorted(rows),'rds_content')
    stage('css_batch')
    # Use the searchable view, not unrefreshed documents in the transaction log.
    data=index.request('/_mget?realtime=false',{'ids':keys},timeout=30)
    docs=data['docs']
    check(len(docs)==len(rows),'css_batch_length')
    check(all(doc.get('found') is True and 'error' not in doc and
              doc.get('_index')=='soff-dev-a-m3-'+VERSION for doc in docs),'css_document_state')
    check({doc['_id'] for doc in docs}==set(keys),'css_key_difference')
    expected={r[0]:dict(work_id=r[0],doi=r[2],folded=r[4],year=r[5]) for r in rows}
    check({d['_id']:d['_source'] for d in docs}==expected,'css_content')
    for key in keys:digest.update((key+'\n').encode('ascii'))


def audit(path,limit,connect,index_factory):
    global DONE
    DONE=0
    check(1<=limit<=N,'sample_size')
    stage('source')
    p,original=source_db(path)
    with ExitStack() as handles:
        src=handles.enter_context(closing(sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True)))
        report=source_report(src)
        stage('configuration')
        check(os.environ.get('PGSSLMODE')=='verify-full' and os.environ.get('PGDATABASE')=='soff_a_m3',
              'unexpected_rds_configuration')
        index=index_factory(VERSION)
        check(index.url.startswith('https://') and index.url.endswith('/soff-dev-a-m3-'+VERSION),
              'unexpected_index')
        stage('rds_open')
        with connect() as db:
            stage('rds_before')
            rds_begin(db)
            rds_check(db,report)
            stage('css_before')
            shards=count_check(index)
            emit('preflight',source=N,rds=N,css=N,real=N,simulated=0,source_distinct=N,
                 requested=limit,rds_read_only=True,rds_tls_verified=True,css_tls_verified=True,
                 shards=shards,profile='A-DBLP-paper')
            digest=hashlib.sha256()
            clock=time.monotonic()
            cursor=handles.enter_context(closing(src.execute("SELECT "+FIELDS+" FROM paper ORDER BY rowid")))
            while DONE<limit:
                stage('source_batch')
                rows=cursor.fetchmany(min(STEP,limit-DONE))
                check(bool(rows),'source_truncated')
                compare(rows,db,index,digest)
                DONE+=len(rows)
                if DONE%50000==0 or time.monotonic()-clock>25:
                    emit('progress')
                    clock=time.monotonic()
            stage('source_after')
            check(source_db(path)==(p,original),'source_changed')
            full=DONE==N
            if full:
                check(not cursor.fetchone() and digest.hexdigest()==ORIGINAL,'source_digest')
            db.rollback()
            # New snapshot ensures the published pointer is still the same at the end.
            stage('rds_after')
            rds_begin(db)
            rds_check(db,report)
            db.rollback()
            stage('css_after')
            check(count_check(index)==shards,'shard_count_changed')
            check(source_db(path)==(p,original),'source_changed')
    # Every source key has exactly one match. Equal cardinality pre/post excludes extra
    # keys on immutable releases. No independent CSS scan or cross-database atomicity.
    emit('complete',passed=True,full=full,profile='A-DBLP-paper',real=N,simulated=0,shards=shards,
         source_digest_matched=full if full else None,version_match=True,counts_rechecked=True,
         rds_fields=7,css_fields=4,content_matched=DONE,matched_ids=DONE,
         reverse_method='unique_source_plus_inclusion_and_equal_counts' if full else None,
         id_differences=0 if full else None,assumes_immutable_index=True,independent_reverse_scan=False)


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
