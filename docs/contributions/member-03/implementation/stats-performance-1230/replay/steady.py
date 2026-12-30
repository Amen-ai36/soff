"""Bounded 10-worker local synthetic-only type distribution stability measurement."""
from datetime import datetime, timezone
import gzip, hashlib, http.client, json, math, os, platform, sqlite3, sys, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from run import TYPE, peak_rss
from fixture import DB, NEW, ROOT, N, SCOPE, TID, TYPES, source, check, digest
WORKERS = 10
WARM, MEASURE = 30,300
VERSION = '2026-01-01T00:00:00+00:00'
now = time.perf_counter_ns
def utc():return datetime.now(timezone.utc).isoformat()


def validate(data):
    d=json.loads(data)
    check(d['data_version']==TID and d['updated_at']==VERSION and d['dimension']=='type' and
          d['denominator']==N and d['unknown_count']==0 and d['query_context'] and d['counting_rule'],
          'metadata mismatch')
    groups=d['groups']
    check(len(groups)==len(TYPES) and {r['id']:r['count'] for r in groups}==TYPES,'count mismatch')
    for g in groups:
        check(g['rank']==1+sum(n>g['count'] for n in TYPES.values()),'rank')
        check(math.isclose(g['share'],g['count']/N),'share')


def main():
    metadata=json.loads((ROOT/'synthetic.json').read_text('utf8'))
    check(metadata['database_sha256']==digest() and metadata['rows']==N,'fixture mismatch')
    code=source(NEW)
    for name in ['steady.json','steady.csv.gz']:
        check(not (ROOT/name).exists(),'result already exists')
    os.environ['SOFF_STATS_SCOPE']=SCOPE
    sys.path.insert(0,str(NEW))
    from service.api import create_server,Handler
    Handler.log_message=lambda *a:None
    server=create_server(DB,host='127.0.0.1',port=0)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    def visit(conn, prior_socket):
        t0=now()
        try:
            conn.request("GET",TYPE,headers={"Connection":"keep-alive"})
            r=conn.getresponse()
            if int(r.getheader('Content-Length','-1')) not in range(1,16385):
                return t0,now()-t0,-2
            body=r.read()
            dt=now()-t0
            if r.status!=200:return t0,dt,r.status
            if r.will_close or conn.sock is not prior_socket:return t0,dt,-3
            validate(body)
            if hashlib.sha256(body).hexdigest()!=expected:return t0,dt,-2
            return t0,dt,200
        except (OSError,http.client.HTTPException):return t0,now()-t0,-1
        except (KeyError,ValueError,TypeError):return t0,now()-t0,-2
    # Initial valid response also pins every byte of metadata for subsequent checks.
    try:
        c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=8)
        c.request('GET',TYPE)
        response=c.getresponse()
        body=response.read()
        c.close()
        check(response.status==200,'initial status')
        validate(body)
        expected=hashlib.sha256(body).hexdigest()
        def phase(pool, label, duration):
            barrier=threading.Barrier(WORKERS+1, timeout=15)
            stop=threading.Event()
            def worker(worker_id):
                rows=[]
                conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=8)
                try:
                    barrier.wait()
                    conn.connect()
                    prior_socket=conn.sock
                    while now()<deadline and not stop.is_set():
                        t0,dt,result=visit(conn,prior_socket)
                        rows.append((t0-start,worker_id,dt,result))
                        if result!=200:stop.set()
                finally:
                    conn.close()
                return rows
            jobs=[pool.submit(worker,i) for i in range(WORKERS)]
            started=utc()
            cpu=time.process_time()
            start=now()
            deadline=start+duration*10**9
            barrier.wait()
            rows=[r for job in jobs for r in job.result()]
            elapsed=(now()-start)/10**9
            cpu=time.process_time()-cpu
            finished=utc()
            peak=peak_rss()
            distribution=Counter(r[-1] for r in rows)
            success=sorted(r[2] for r in rows if r[3]==200)
            pct={f'p{p}_ms':success[math.ceil(len(success)*p/100)-1]/10**6 if success else None for p in (50,95,99)}
            stats=dict(phase=label,started_utc=started,finished_utc=finished,planned_seconds=duration,
                       elapsed_seconds=elapsed,process_cpu_seconds=cpu,peak_process_rss_bytes=peak,
                       requests=len(rows),statuses=dict(distribution),failures=len(rows)-len(success),
                       throughput_success_per_s=round(len(success)/elapsed,3),**pct)
            stats['success_by_worker']=dict(Counter(r[1] for r in rows if r[3]==200))
            stats['passed']=(elapsed>=duration and len(rows)==len(success) and
                             len(stats['success_by_worker'])==WORKERS and pct['p95_ms']<=3000)
            print(json.dumps(stats),flush=True)
            return rows,stats
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            warm,warm_stats=phase(pool,'warmup',WARM)
            check(warm_stats['passed'],'warmup failed')
            measured,stats=phase(pool,'measure',MEASURE)
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
    check(digest()==metadata['database_sha256'],'database changed')
    check(source(NEW)==code,'source changed')
    with gzip.open(ROOT/'steady.csv.gz','xt',encoding='ascii',newline='',compresslevel=4) as out:
        out.write('phase,start_ns,worker,latency_ns,result\n')
        for label,rows in (('warmup',warm),('measure',measured)):
            for offset,i,dt,status in sorted(rows):out.write(f'{label},{offset},{i},{dt},{status}\n')
    report={'scope':'synthetic isolated HTTP loopback only, type distribution only, no external service',
            'format':'Each phase has its own monotonic origin. -1 transport, -2 wrong body, -3 interrupted persistence.',
            'endpoint':TYPE,'version':TID,'simulated':N,'real':0,'types':TYPES,
            'workers':WORKERS,'request_mode':'closed loop per worker, no pacing or retry, one persistent loopback connection per worker per phase, checked on each GET. Wall time includes connection setup, latencies exclude initial TCP connect.',
            'percentile_method':'nearest rank, successful responses, start through HTTP body read',
            'p95_limit_ms':3000,'process_note':'server and load driver share the Python process',
            'database_bytes':metadata['database_bytes'],'database_sha256':digest(),
            'source':code,'python':platform.python_version(),'sqlite':sqlite3.sqlite_version,
            'platform':platform.system(),'response_sha256':expected,
            'warmup':warm_stats,'measure':stats,'passed':warm_stats['passed'] and stats['passed'],
            'sample_sha256':hashlib.sha256((ROOT/'steady.csv.gz').read_bytes()).hexdigest()}
    (ROOT/'steady.json').write_text(json.dumps(report,indent=2)+'\n','utf8')
    check(report['passed'],'steady checks failed')

if __name__=='__main__':main()
