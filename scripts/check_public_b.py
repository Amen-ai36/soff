"""Read-only HTTPS probe. No response bodies, hostnames, account data or secrets in output."""
import argparse, datetime as dt, http.client, ssl, hashlib, re, json
from urllib.parse import urlsplit
from pathlib import Path

PATHS = ('/api/v1/b/catalog-status','/api/v1/b/works?page_size=1','/api/v1/b/stats/types',
         '/api/v1/works?page_size=1','/api/v1/statistics/distributions?dimension=type')
KINDS = {'paper','project','patent','award'}

def check(test, message):
    if not test:
        raise ValueError(message)

def validate(rel, hashes, pages):
    n, version, counts = rel['real'], rel['data_version'], rel['types']
    check(type(n) is int and n>=1000000 and rel['formal'] is True and rel['ids_match'] is True
          and type(rel['simulated']) is int and rel['simulated']==0, 'formal')
    check(isinstance(version,str) and version.strip() and set(counts)==KINDS
          and all(type(c) is int and c>0 for c in counts.values()) and sum(counts.values())==n,'types')
    for supplied, key in zip(hashes,('manifest_sha256','b_manifest_sha256'),strict=True):
        check(re.fullmatch('[0-9a-f]{64}',supplied) and supplied==rel[key],'freeze')
    status, web, ws, api, stats = pages
    check(status['real_count']==n and type(status['simulation_count']) is int and status['simulation_count']==0,'counts')
    for p in (web,ws,api,stats):
        check(p.get('data_version')==version,'version')
    for listing in (web,api):
        check(listing['total']==n and len(listing['items'])==1,'list')
    row=api['items'][0]
    check(row['simulation'] is False and row['work_id'] and row['work_id']==web['items'][0]['id'],'projection')
    for p,k in ((ws,'type'),(stats,'id')):
        check(p['denominator']==n and len(p['groups'])==4 and
              {g[k]:g['count'] for g in p['groups']}==counts,'distribution')

def fetch(host, port, path, log):
    conn=http.client.HTTPSConnection(host, port, timeout=10, context=ssl.create_default_context())
    try:
        conn.request('GET', path, headers={'Accept':'application/json'})
        r=conn.getresponse()
        log[path]=r.status
        check(r.status==200 and r.headers.get_content_type()=='application/json','http')
        raw=r.read(1048577)
        check(len(raw)<=1048576,'size')
        return json.loads(raw)
    finally:
        conn.close()

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('base')
    ap.add_argument('release',type=Path)
    ap.add_argument('shared_sha256')
    ap.add_argument('b_sha256')
    args=ap.parse_args()
    u=urlsplit(args.base)
    if u.scheme!='https' or not u.hostname or u.username is not None or u.path not in ('','/') or u.query or u.fragment:
        ap.error('Use the authorized B HTTPS origin only.')
    report=dict(utc=dt.datetime.now(dt.timezone.utc).isoformat(),passed=False,statuses={})
    try:
        rel=json.loads(args.release.read_text('utf-8-sig'))
        pages=[fetch(u.hostname,u.port,p,report['statuses']) for p in PATHS]
        validate(rel,(args.shared_sha256,args.b_sha256),pages)
        report.update(passed=True,version_digest=hashlib.sha256(rel['data_version'].encode()).hexdigest()[:12],
                      real=rel['real'],types=rel['types'])
    except (OSError,http.client.HTTPException,KeyError,IndexError,ValueError,AttributeError,TypeError) as exc:
        report['failure']=type(exc).__name__
    print(json.dumps(report))
    return 0 if report['passed'] else 1

if __name__=='__main__':
    raise SystemExit(main())
