"""Component diagnostic only. No external targets, live DB, proxy or session handling."""
import asyncio
import hashlib
import json
import math
import multiprocessing
import sqlite3
import sys
import time
from collections import Counter, OrderedDict
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import psutil
from aiohttp import ClientSession, ClientTimeout, TCPConnector, web
from service.domain import Service

PREFIX = '8eb60dc02b60a3150627234664fc5bf57a9b15b89d5c5aef6ccbabaa90ef9adc'
QUERIES = '268ce91831055c9029f676e9983e72d27c28b4f2232e0b348d825c15ff1295c1'
VERSION = 'dblp-real-' + PREFIX[:16]
STAGES = (10, 50, 100, 250, 500, 750, 1000)
ROOT = '/api/v1/'
SECONDS = 15
SCOPE = dict(scope='dblp-real', simulated=False)


class VersionCache:
    """One event loop. Cache only immutable, public, serialized objects."""
    def __init__(self, limit=256):
        self.limit = limit
        self.values = OrderedDict()
        self.pending = {}
        self.hits = self.misses = self.joined = 0

    async def read(self, version, key, build):
        ident = version, key
        if ident in self.values:
            self.hits += 1
            self.values.move_to_end(ident)
            return self.values[ident]
        if ident in self.pending:
            self.joined += 1
            return await asyncio.shield(self.pending[ident])

        async def produce():
            try:
                value = await build()
                self.values[ident] = value
                if len(self.values) > self.limit:
                    self.values.popitem(last=False)
                return value
            finally:
                self.pending.pop(ident, None)
        self.misses += 1
        task = self.pending[ident] = asyncio.create_task(produce())
        return await asyncio.shield(task)


def read_source(uri, path, query):
    with closing(sqlite3.connect(uri, uri=True)) as con:
        con.row_factory = sqlite3.Row
        service = Service(None, connection=con)
        if path == ROOT+'statistics':
            result = service.statistics(**SCOPE)
        elif path == ROOT+'works':
            result = service.search(**SCOPE, query=query, page_size=20)
        else:
            result = service.work_detail(path.removeprefix(ROOT+'works/'), **SCOPE)
        return json.dumps(dict(result, data_version=VERSION), ensure_ascii=False).encode()


def serve(db, pipe, uncached, split):
    async def main():
        uri = db.resolve(strict=True).as_uri()+'?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as con:
            report = json.loads(con.execute('SELECT report FROM real_release').fetchone()[0])
            if (report['prefix_sha256'] != PREFIX or report['real'] != 1000000 or report['simulated']
                    or con.execute('SELECT count(*) FROM paper').fetchone()[0] != 1000000):
                raise ValueError('unexpected input')
        cache = VersionCache()
        # Reserve capacity for cheap lookups when searches are queued.
        search_slots = asyncio.Semaphore(6)
        lookup_slots = asyncio.Semaphore(2) if split else search_slots

        async def handle(req):
            if req.headers.get('Cookie') or req.headers.get('Authorization'):
                raise web.HTTPForbidden()
            q = req.query.get('q', '')
            if set(req.query)-{'q'} or len(q)>100:
                raise web.HTTPBadRequest()

            async def build():
                slots = search_slots if req.path == ROOT+'works' else lookup_slots
                async with slots:
                    return await asyncio.to_thread(read_source, uri, req.path, q)
            if uncached:
                body = await build()
            else:
                body = await cache.read(VERSION, (req.path, q), build)
            return web.Response(body=body, content_type='application/json')

        app = web.Application()
        for suffix in ('statistics', 'works', 'works/{id}'):
            app.router.add_get(ROOT+suffix, handle)
        runner = web.AppRunner(app, access_log=None, keepalive_timeout=60)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0, backlog=2048)
        await site.start()
        pipe.send(runner.addresses[0][1])
        while await asyncio.to_thread(pipe.recv) == 'report':
            pipe.send([cache.hits, cache.misses, cache.joined])
        await runner.cleanup()
    asyncio.run(main())


def summary(samples):
    ordered = sorted(samples)
    return dict(n=len(samples), **{
        'p'+str(p): round(ordered[math.ceil(p*len(ordered)/100)-1], 2) if ordered else None
        for p in (50, 95, 99)})


