"""Only loopback HTTP, one explicitly synthetic SQLite snapshot, no live service or external input."""
import argparse
import hashlib
import http.client
import json
import math
import os
import platform
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture import BASE, NEW, DB, ROOT, SCOPE, TYPES, TID, N, source, check, digest

LEGACY = '/api/v1/statistics?scope='+SCOPE+'&simulated=true'
TYPE = '/api/v1/statistics/distributions?dimension=type&simulated=true'


def peak_rss():
    if sys.platform == 'win32':
        import ctypes as c
        # PeakWorkingSetSize is the first pointer-sized field after cb and PageFaultCount.
        proc = c.windll.kernel32.GetCurrentProcess
        proc.restype = c.c_void_p
        data = c.create_string_buffer(80)
        ok = c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(proc()), c.byref(data), c.sizeof(data))
        check(ok,'memory counters unavailable')
        return int(c.c_size_t.from_buffer(data,8).value)
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform=='darwin' else 1024)


def groups(prefix,mod):
    return sorted([[prefix+str(i),len(range(i,N,mod))] for i in range(mod)], key=lambda r: (-r[1],r[0]))


EXPECTED = dict(total=N,by_type=TYPES,unknown_year_count=len(range(0,N,11)),
                fields=groups('f',17),organizations=groups('o',97))


def main():
    p=argparse.ArgumentParser()
    p.add_argument("run", choices=['old','new','type','ten','wave'])
    p.add_argument("--final",action="store_true",help="archive separately after server changes")
    args=p.parse_args()
    url = LEGACY if args.run in ('old','new') else TYPE
    workers, rounds = {'ten':(10,100),'wave':(30,1)}.get(args.run,(1,20))
    base=BASE if args.run=='old' else NEW
    evidence=ROOT/(args.run+('-final' if args.final else '')+'.json')
    check(not evidence.exists(),'choose an unused run')
    metadata=json.loads((ROOT/'synthetic.json').read_text('utf8'))
    check(metadata['database_sha256']==digest() and metadata['rows']==N,'fixture mismatch')
    code=source(base)
    os.environ['SOFF_STATS_SCOPE']=SCOPE
    sys.path.insert(0,str(base))
    from service.api import create_server, Handler
    # Disable only local request logging. The API, response serialization and HTTP server stay unchanged.
    Handler.log_message=lambda *a:None
    server=create_server(DB,host='127.0.0.1',port=0)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    started=datetime.now(timezone.utc).isoformat()
    def read():
        t=time.perf_counter()
        conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=90)
        try:
            conn.request('GET',url)
            response=conn.getresponse()
            data=response.read()
        finally:
            conn.close()
        elapsed=time.perf_counter()-t
        check(response.status==200, f'HTTP {response.status}')
        obj=json.loads(data)
        if url==LEGACY:
            check(obj==EXPECTED,'unexpected legacy aggregation')
        else:
            check(obj['data_version']==TID and obj['dimension']=='type'
                  and obj['denominator']==N and obj['unknown_count']==0
                  and len(obj['groups'])==4 and {r['id']:r['count'] for r in obj['groups']}==TYPES,'type mismatch')
        return t, round(1000*elapsed,4), hashlib.sha256(data).hexdigest()
    try:
        _,cold,expected=read()
        print(args.run,"first_ms",cold,"peak_bytes",peak_rss(),flush=True)
        barrier=threading.Barrier(workers+1,timeout=40)
        def worker(i):
            barrier.wait()
            out=[]
            for j in range(rounds):
                t,elapsed,stamp=read()
                check(stamp==expected,'response changed')
                out.append((t,i,j,elapsed))
                if workers==1 and j%5==0: print("sample",j,elapsed,flush=True)
            return out
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs=[pool.submit(worker,i) for i in range(workers)]
            cpu=time.process_time()
            begin=time.perf_counter()
            barrier.wait()
            samples=sorted(x for f in jobs for x in f.result())
            wall=time.perf_counter()-begin
            cpu=time.process_time()-cpu
        peak=peak_rss()
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
    check(metadata['database_sha256']==digest(),'database changed')
    check(source(base)==code,'code changed during test')
    times=sorted(s[-1] for s in samples)
    pcts={f'p{pct}_ms':times[math.ceil(len(times)*pct/100)-1] for pct in (50,95,99)}
    summary=dict(run=args.run,samples=len(samples),http_200=len(samples),incorrect=0,errors=0,
                 workers=workers,first_ms=cold,seconds=round(wall,6),requests_per_second=round(len(samples)/wall,4),
                 peak_process_rss_bytes=peak,process_cpu_seconds=round(cpu,6),**pcts)
    details={'scope':'loopback synthetic HTTP, statistics only, process warmed by one request',
             'endpoint':url,'simulated':N,'real':0,'source':code,'sqlite':sqlite3.sqlite_version,
             'python':platform.python_version(),'platform':platform.system(),'utc':started,
             'database_sha256':metadata['database_sha256'],'database_bytes':metadata['database_bytes'],
             'response_sha256':expected,'summary':summary,
             'percentile_method':'nearest rank on measured GETs, request start through full response body',
             'samples':[dict(start_s=round(t-begin,6),worker=i,iteration=j,ms=v) for t,i,j,v in samples]}
    with evidence.open('x',encoding='utf8') as out:json.dump(details,out,indent=2)
    print(json.dumps(summary),flush=True)

if __name__=='__main__':main()
