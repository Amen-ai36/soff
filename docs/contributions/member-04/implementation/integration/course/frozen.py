"""Read only the verified local-course projection through an SSH stdio stream."""
import base64
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

LOCK = 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec'


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(file):
    h = hashlib.sha256()
    with file.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def fold(value):
    return ' '.join(unicodedata.normalize('NFKC',value).casefold().split())

ROOT=Path(__file__).resolve().parent
VERSION='soff-scale-1m-v1'
TYPES={'paper':1000000,'project':25,'patent':8,'award':36}
TOTAL=sum(TYPES.values())
PREFIX='/api/v1/'
SOURCE_HASH='e62d2fe3d737860c5d209dd373a12109a7af5ecb096e251f02d8650dbe6206fa'


def counts(db):
    rows=db.execute('SELECT lock,scope,source_hash,counts FROM verified LIMIT 2').fetchall()
    if len(rows)!=1 or tuple(rows[0][:3])!=(LOCK,VERSION,SOURCE_HASH):
        raise RuntimeError('invalid release')
    data=json.loads(rows[0][3])
    if data!=TYPES or any(type(n) is not int for n in data.values()):
        raise RuntimeError('invalid counts')
    return data


def context(route,params):
    key=json.dumps([LOCK,VERSION,route,params],sort_keys=True,separators=(',',':'))
    return hashlib.sha256(key.encode()).hexdigest()


def distribution(db,p,kinds):
    allowed={'dimension','query_context','year_from','year_to','scope','simulated','data_version'}
    if (p.get('dimension')!='type' or p.keys()-allowed or not set(kinds)<=TYPES.keys()
            or len(set(kinds))!=len(kinds)):
        return 400,{}
    low,high=p.get('year_from','1000'),p.get('year_to','9999')
    if not all(re.fullmatch('[1-9][0-9]{3}',v) for v in (low,high)) or low>high:
        return 400,{}
    key=context('distribution',[sorted(kinds),low,high,'type'])
    if p.get('query_context',key)!=key:
        return 409,{}
    try:
        totals=counts(db)
        if (low,high)!=('1000','9999'):
            # Four indexed ranges on by_type(kind,year,wid); never parse publication bodies.
            totals={kind:db.execute('SELECT count(*) FROM work WHERE kind=? AND year BETWEEN ? AND ?',
                                    (kind,int(low),int(high))).fetchone()[0] for kind in totals}
    except (ValueError,TypeError,RuntimeError,sqlite3.Error):
        return 503,{}
    filtered={k:v if not kinds or k in kinds else 0 for k,v in totals.items()}
    denominator=sum(filtered.values())
    groups=[dict(id=k,count=n,rank=1+sum(v>n for v in filtered.values()),
                 share=n/denominator if denominator else None)
            for k,n in sorted(filtered.items(),key=lambda x:(-x[1],x[0]))]
    db_file=db.execute('PRAGMA database_list').fetchone()[2]
    updated=datetime.fromtimestamp(Path(db_file).stat().st_mtime,timezone.utc) if db_file else datetime.now(timezone.utc)
    return 200,dict(data_version=VERSION,query_context=key,updated_at=updated.isoformat(),
                    dimension='type',groups=groups,denominator=denominator,unknown_count=0,
                    counting_rule='按冻结版本内唯一成果编号计数，每条成果只归入一种类型')


def connect(path):
    db=sqlite3.connect(path.resolve(strict=True).as_uri()+'?mode=ro&immutable=1',uri=True)
    db.row_factory=sqlite3.Row
    try:
        try:
            counts(db)
        except RuntimeError as exc:
            raise ValueError('unverified') from exc
    except Exception:
        db.close()
        raise
    return db


def project(row):
    return dict(json.loads(row['body']),work_id=row['wid'],type=row['kind'],source_id=row['source'],
                year=row['year'],is_simulated=False,data_version=VERSION)


def search(db,p):
    page,size=int(p.get('page','1')),int(p.get('page_size','20'))
    lo,hi=int(p.get('year_from','1000')),int(p.get('year_to','9999'))
    sort=p.get('sort','relevance')
    q=fold(p.get('q',''))
    require(1<=page<=TOTAL and 1<=size<=100 and 1000<=lo<=hi<=9999 and
            len(q)<=200 and '\x00' not in q and sort in ('year_desc','year_asc','relevance'),'parameters')
    filters=['year BETWEEN ? AND ?']
    values=[lo,hi]
    if 'type' in p:
        require(p['type'] in TYPES,'type')
        filters.append('kind=?')
        values.append(p['type'])
    if q:
        if db.execute('SELECT 1 FROM work WHERE ref=? LIMIT 1',(q,)).fetchone():
            filters.append('ref=?')
            values.append(q)
        else:
            terms=set(q.split())
            long=['"'+t.replace('"','""')+'"' for t in sorted(terms) if len(t)>=3]
            if long:
                filters.append('rowid IN (SELECT rowid FROM titles WHERE titles MATCH ?)')
                values.append(' AND '.join(long))
            for t in sorted(terms):
                if len(t)<3:
                    filters.append('instr(folded,?)>0')
                    values.append(t)
    sql=' FROM work WHERE '+' AND '.join(filters)
    count=db.execute('SELECT count(*)'+sql,values).fetchone()[0]
    order='year ASC,wid' if sort=='year_asc' else 'year DESC,wid'
    if q and sort=='relevance':
        order='(folded=?) DESC,'+order
        values.append(q)
    offset=(page-1)*size
    items=[]
    if offset<count:
        items=[project(r) for r in db.execute('SELECT *'+sql+' ORDER BY '+order+' LIMIT ? OFFSET ?',
                                              [*values,size,offset])]
    return dict(items=items,page=page,page_size=size,total=count,data_version=VERSION)


