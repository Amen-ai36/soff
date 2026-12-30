"""Recalculate reported percentiles and throughput without any private data or network."""
import gzip, hashlib, json, math
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
def data(name):
    return json.loads((ROOT/(name+'.json')).read_bytes())

def check(ok, message):
    if not ok:
        raise ValueError(message)

def ranks(times, summary):
    times.sort()
    check(times and all(math.isfinite(t) and t>0 for t in times), 'latency')
    for p in (50,95,99):
        check(times[math.ceil(len(times)*p/100)-1] == summary[f'p{p}_ms'],f'p{p}')

def verify_small(name,fixture):
    doc=data(name)
    check(doc['database_sha256']==fixture['database_sha256'] and
          doc['simulated']==fixture['rows'] and doc['real']==0,'fixture changed')
    check(doc['source']['tree']==fixture['baseline']['tree'],'wrong baseline')
    check(doc['endpoint'].endswith('simulated=true'),'not explicitly simulated')
    samples=doc['samples']
    report=doc['summary']
    check(len(samples)==report['samples']==report['http_200'] and
          report['incorrect']==report['errors']==0,name+' counts')
    ranks([r['ms'] for r in samples],report)
    workers=report['workers']
    check(workers=={'wave':30,'ten':10}.get(report['run'],1),'workers')
    check(len(samples)=={'wave':30,'ten':1000}.get(report['run'],20),'samples')
    check(sorted((x['worker'],x['iteration']) for x in samples)==
          [(i,j) for i in range(workers) for j in range(len(samples)//workers)],'samples incomplete')
    check(all(0<=x['start_s']<report['seconds'] for x in samples),'sample times')
    check(abs(len(samples)/report['seconds']-report['requests_per_second'])<=
          0.0001+len(samples)*1e-6/(report['seconds']**2),'rate')
    print(name,len(samples),'GETs','p95 (ms)',report['p95_ms'],'RPS',report['requests_per_second'])
    return doc

def verify_steady(fixture,pin):
    s=data('steady')
    check(s['database_sha256']==fixture['database_sha256'] and s['version']==fixture['summary']['snapshot_id'],
          'fixture')
    check(s['source']==pin['source'] and s['response_sha256']==pin['response_sha256'],'API version')
    check(s['endpoint']==pin['endpoint'] and s['simulated']==fixture['rows'] and s['real']==0,'mode')
    check(s['types']==fixture['fixture']['types'],'type counts')
    check(s['passed'] and s['workers']==10 and s['p95_limit_ms']==3000,'target')
    trace=ROOT/'steady.csv.gz'
    with trace.open('rb') as fp:
        check(hashlib.file_digest(fp,'sha256').hexdigest()==s['sample_sha256'],'compressed sample digest')
    durations={'warmup':30,'measure':300}
    samples={k:[] for k in durations}
    per_worker={k:Counter() for k in durations}
    timeline={k:{} for k in durations}
    seen_measure=False
    with gzip.open(trace,'rt',encoding='ascii') as src:
        check(src.readline().strip()=='phase,start_ns,worker,latency_ns,result','trace schema')
        for line in src:
            phase,start,worker,latency,status=line.rstrip().split(',')
            check(phase in durations and status=='200','request error')
            if phase=='measure':
                seen_measure=True
            else:
                check(not seen_measure,'reordered phases')
            start,latency=int(start),int(latency)
            check(start>=timeline[phase].get(worker,0) and latency>0,'worker overlap')
            check(start+latency<=s[phase]['elapsed_seconds']*1e9+1,'outside measurement')
            timeline[phase][worker]=start+latency
            samples[phase].append(latency/1e6)
            per_worker[phase][worker]+=1
    check(datetime.fromisoformat(s['warmup']['finished_utc'])<=datetime.fromisoformat(s['measure']['started_utc']),
          'phase overlap')
    for phase,duration in durations.items():
        block=s[phase]
        check(block['passed'] and block['elapsed_seconds']>=block['planned_seconds']==duration,'phase duration')
        check(block['failures']==0 and block['statuses']=={'200':len(samples[phase])},'status')
        check(block['success_by_worker']==per_worker[phase] and set(per_worker[phase])==set(map(str,range(10))),
              'worker coverage')
        check(min(timeline[phase].values())>=(duration-0.2)*1e9,'early exit')
        check(block['requests']==len(samples[phase]) and block['p95_ms']<=s['p95_limit_ms'],'latency target')
        check(round(len(samples[phase])/block['elapsed_seconds'],3)==block['throughput_success_per_s'],'throughput')
        ranks(samples[phase],block)
        print(phase,len(samples[phase]),'GETs','p95 (ms)',block['p95_ms'],'RPS',block['throughput_success_per_s'])

def main():
    fixture=data('synthetic')
    check(fixture['rows']==fixture['summary']['simulated_count']==1_000_069
          and fixture['summary']['real_public_count']==0 and fixture['fixture']['simulated'],'synthetic fixture')
    check(fixture['fixture']['types']==dict(paper=1000000,award=36,project=25,patent=8),'fixture counts')
    check(len(data('aborted')['cases'])==2 and not any(c['passed'] for c in data('aborted')['cases']),
          'incomplete attempts')
    old=verify_small('old',fixture)
    new=verify_small('new-final',fixture)
    check(old['response_sha256']==new['response_sha256'] and old['endpoint']==new['endpoint'],'legacy drift')
    typed=verify_small('type-final',fixture)
    for name in ['ten-final','wave-final']:
        doc=verify_small(name,fixture)
        check(typed['response_sha256']==doc['response_sha256'] and typed['source']==doc['source'],
              'distributed version')
    verify_steady(fixture,typed)
    print('PASS: isolated synthetic statistics checks only')

if __name__=='__main__':main()
