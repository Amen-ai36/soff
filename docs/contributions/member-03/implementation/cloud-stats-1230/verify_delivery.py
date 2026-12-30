"""Recalculate recorded measurements and verify the sanitized cloud evidence. Offline only."""
from pathlib import Path
import sys,json,hashlib,subprocess
from datetime import datetime
D=Path(__file__).resolve().parent
def need(ok,reason):
    if not ok:raise ValueError(reason)
def load(file):return json.loads((D/file).read_bytes())
def records(name):return [json.loads(s) for s in (D/name).read_text(encoding='utf-8').splitlines()]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check_scan(name,n,full=True):
    rows=records('cloud/'+name+'.jsonl')
    st,z,exit=rows[0],rows[-2],rows[-1]
    need(st['stage']=='preflight' and st['rds']==st['css']==n and st['rds_tls_verified']
         and st['css_tls_verified'] and st['rds_read_only'],name+' transport or count')
    need(exit['code']==0 and exit['stage']=='audit_exit' and z['stage']=='complete'
         and z['counts_rechecked'] and z['passed'] and z['full']==full,name+' result')
    need(z['checked']==z['matched_ids']==st['requested']==(n if full else 100),name+' length')
    for a,b in zip(rows[:-2],rows[1:-1]):
        need(a['checked']<=b['checked'] and a['seconds']<=b['seconds'],name+' sequence')
    return z
def verify():
    need((D/'SHA256SUMS.txt').is_file(),'missing checksum manifest')
    lines=(D/'SHA256SUMS.txt').read_text(encoding='utf-8').splitlines()
    expected={s.split('  ',1)[1]:s.split('  ',1)[0] for s in lines}
    actual={p.relative_to(D).as_posix():sha(p) for p in D.rglob('*') if p.is_file() and p!=D/'SHA256SUMS.txt' and '__pycache__' not in p.parts}
    need(actual==expected and len(lines)==len(expected),'file checksum or unexpected file')
    need(load('build.json')['status']=='passed','local build')
    first=check_scan('paper-full',1000000)
    need(first['matched_ids']==first['content_matched'] and first['simulated']==0 and first['version_match']
         and first['id_differences']==0 and first['source_digest_matched'],'paper verification')
    rev=check_scan('paper-ordered',1000000)
    joint=check_scan('joint-full',1000069)
    need(rev['source_id_sha256']==rev['rds_id_sha256'] and rev['matched_projection']==1000000,'paper digest')
    src=load('cloud/joint-source.json')
    need(src['n']==1000069 and joint['rds_id_sha256']==src['id_sha256'] and joint['matched_bodies']==1000069,'joint digest')
    need(joint['types']=={'paper':1000000,'project':25,'award':36,'patent':8},'joint totals')
    for scan in [rev,joint]:
        need(scan['unique_ids'] and scan['rds_only']==scan['css_only']==0 and scan['independent_reverse_scan']
            and scan['rds_id_sha256']==scan['css_id_sha256'],'ordered comparison')
    check_scan('joint-post',1000069,False)
    live=records('cloud/production-final.jsonl')[-1]
    need(live['phase']=='production_verified' and live['release']=='c87b06a' and
         all(live[k] for k in ['api','adapter','tls','nginx','renewal_timer']),'production status')
    frozen=records('cloud/course-final.jsonl')[-1]
    need(frozen['phase']=='course_verified' and frozen['source_unchanged'] and frozen['scope']=='soff-scale-1m-v1','private snapshot')
    regression=records('cloud/joint-regression.jsonl')
    need(regression[0]['calibrated']==[142306,8,25,36] and regression[-1]['rds_css_and_snapshot_details_match']
         and regression[-1]['details']==90 and regression[-1]['query_count']==100,'course query calibration')
    for run,script,code in [('first','replay_precheck.py',1),('second','replay_precheck.py',1),('official','replay_public.py',0)]:
        r=subprocess.run([sys.executable,'-I','-B',str(D/script),str(D/run)],capture_output=True)
        need(r.returncode==code,run+' status / '+r.stderr.decode(errors='replace')[:120])
        result=json.loads(r.stdout)
        need(result==load(run+'-replay.json'),run+' metrics')
    need(result['passed'] and result['requests']==280,'public checks')
    strict=subprocess.run([sys.executable,'-I','-B',str(D/'replay_precheck.py'),str(D/'official')],capture_output=True)
    need(strict.returncode==0 and json.loads(strict.stdout)==result,'per-wave thresholds')
    res=records('cloud/host.jsonl')
    times=[datetime.fromisoformat(s['utc']).timestamp() for s in res]
    need(times[0]<datetime.fromisoformat(load('official/steady.json')['started_utc']).timestamp()
          and times[-1]>datetime.fromisoformat(load('official/burst.json')['finished_utc']).timestamp()
          and all(0<b-a<=8 for a,b in zip(times,times[1:])),'sampling')
    need('PASS homepage, script, statistics, page 200000 '+result['version'] in (D/'https-post.txt').read_text(encoding='utf8'),'https')
    print('PASS c87b06a | 1000000 papers | 1000069 joint | 100 queries | 90 details | 280 HTTPS reads')
if __name__=='__main__':verify()