def dispatch(db,uri):
    path=urlsplit(uri)
    if not uri.startswith(PREFIX) or path.fragment:
        return 404,{}
    route=path.path[len(PREFIX):]
    if route=='catalog' and not path.query:
        return 200,dict(metadata=dict(scope=VERSION,counts=TYPES,freeze=LOCK))
    pairs=parse_qsl(path.query,keep_blank_values=True,strict_parsing=True,max_num_fields=12)
    kinds=[]
    if route=='statistics/distributions':
        kinds=[value for key,value in pairs if key=='type']
        pairs=[pair for pair in pairs if pair[0]!='type']
    p=dict(pairs)
    if len(p)!=len(pairs) or p.get('scope')!=VERSION or p.get('simulated')!='false':
        return 400,{}
    if p.get('data_version')!=VERSION:
        return 409,{}
    if route=='statistics/distributions':
        return distribution(db,p,kinds)
    if route=='statistics':
        try:
            by_type=counts(db)
        except (ValueError,TypeError,RuntimeError,sqlite3.Error):
            return 503,{}
        return 200,dict(total=sum(by_type.values()),by_type=by_type,data_version=VERSION,organizations=[],fields=[])
    if route=='works':
        return 200,search(db,p)
    if re.fullmatch('works/[0-9a-f]{64}',route):
        r=db.execute('SELECT * FROM work WHERE wid=?',(route[6:],)).fetchone()
        if r:
            return 200,project(r)
    return 404,{}


def verify(db):
    folder=ROOT/'freeze-v1'
    require(sha(folder/'freeze.json')==LOCK,'lock')
    lock=json.loads((folder/'freeze.json').read_bytes())
    require(sha(folder/'queries.json')==lock['sha256']['queries.json'],'query set')
    terms=json.loads((folder/'queries.json').read_bytes())
    require(len(terms)==len(lock['calibration']['title_hits'])==100,'queries')
    require(dict(db.execute('SELECT kind,count(*) FROM work GROUP BY kind'))==TYPES,'types')
    args=dict(scope=VERSION,simulated='false',data_version=VERSION)
    for i,(term,n) in enumerate(zip(terms,lock['calibration']['title_hits']),1):
        code,data=dispatch(db,PREFIX+'works?'+urlencode(dict(args,q=term,page_size=20)))
        require(code==200 and data['total']==n and len(data['items'])==min(n,20),f'query {i}')
        if n:
            w=data['items'][0]
            require(dispatch(db,PREFIX+'works/'+w['work_id']+'?'+urlencode(args))==(200,w),'detail')
    for p,n in zip(lock['probes']['filters'],lock['calibration']['filter_totals']):
        data=search(db,p)
        require(data['total']==n and all(w['type']==p['type'] and p['year_from']<=w['year']<=p['year_to']
                                         for w in data['items']),'filter')
    require(dispatch(db,PREFIX+'works?'+urlencode(dict(args,data_version='old')))[0]==409,'version')
    for pair in lock['probes']['homonyms']:
        names=[json.loads(db.execute("SELECT body FROM work WHERE source='dblp' ORDER BY rowid LIMIT 1 OFFSET ?",
                                     (i-1,)).fetchone()[0])['authors'][j-1]['name'] for i,j in pair]
        require(names[0]!=names[1] and len({re.sub(r' [0-9]{4}$','',name) for name in names})==1,'homonyms')
    print('PASS 100 queries, detail round trips, 4 filters, counts, version rejection, 2 name pairs')


def serve():
    marker=ROOT/'enabled'
    db=connect(ROOT/'frozen.sqlite')
    for line in sys.stdin.buffer:
        try:
            if marker.read_text().strip()!=LOCK or len(line)>4096:
                raise OSError
            status,payload=dispatch(db,line.strip().decode('ascii'))
            if marker.read_text().strip()!=LOCK:
                raise OSError
        except ValueError:
            status,payload=400,{}
        except (OSError,sqlite3.Error):
            status,payload=503,{}
        print(status,base64.b64encode(json.dumps(payload).encode()).decode(),flush=True)


if __name__=='__main__':
    if sys.argv[1:]==['--verify']:
        verify(connect(ROOT/'frozen.sqlite'))
    else:
        serve()
