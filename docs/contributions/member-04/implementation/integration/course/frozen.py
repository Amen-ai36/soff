"""Read only the verified local-course projection through an SSH stdio stream."""
import base64
import json
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from freeze_build import LOCK, fold, require, sha

ROOT=Path(__file__).resolve().parent
VERSION='soff-scale-1m-v1'
TYPES={'paper':1000000,'project':25,'patent':8,'award':36}
TOTAL=sum(TYPES.values())
PREFIX='/api/v1/'
SOURCE_HASH='e62d2fe3d737860c5d209dd373a12109a7af5ecb096e251f02d8650dbe6206fa'


def connect(path):
    db=sqlite3.connect(path.resolve(strict=True).as_uri()+'?mode=ro&immutable=1',uri=True)
    db.row_factory=sqlite3.Row
    try:
        row=db.execute('SELECT * FROM verified').fetchone()
        require(row and row['lock']==LOCK and row['scope']==VERSION and
                row['source_hash']==SOURCE_HASH and json.loads(row['counts'])==TYPES,'unverified')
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
    p=dict(pairs)
    if len(p)!=len(pairs) or p.get('scope')!=VERSION or p.get('simulated')!='false':
        return 400,{}
    if p.get('data_version')!=VERSION:
        return 409,{}
    if route=='statistics':
        return 200,dict(total=TOTAL,by_type=TYPES,data_version=VERSION,organizations=[],fields=[])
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
