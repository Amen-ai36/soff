"""Read-only, aggregate-only cross-check for the isolated A joint release.
Run in the deployed A service root with its approved read environment.
python -B -u - [100] < audit_joint_cloud.py
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

TYPES={'paper':1000000,'project':25,'award':36,'patent':8}
TOTAL=sum(TYPES.values())
SLICE=3000
# Deployment-specific identifiers stay in the authorized read environment.
INDEX=os.environ.get('SOFF_A_JOINT_INDEX','')
TABLE=os.environ.get('SOFF_A_JOINT_TABLE','')
SELECT='SELECT work_id,kind,year,body FROM '
DBLP='dblp-real-8eb60dc02b60a315'
STAGE='arguments'
DONE=0
START=time.monotonic()


class Rejected(Exception):
    pass


def require(ok,label):
    if not ok:
        raise Rejected(label)


def stage(label):
    global STAGE
    STAGE=label


def emit(name,**kw):
    print(json.dumps(dict(stage=name,checked=DONE,seconds=round(time.monotonic()-START,3),**kw),
                     separators=(',',':')),flush=True)


def read_tx(db):
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
    db.execute("SET LOCAL statement_timeout='30s'")
    require(db.execute('SHOW transaction_read_only').fetchone()==('on',),'not_readonly')
    ssl=getattr(getattr(db,'pgconn',None),'ssl_in_use',None)
    if ssl is None:
        row=db.execute('SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()').fetchone()
        ssl=row and row[0]
    require(bool(ssl),'rds_tls')


def rds_totals(db):
    rows=db.execute('SELECT kind,count(*) FROM '+TABLE+' GROUP BY kind').fetchall()
    require(len(rows)==len(TYPES) and dict(rows)==TYPES,'rds_type_totals')


def shards(data,initial=None):
    d=data['_shards']
    n=d['total']
    require(type(n) is int and n>0 and d['successful']==n and d['failed']==0 and
            not data.get('timed_out') and not data.get('terminated_early'),'partial_search')
    require(initial is None or n==initial,'shards_changed')
    return n


def css_total(index,initial=None):
    data=index.request('/_count',timeout=30)
    require(data['count']==TOTAL,'css_count')
    n=shards(data,initial)
    summary=index.request('/_search',{'size':0,'track_total_hits':True,
                             'aggs':{'k':{'terms':{'field':'kind','size':8}}}},timeout=30)
    shards(summary,n)
    totals=summary['hits']['total']
    agg=summary['aggregations']['k']
    require(totals['relation']=='eq' and totals['value']==TOTAL and
            agg['sum_other_doc_count']==0 and agg['doc_count_error_upper_bound']==0 and
            len(agg['buckets'])==len(TYPES) and
            {b['key']:b['doc_count'] for b in agg['buckets']}==TYPES,'css_type_totals')
    return n


def fetch_rds(db,after,limit):
    if after is None:
        return db.execute(SELECT+TABLE+' ORDER BY work_id ASC LIMIT %s',(limit,)).fetchall()
    return db.execute(SELECT+TABLE+' WHERE work_id>%s ORDER BY work_id ASC LIMIT %s',(after,limit)).fetchall()


def fetch_css(index,after,limit,nshards):
    q={'size':limit,'sort':[{'work_id':'asc'}],'track_total_hits':True}
    if after is not None:
        q['search_after']=[after]
    data=index.request('/_search',q,timeout=40)
    shards(data,nshards)
    total=data['hits']['total']
    require(total['relation']=='eq' and total['value']==TOTAL,'css_total_hits')
    return data['hits']['hits']


def object_body(b):
    if isinstance(b,str):
        b=json.loads(b)
    require(isinstance(b,dict),'invalid_body')
    return json.dumps(b,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def scan(db,index,limit,nshards):
    global DONE
    DONE=0
    rkey=ckey=None
    rsum,csum=hashlib.sha256(),hashlib.sha256()
    seen=Counter()
    milestone=50000
    previous=time.monotonic()
    batches=0
    while DONE<limit:
        n=min(SLICE,limit-DONE)
        stage('rds_page')
        rows=fetch_rds(db,rkey,n)
        require(len(rows)==n,'rds_short_page')
        stage('css_page')
        hits=fetch_css(index,ckey,n,nshards)
        require(len(hits)==n,'css_short_page')
        stage('page_comparison')
        for (wid,kind,year,body),item in zip(rows,hits):
            require(isinstance(wid,str) and re.fullmatch('[a-zA-Z0-9_-]{1,128}',wid)
                    and (rkey is None or wid>rkey),'rds_id_order')
            require(item['_index']==INDEX and 'error' not in item,'unexpected_index')
            cwid=item['_id']
            require(item['sort']==[cwid] and (ckey is None or cwid>ckey),'css_id_order')
            src=item['_source']
            require(set(src)=={'work_id','kind','year','title','body'},'css_projection')
            require(cwid==src['work_id']==wid,'id_difference')
            require(kind in TYPES and kind==src['kind'],'kind_difference')
            require(year==src['year'] and type(year)==type(src['year']),'year_difference')
            require(object_body(body)==object_body(src['body']),'body_difference')
            require(isinstance(src['body'],dict) and isinstance(src['title'],str)
                    and src['title']==src['body'].get('title'),'title_difference')
            seen[kind]+=1
            rsum.update((wid+'\n').encode('ascii'))
            csum.update((cwid+'\n').encode('ascii'))
            rkey,ckey=wid,cwid
            DONE+=1
        batches+=1
        del rows,hits
        if DONE>=milestone or time.monotonic()-previous>=35:
            emit('progress',batches=batches)
            while milestone<=DONE: milestone+=50000
            previous=time.monotonic()
    if limit==TOTAL:
        stage('rds_eof')
        require(not fetch_rds(db,rkey,1),'rds_extra')
        stage('css_eof')
        require(not fetch_css(index,ckey,1,nshards),'css_extra')
        require(dict(seen)==TYPES,'scan_type_totals')
    require(rsum.digest()==csum.digest() and DONE==limit,'digest_or_count')
    return dict(seen),rsum.hexdigest(),csum.hexdigest(),batches


def audit(limit,connect,index_factory):
    global DONE
    DONE=0
    require(1<=limit<=TOTAL,'invalid_limit')
    stage('configuration')
    require(os.environ.get('PGSSLMODE')=='verify-full' and os.environ.get('PGDATABASE')=='soff_a_m3',
            'invalid_rds_configuration')
    require(re.fullmatch(r'soff_a_read\.[a-z_][a-z0-9_]{0,62}',TABLE)
            and re.fullmatch(r'soff-dev-a-[a-z0-9][a-z0-9_-]{0,180}',INDEX)
            and INDEX!='soff-dev-a-m3-'+DBLP,'invalid_release_identifiers')
    ix=index_factory(DBLP)
    require(ix.url.startswith('https://') and ix.url.endswith('/soff-dev-a-m3-'+DBLP),'css_configuration')
    ix.url=ix.url.rsplit('/',1)[0]+'/'+INDEX
    stage('rds_before')
    with connect() as db:
        read_tx(db)
        rds_totals(db)
        stage('css_before')
        ns=css_total(ix)
        emit('preflight',rds=TOTAL,css=TOTAL,types=TYPES,shards=ns,requested=limit,
             rds_repeatable_read=True,rds_read_only=True,rds_tls_verified=True,css_tls_verified=True)
        seen,rhash,chash,batches=scan(db,ix,limit,ns)
        db.rollback()
        # Confirm visibility again in a fresh snapshot.
        stage('rds_after')
        read_tx(db)
        rds_totals(db)
        db.rollback()
        stage('css_after')
        css_total(ix,ns)
    full=limit==TOTAL
    emit('complete',passed=True,full=full,scope='joint_A_frozen_4_types',types=seen,expected_types=TYPES,
         batches=batches,shards=ns,counts_rechecked=True,matched_bodies=DONE,
         matched_ids=DONE,id_sha256=rhash,rds_id_sha256=rhash,css_id_sha256=chash,
         id_digest_order='ascending work_id + LF',independent_reverse_scan=full,
         rds_only=0 if full else None,css_only=0 if full else None,
         unique_ids=full,source_comparison='external',requires_immutable_css_index=True)


def main():
    try:
        require(len(sys.argv) in (1,2),'usage')
        limit=int(sys.argv[1]) if len(sys.argv)==2 else TOTAL
        stage('imports')
        sys.path.insert(0,str(Path.cwd()))
        from service.cloud import Index,connect
        audit(limit,connect,Index)
        return 0
    except BaseException as exc:
        kind=type(exc).__name__
        error=exc.args[0] if isinstance(exc,Rejected) else {
            'KeyError':'missing_setting_or_field','ValueError':'invalid_input','JSONDecodeError':'invalid_json',
            'TypeError':'field_type','OperationalError':'database_connection_or_statement',
            'InsufficientPrivilege':'permission_denied','UndefinedTable':'table_missing',
            'QueryCanceled':'query_timeout','TimeoutError':'timeout','URLError':'https_unavailable',
            'SSLCertVerificationError':'tls','HTTPError':'https_status','ImportError':'dependency',
            'ModuleNotFoundError':'dependency','KeyboardInterrupt':'interrupted',
            'FileNotFoundError':'dependency','PermissionError':'file_permission',
            'RuntimeError':'upstream_or_configuration'
        }.get(kind,'check_failed')
        extra={}
        if kind=='HTTPError' and type(getattr(exc,'code',None)) is int:
            extra['http_status']=exc.code
        emit('stopped',passed=False,where=STAGE,error=error,**extra)
        return 1


if __name__=='__main__':
    sys.exit(main())