async def exercise(port, queries, process, pipe, uncached):
    base = 'http://127.0.0.1:'+str(port)+ROOT
    server = psutil.Process(process.pid)
    async with ClientSession(connector=TCPConnector(limit=1000, keepalive_timeout=40),
                             timeout=ClientTimeout(total=15), trust_env=False) as client:
        async def stage(users, phase="repeat"):
            active = peak = pending = skipped = 0
            codes, seen, failures, resources = Counter(), set(), Counter(), []
            latencies = {k: [] for k in ('search','detail','stats')}
            start = time.monotonic()
            single_pass = phase != 'repeat'
            end = float('inf')
            server.cpu_percent()
            psutil.cpu_percent()

            async def sample(op, url, validate):
                nonlocal peak, pending
                before = time.monotonic()
                pending += 1
                peak = max(pending, peak)
                try:
                    async with client.get(base+url, allow_redirects=False) as response:
                        codes[response.status] += 1
                        if response.status != 200:
                            raise ValueError('HTTP '+str(response.status))
                        data = await response.json()
                        if data['data_version'] != VERSION or not validate(data):
                            raise ValueError('content')
                        latencies[op].append(1000*(time.monotonic()-before))
                        return data
                except Exception as exc:
                    failures[type(exc).__name__] += 1
                finally:
                    pending -= 1

            async def worker(i):
                nonlocal skipped, active
                active += 1
                last = None
                while not failures and time.monotonic()<end:
                    page = await sample('search','works?q='+quote(queries[i], safe=''),
                        lambda d: 0 <= d['total'] <= 1000000 and len(d['items']) == min(20,d['total'])
                        and all(not w['is_simulated'] and w['work_id'] for w in d['items'])
                        and (i!=99 or d['total']==0))
                    if page is None:
                        break
                    seen.add(i)
                    if page['items']:
                        last = page['items'][0]['work_id']
                    if last:
                        await sample('detail','works/'+quote(last,safe=''),
                                     lambda d: d['work_id']==last and not d['is_simulated'])
                    else:
                        skipped += 1
                    if failures:
                        break
                    await sample('stats','statistics',
                                 lambda d: d['total']==d['by_type']['paper']==1000000)
                    if single_pass and i+users>=100:
                        break
                    i = (i+users if single_pass else i+1) % 100

            async def monitor():
                while True:
                    await asyncio.sleep(1)
                    vm = psutil.virtual_memory()
                    cpu = psutil.cpu_percent()
                    resources.append([cpu,server.cpu_percent(),server.memory_info().rss//1048576,
                                      vm.available//1048576])
                    if vm.available < 2*1024**3 or (len(resources)>=3 and min(r[0] for r in resources[-3:])>90):
                        failures['resource'] += 1
                        return

            monitor_task = asyncio.create_task(monitor())
            tasks = []
            for i in range(users):
                if failures:
                    break
                if i and not i%25:
                    await asyncio.sleep(.05)
                tasks.append(asyncio.create_task(worker(i % len(queries))))
            if not single_pass:
                end = time.monotonic()+SECONDS
            await asyncio.gather(*tasks)
            monitor_task.cancel()
            await asyncio.gather(monitor_task, return_exceptions=True)
            elapsed = time.monotonic()-start
            metrics = {op:summary(v) for op,v in latencies.items()}
            passed = (not failures and len(seen)==100 and peak==active==users and
                      all(metrics[k]['n'] and metrics[k]['p95']<=limit
                          for k,limit in [('search',2000),('detail',2000),('stats',3000)]))
            pipe.send('report')
            print(json.dumps(dict(phase=phase, users=users, active=active, peak=peak, queries=len(seen),
                                  skipped=skipped, codes=codes, errors=failures, seconds=round(elapsed,3),
                                  rps=round(sum(codes.values())/elapsed,1), ms=metrics, resources=resources,
                                  cache=pipe.recv(), passed=passed)),flush=True)
            return passed
        if uncached:
            # Only one traversal, each word exactly once. Stop if the latency budget is missed.
            for users in (10, 50, 100):
                if not await stage(users,'uncached'):
                    await asyncio.sleep(2)
                    await stage(10,'uncached-recovery')
                    return False
            return True
        if not await stage(10,'first'):
            return False
        for users in STAGES:
            if not await stage(users):
                return False
        await asyncio.sleep(2)
        return await stage(10,'recovery')


if __name__ == '__main__':
    raw = Path(sys.argv[2]).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=QUERIES:
        raise SystemExit('unexpected queries')
    if sys.argv[3:] not in ([], ['--uncached'], ['--uncached', '--split']):
        raise SystemExit('expected database, queries.json and optional --uncached [--split]')
    uncached = bool(sys.argv[3:])
    parent, child = multiprocessing.Pipe()
    server = multiprocessing.Process(target=serve,args=(Path(sys.argv[1]),child,uncached,'--split' in sys.argv[3:]),daemon=True)
    server.start()
    child.close()
    try:
        if not parent.poll(60) or not asyncio.run(exercise(parent.recv(),json.loads(raw),server,parent,uncached)):
            raise SystemExit(1)
    finally:
        if server.is_alive():
            parent.send('stop')
        server.join(10)
        if server.is_alive():
            server.terminate()
            server.join()
