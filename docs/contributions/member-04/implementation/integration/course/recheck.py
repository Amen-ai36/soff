"""SPEC-A-STATS-01: isolated Linux acceptance. No external listener, data or credentials in reports."""
import base64
from contextlib import closing
from datetime import datetime, timezone
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import resource
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode

import course_perf
import frozen
import perf_a
from frozen import require


def event(phase, **kw):
    print("event "+json.dumps(dict(phase=phase, **kw)), flush=True)


def emit(name, data):
    print("file "+name+" "+base64.b64encode(data).decode("ascii"), flush=True)


def snapshot():
    mem = Path('/proc/meminfo').read_text()
    available = int(next(x for x in mem.splitlines() if x.startswith('MemAvailable:')).split()[1])
    cpu = list(map(int, Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    io = {k:int(v) for k,v in (x.split(':') for x in Path('/proc/self/io').read_text().splitlines())}
    return dict(utc=datetime.now(timezone.utc).isoformat(), process_cpu_s=time.process_time(),
                host_ticks=sum(cpu), host_idle=cpu[3]+cpu[4], available_kib=available,
                free_bytes=shutil.disk_usage(tempfile.gettempdir()).free,
                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                disk_read_bytes=io['read_bytes'], disk_write_bytes=io['write_bytes'],
                load1=os.getloadavg()[0])


def check_database(release):
    release.guard()
    event('checking_physical_ids')
    with closing(frozen.connect(release.path)) as db:
        require(db.execute("PRAGMA quick_check").fetchone()[0]=='ok','integrity')
        totals=dict(db.execute('SELECT kind,count(*) FROM work GROUP BY kind'))
        require(frozen.counts(db)==totals, 'counts')
        for a,b in [('work','titles_docsize'),('titles_docsize','work')]:
            require(not db.execute(f'SELECT rowid FROM {a} EXCEPT SELECT rowid FROM {b} LIMIT 1').fetchone(),
                    'rowid reconciliation')
        require(not db.execute('SELECT 1 FROM work GROUP BY wid HAVING count(*)>1 LIMIT 1').fetchone(), 'identity')
        h=hashlib.sha256()
        for row in db.execute('SELECT source,external,kind FROM work ORDER BY 1,2,3'):
            h.update((json.dumps(tuple(row),separators=(',',':'))+'\n').encode())
        require(h.hexdigest()==frozen.SOURCE_HASH,'ordered source set')
    release.guard()
    return dict(real=sum(totals.values()), simulated=0, types=totals, ordered_source_sha256=h.hexdigest(),
                sqlite_fts_missing=0,sqlite_fts_extra=0,duplicate_work_ids=0,
                scope='A frozen SQLite/FTS5 private HTTP loopback',rds_css_verified=False,
                version=frozen.VERSION,freeze_sha256=frozen.LOCK,scholar_mapping='unverified',
                python=list(sys.version_info[:3]),sqlite=sqlite3.sqlite_version,cpu_count=os.cpu_count())


def calibrate(port, token, release):
    queries, totals = perf_a.inputs(release.freeze)
    begin = time.monotonic()
    with closing(http.client.HTTPConnection('127.0.0.1',port,timeout=30)) as client:
        def get(url,expected=200,auth=token):
            client.request('GET',url,headers={'X-Course':auth})
            r=client.getresponse()
            if r.status!=expected:
                event('calibration_rejected',status=r.status,expected=expected,
                      endpoint='detail' if url.startswith('/api/v1/works/') else
                      'search' if url.startswith('/api/v1/works?') else 'stats')
            require(r.status==expected,'HTTP status')
            return json.load(r)
        url='/api/v1/statistics/distributions?dimension=type'
        get(url,403,'anonymous')
        get(url+'&query_context=old',409)
        get(url+'&simulated=true',400)
        perf_a.check('stats',get(url),None)
        filters=[]
        lock=json.loads((release.freeze/'freeze.json').read_bytes())
        for args,n in zip(lock['probes']['filters'],lock['calibration']['filter_totals']):
            result=get('/api/v1/works?'+urlencode(args))
            require(result['total']==n and result['data_version']==frozen.VERSION and
                    len(result['items'])==min(n,20) and all(row['type']==args['type'] and
                        args['year_from']<=row['year']<=args['year_to'] for row in result['items']),'filter')
            dist=get(url+'&'+urlencode(args))
            require(dist['denominator']==n and sum(g['count'] for g in dist['groups'])==n,'filter count')
            filters.append(n)
        hits=0
        observed=[]
        for i,(term,n) in enumerate(zip(queries,totals)):
            route='/api/v1/works?'+urlencode(dict(q=term,page=1,page_size=20,sort='relevance'))
            page=get(route)
            key=perf_a.check('search',page,n)
            observed.append(page['total'])
            if key:
                if not re.fullmatch('[0-9a-f]{64}',key):
                    event('invalid_work_id',query_index=i,length=len(key))
                    raise ValueError('work identifier')
                require(get('/api/v1/works/'+key)==page['items'][0], 'detail')
                hits+=1
            if i%25==24:
                event('calibration',completed=i+1)
        return dict(calibration_seconds=round(time.monotonic()-begin,3),
                    matched_queries=len(queries),nonempty=hits,empty=len(queries)-hits,
                    title_hits=observed, reference_differences=0, detail_matches=hits,
                    filters=filters,denied_anonymous=True,old_context_conflict=True)


def main():
    root=Path(__file__).resolve().parent
    release=course_perf.Release(root)
    host=snapshot()
    require(host['available_kib']>800*1024 and host['free_bytes']>512*1024**2,'insufficient reserves')
    pre=check_database(release)
    event('reconciled',real=pre['real'])
    with tempfile.TemporaryDirectory(prefix='soff-a-check-') as temp, course_perf.serve(release) as (port,token):
        out=Path(temp)
        pre.update(calibrate(port,token,release))
        emit('preflight.json',json.dumps(pre,indent=2).encode())
        event('load',warmup=30,steady=300)
        stop=threading.Event()
        samples=[snapshot()]
        def watch():
            while not stop.wait(5):
                samples.append(snapshot())
                if len(samples)%6==1:
                    event('sampling',seconds=(len(samples)-1)*5)
        watcher=threading.Thread(target=watch,daemon=True)
        watcher.start()
        try:
            result=perf_a.run(port,token,release.freeze,out)
        finally:
            stop.set()
            watcher.join()
            samples.append(snapshot())
        release.guard()
        with closing(frozen.connect(release.path)) as db:
            require(frozen.counts(db)==pre['types'],'final counts')
        emit('resources.json',json.dumps(samples,indent=2).encode())
        emit('summary.json',(out/'summary.json').read_bytes())
        emit('samples.jsonl.gz',gzip.compress((out/'samples.jsonl').read_bytes(),compresslevel=4,mtime=0))
        event('complete',passed=result['passed'],timed=result.get('requests',0))
        require(result['passed'],'performance gate')


if __name__=='__main__':
    main()
