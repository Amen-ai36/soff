"""Compare the two checked-out smoke inputs and joint manifests. Never publish or modify inputs."""
import csv,json,hashlib,sys,html,unicodedata
from pathlib import Path

def read(p):
    return json.loads(p.read_bytes())

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def need(ok,msg):
    if not ok: raise ValueError(msg)

def records(folder,entry):
    p=folder/entry['path']
    need(p.parent.resolve()==folder.resolve() and sha(p)==entry['sha256'],'smoke source digest')
    if p.suffix=='.csv':
        with p.open(encoding='utf-8-sig',newline='') as f:
            return list(csv.DictReader(f))
    return [json.loads(s) for s in p.read_text(encoding='utf8').splitlines() if s]

def key(text):
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())

def run(a,b,smoke):
    left=a/'etl/fixtures'
    right=b/'etl_b/fixtures/soff-smoke-v1'
    m=left/'manifest.json'
    need(sha(m)==sha(right/'manifest.json')==smoke['manifest_sha256'],'smoke manifest mismatch')
    data={}
    for s in read(m)['sources']:
        x=records(left,s)
        need(x==records(right,s),'smoke rows differ')
        data[s['id']]=x
    num=sum(map(len,data.values()))
    need(num==smoke['a']['read']==smoke['b']['read'],'unaccounted input')
    for k in 'ab':
        counts=smoke[k]
        need(sum(counts[q] for q in ('new','duplicate','quarantine','review','filtered'))==num,'dispositions')
    x,y=data['paper-a'][0],data['paper-b'][0]
    need(key(html.unescape(x['title']))==key(y['title']) and key(x['title'])!=key(y['title']),'unexpected title')
    need(x['doi'].lower().removeprefix('https://doi.org/')==y['doi'].lower().removeprefix('doi:'),'DOI')
    root=a/'docs/contributions/member-02/deployment/joint-1229'
    report=read(root/'compare.json')
    ma,mb=root/'manifest.json',root/'manifest-b.json'
    common,conv=read(ma),read(mb)
    need(sha(ma)==report['manifest_sha256']==conv['converted_from_manifest_sha256'],'joint A digest')
    need(sha(mb)==report['b_manifest_sha256']==read(root/'full-b.json')['manifest_sha256'],'joint B digest')
    need(sorted((e['path'],e['sha256']) for e in common['sources'])==sorted((e['path'],e['sha256']) for e in conv['converted_files']),'converted')
    audit=read(root/'full-a-audit.json')
    need(audit['input_digest']==audit['snapshot_digest'] and audit['simulated']==0 and
         audit['public']==report['total']==sum(report['identical_rows'].values())==read(root/'full-b.json')['result']['counts']['valid'],'record count')
    return dict(smoke_input_counts={k:len(v) for k,v in data.items()},smoke=smoke,simulated_patent=data['patent'][0]['publication_number'],
                same_doi=True,normalized_equal_without_unescape=False,normalized_equal_after_unescape=True,
                candidate_manifests=report,manifest_status=common['status'],types=audit['by_type'],
                scope='Recomputed smoke files and manifests. Full-scale values from archived reports; no independent full B source-ID audit.')
if __name__=='__main__':
    a,b,smoke=map(Path,sys.argv[1:])
    print(json.dumps(run(a,b,read(smoke)),indent=2,ensure_ascii=False))
