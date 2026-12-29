import json,sys,subprocess as sp,urllib.request as u,urllib.parse as url,hashlib
from pathlib import Path
from frozen import LOCK
if not __debug__:
    sys.exit('Run without -O')
folder=Path(sys.argv[1])
assert hashlib.sha256((folder/'freeze.json').read_bytes()).hexdigest()==LOCK
lock=json.loads((folder/'freeze.json').read_bytes())
raw=(folder/'queries.json').read_bytes()
assert hashlib.sha256(raw).hexdigest()==lock['sha256']['queries.json']
p=sp.Popen([sys.executable,'-B',str(Path(__file__).with_name('preview.py')),sys.argv[2],'--test','--frozen'],stdout=sp.PIPE)
try:
 entry=p.stdout.readline().decode().strip()
 base=entry.split('/?')[0]+'/api/v1/'
 token=entry.split('#open/')[1]
 version=lock['dataset_version']
 def get(route,**kw):
  path=base+route+'?'+url.urlencode(dict(scope=version,simulated='false',data_version=version,**kw))
  with u.urlopen(u.Request(path,headers={'X-Course':token}),timeout=15) as r:
   d=json.load(r);assert d['data_version']==version
   return d
 stats=get('statistics');assert stats['by_type']==lock['by_type'] and stats['total']==1000069
 success=0
 for term,total in zip(json.loads(raw),lock['calibration']['title_hits']):
  d=get('works',q=term,page_size=20,page=1)
  assert d['total']==total and len(d['items'])==min(total,20)
  if total:
   item=d['items'][0];assert get('works/'+item['work_id'])==item and item['is_simulated']==False
   success+=1
 for params,total in zip(lock['probes']['filters'],lock['calibration']['filter_totals']):
  assert get('works',**params)['total']==total
 print('End-to-end OK: 100 terms,', success,'details, 4 filters, stats')
finally:
 p.terminate();p.wait()
