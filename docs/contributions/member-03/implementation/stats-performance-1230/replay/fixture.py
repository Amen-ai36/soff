"""Build only isolated synthetic rows. All operations stay under this helper directory."""
import hashlib, json, sqlite3, sys, time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parent
BASE = ROOT.parent / 'baseline'
NEW = ROOT.parent / 'a'
DB = ROOT / 'synthetic.sqlite3'
SCOPE = "statistics-synthetic-local"
TYPES = dict(paper=1_000_000, project=25, award=36, patent=8)
N = sum(TYPES.values())
SPEC = dict(scope=SCOPE, types=TYPES, simulated=True, version='synthetic-1', field_mod=17,
            institution_mod=97, missing_year_mod=11)
MANIFEST = hashlib.sha256(json.dumps(SPEC,sort_keys=True).encode()).hexdigest()
TID = MANIFEST[:32]
TREE = "91630b11dcde515734292438cbeb590eadc6b06b"

def check(ok,msg):
    if not ok: raise ValueError(msg)

def source(base):
    tree = json.loads((ROOT.parent/'a-tree.json').read_bytes())
    check(tree['sha']==TREE,"unexpected baseline tree")
    entries = {e['path']:e['sha'] for e in tree['tree'] if e['type']=='blob' and
               e['path'].startswith(('service/','etl/')) and e['path'].endswith(('.sql','.py'))}
    hashes = {}
    for path in sorted(entries):
        b = (base/path).read_bytes()
        h = hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()
        if base==BASE:check(h==entries[path],path)
        if h!=entries[path]: hashes[path]=h
    for p in (base/'service').glob('*.py'):
        if 'service/'+p.name not in entries:
            b=p.read_bytes()
            hashes['service/'+p.name]=hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()
    return dict(tree=TREE, checked=len(entries), changed=hashes)

def digest():
    with DB.open('rb') as fp: return hashlib.file_digest(fp,'sha256').hexdigest()

def build():
    code = source(BASE)
    check(not DB.exists(), "fixture already exists")
    start = time.perf_counter()
    sys.path.insert(0,str(BASE))
    from etl.pipeline import Pipeline
    p = Pipeline(DB)
    try:
        db=p.db
        db.execute("pragma max_page_count=130000")
        db.execute("pragma cache_size=-16384")
        db.execute("pragma temp_store=MEMORY")
        with p.transaction():
            db.execute("""insert into etl_task(id,request_key,scope,version,manifest_hash,manifest_path,batch_size,status)
                       values (?,?,?,1,?,'synthetic',200,'SUCCEEDED')""",(TID,TID,SCOPE,MANIFEST))
            db.execute("insert into etl_snapshot values (?,?,1,?,?)",(TID,SCOPE,MANIFEST,'2026-01-01T00:00:00+00:00'))
            db.execute("""
               with recursive seq(i) as (select 0 union all select i+1 from seq where i+1<?),
               entries as (
                 select i,printf('SIM-%07d',i) as wid,
                   case when i<1000000 then 'paper' when i<1000025 then 'project'
                        when i<1000061 then 'award' else 'patent' end as kind from seq
               )
               insert into etl_snapshot_entry(snapshot_id,work_id,work_type,simulated,projection)
               select ?,wid,kind,1,json_object('work_id',wid,'type',kind,'title','Synthetic '||i,
                   'year',case when i%11!=0 then 2000+i%25 end,'is_simulated',json('true'),
                   'field_ids',json_array('f'||(i%17)),'organization_ids',json_array('o'||(i%97)))
               from entries""", (N,TID))
            db.execute("insert into etl_published values (?,?)",(SCOPE,TID))
            summary=p._snapshot_summary(TID,Counter(NEW=N))
            check(summary['by_type']=={'real':{},'simulated':TYPES},'synthetic count')
            p._finish(TID,'SUCCEEDED',result=summary)
    finally:
        p.close()
    from service.domain import Service
    Service(DB).close()
    elapsed = time.perf_counter()-start
    out={'kind':'isolated-synthetic-only','rows':N,'summary':summary,'fixture':SPEC,'built_seconds':elapsed,
         'utc':datetime.now(timezone.utc).isoformat(),'database_bytes':DB.stat().st_size,
         'database_sha256':digest(),'baseline':code,'sqlite':sqlite3.sqlite_version}
    (ROOT/'synthetic.json').write_text(json.dumps(out,indent=2)+'\n','utf8')
    print('synthetic',N,'size',DB.stat().st_size,'seconds',round(elapsed,2),'baseline',code,flush=True)

if __name__=='__main__':build()
