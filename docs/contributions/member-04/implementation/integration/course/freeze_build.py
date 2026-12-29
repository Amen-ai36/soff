"""SPEC-M4-015. Construct a new private read model, never replace a running DB."""
import hashlib
import json
import shutil
import sqlite3
import sys
import unicodedata
import zipfile
from pathlib import Path

from etl.normalize import RULE_VERSION, doi, strong_key
from etl.sources import digest, json_text, parse_source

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


def rows(z, spec, folder):
    for src in spec['sources']:
        policy = parse_source(folder/'manifest.json',src)
        require(policy.approved and not policy.is_simulated, 'unapproved')
        h = hashlib.sha256()
        n = 0
        with z.open(src['path']) as f:
            for raw in f:
                h.update(raw)
                r = json.loads(raw)
                kind = src['type']
                require(not r.get('deleted') and r['title'] and r['id'],'unavailable')
                data = {k:r[k] for k in policy.display_fields}
                if kind=='paper':
                    data['doi'] = doi(data['doi'])
                    data['authors'] = [{'name':a['name']} for a in data['authors']]
                key = strong_key(kind,data)
                require(key and len(str(r['year']))==4,'invalid identity')
                wid = digest([spec['scope'],False,kind,key])
                ref = {'paper':'doi','project':'funder_award_id','award':'notice_id',
                       'patent':'publication_number'}[kind]
                yield (wid,src['id'],r['id'],kind,int(r['year']),fold(r['title']),
                       fold(data[ref]),json_text(data))
                n += 1
                if n%100000==0:
                    require(shutil.disk_usage(folder).free>3*1024**3,'disk reserve')
                    print('loaded',n,flush=True)
        require(n==src['records'] and h.hexdigest()==src['sha256'],'source mismatch')


def build(folder, archive, target):
    require(sha(folder/'freeze.json')==LOCK,'freeze')
    lock=json.loads((folder/'freeze.json').read_bytes())
    require(lock['rules']['a']==RULE_VERSION and lock['status']=='frozen','version')
    require(sha(archive)==lock['archive_sha256'],'archive')
    for name,value in lock['sha256'].items():
        require(sha(folder/name)==value,'metadata')
    require(shutil.disk_usage(folder).free>4*1024**3,'space')
    target.touch(exist_ok=False,mode=0o600)
    db=sqlite3.connect(target)
    db.executescript("""
        PRAGMA temp_store=FILE;
        PRAGMA cache_size=-65536;
        CREATE TABLE work(wid TEXT NOT NULL,source TEXT NOT NULL,external TEXT NOT NULL,
            kind TEXT NOT NULL,year INTEGER NOT NULL,folded TEXT,ref TEXT,body TEXT);
    """)
    with zipfile.ZipFile(archive) as z:
        for name in ('manifest.json','manifest-b.json'):
            require(z.read(name)==(folder/name).read_bytes(),'manifest')
        spec=json.loads(z.read('manifest.json'))
        require(spec['scope']==spec['dataset_version']==lock['dataset_version'],'scope')
        db.executemany('INSERT INTO work VALUES(?,?,?,?,?,?,?,?)',rows(z,spec,folder))
    db.commit()
    db.executescript("""
        CREATE UNIQUE INDEX identity ON work(wid);
        CREATE UNIQUE INDEX provenance ON work(source,external);
        CREATE INDEX by_type ON work(kind,year DESC,wid);
        CREATE INDEX recent ON work(year DESC,wid);
        CREATE INDEX identifier ON work(ref);
        CREATE VIRTUAL TABLE titles USING fts5(folded,content='work',content_rowid='rowid',tokenize='trigram');
        INSERT INTO titles(titles) VALUES('rebuild');
        INSERT INTO titles(titles,rank) VALUES('integrity-check',1);
    """)
    counts=dict(db.execute('SELECT kind,count(*) FROM work GROUP BY kind'))
    require(counts==lock['by_type'] and sum(counts.values())==lock['real'] and not lock['simulated'],'counts')
    h=hashlib.sha256()
    for row in db.execute('SELECT source,external,kind FROM work ORDER BY 1,2,3'):
        h.update((json.dumps(row,separators=(',',':'))+'\n').encode())
    require(h.hexdigest()==lock['ordered_source_sha256'],'source IDs')
    for a,b in [('work','titles_docsize'),('titles_docsize','work')]:
        require(not db.execute(f'SELECT rowid FROM {a} EXCEPT SELECT rowid FROM {b} LIMIT 1').fetchone(),'index IDs')
    require(db.execute('PRAGMA quick_check').fetchone()==('ok',),'integrity')
    db.execute('CREATE TABLE verified(lock TEXT,scope TEXT,counts TEXT,source_hash TEXT)')
    db.execute('INSERT INTO verified VALUES(?,?,?,?)',(LOCK,spec['scope'],json_text(counts),h.hexdigest()))
    db.commit()
    db.close()
    print('verified',counts,h.hexdigest())


if __name__=='__main__':
    build(*map(Path,sys.argv[1:]))
