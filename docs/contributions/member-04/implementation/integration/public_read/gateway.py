"""SPEC-M4-013. Private loopback adapter for the sealed A public DBLP release."""
import asyncio
import hashlib
import json
import os
import re
import time
from collections import OrderedDict
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qsl

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar, TCPConnector, web
from yarl import URL


STATS = '/api/v1/statistics?scope=dblp-real&simulated=false'
ROUTE = re.compile(r'/api/v1/(statistics|works(?:/[0-9a-f]{64})?)')
PARAMS = {'scope','simulated','q','type','year_from','year_to','page','page_size','sort','data_version'}
SOURCE = 'http://127.0.0.1:8080'
LIMIT = 4 * 1024 * 1024


class Reply(NamedTuple):
    status: int
    body: bytes


UNAVAILABLE = Reply(503,b'{"category":"DEPENDENCY_UNAVAILABLE","message":"Public catalog unavailable"}')


def classify(uri, version):
    route, _, query = uri.partition('?')
    if not ROUTE.fullmatch(route) or len(query)>2048:
        return None
    try:
        pairs = parse_qsl(query,keep_blank_values=True,errors='strict',strict_parsing=True,max_num_fields=12)
    except ValueError:
        return None
    values = dict(pairs)
    if (len(pairs)!=len(values) or not values.keys() <= PARAMS or
            values.get('scope')!='dblp-real' or values.get('simulated')!='false' or
            values.get('data_version',version)!=version):
        return None
    return route


def decode(reply):
    try:
        data = json.loads(reply.body)
        return data if isinstance(data,dict) else {}
    except (ValueError,UnicodeError):
        return {}


def same_release(data,batch):
    return (data.get('data_version'),data.get('updated_at')) == batch[:2]


def valid(reply, route, batch):
    if reply.status!=200:
        return False
    data = decode(reply)
    if not same_release(data,batch):
        return False
    if route == '/api/v1/statistics':
        types = data.get('by_type')
        return isinstance(types,dict) and types.get('paper')==data.get('total')==batch[2]
    if route == '/api/v1/works':
        items = data.get('items')
        total, page, size = (data.get(k) for k in ('total','page','page_size'))
        return (all(type(n) is int for n in (total,page,size)) and 0 <= total <= batch[2]
                and page>0 and 1<=size<=100 and isinstance(items,list)
                and len(items)==max(0,min(size,total-(page-1)*size))
                and all(isinstance(w,dict) and w.get('is_simulated') is False
                        and w.get('work_id') for w in items))
    return data.get('is_simulated') is False and data.get('work_id')==route.rsplit('/',1)[-1]


class Gateway:
    def __init__(self, read, batch, *, interval=.08, current=lambda: True):
        self.read, self.batch, self.current = read, batch, current
        self.interval = interval
        self.ttl = 90
        self.max_bytes = 32*1024*1024
        self.bytes = 0
        self.cache = OrderedDict()
        self.pending = {}
        self.slots = asyncio.Semaphore(4)
        self.waiting = None
        self.probe_lock = asyncio.Lock()
        self.next_check = 0
        self.generation = 0

    def clear(self):
        self.cache.clear()
        self.bytes = 0
        self.generation += 1

    async def probe(self):
        # Seal the group BEFORE starting the authoritative read. Later arrivals
        # must wait for their own check, including while a previous check runs.
        async with self.probe_lock:
            await asyncio.sleep(max(0,self.next_check-time.monotonic()))
            self.waiting = None
            self.next_check = time.monotonic()+self.interval
            result = await self.read(STATS)
            if not valid(result,'/api/v1/statistics',self.batch):
                self.clear()
            return result

    async def check(self):
        if self.waiting is None:
            self.waiting = asyncio.create_task(self.probe())
        return await asyncio.shield(self.waiting)

    async def fetch(self, uri):
        try:
            await asyncio.wait_for(self.slots.acquire(),timeout=2)
        except asyncio.TimeoutError:
            return UNAVAILABLE
        try:
            return await self.read(uri)
        finally:
            self.slots.release()

    async def fill(self, key, uri, route, generation):
        try:
            result = await self.fetch(uri)
            size = len(result.body)
            if (generation==self.generation and size<=min(524288,self.max_bytes)
                    and valid(result,route,self.batch) and self.current()):
                while self.cache and (len(self.cache)>=512 or self.bytes+size>self.max_bytes):
                    self.bytes -= len(self.cache.popitem(last=False)[1][1].body)
                self.cache[key] = time.monotonic(), result
                self.bytes += size
            return result
        finally:
            self.pending.pop(key,None)

    async def get(self, uri):
        route = classify(uri,self.batch[0])
        if not route or not self.current():
            return await self.fetch(uri)
        if route == '/api/v1/statistics':
            reply = await self.check()
            if reply.status==200 and not valid(reply,route,self.batch):
                return await self.fetch(uri)
            return reply

        key = hashlib.sha256(uri.encode()).digest()
        entry = self.cache.get(key)
        task = self.pending.get(key)
        if entry and time.monotonic()-entry[0] >= self.ttl:
            self.bytes -= len(self.cache.pop(key)[1].body)
            entry = None
        if not entry and not task:
            if len(self.pending)>=32:
                return UNAVAILABLE
            task = self.pending[key] = asyncio.create_task(self.fill(key,uri,route,self.generation))
            return await asyncio.shield(task)

        if task:
            result = await asyncio.shield(task)
            if result.status!=200:
                return result
            entry = self.cache.get(key)
            if not entry:
                return await self.fetch(uri)

        state = await self.check()
        if state.status!=200:
            return state
        if not valid(state,'/api/v1/statistics',self.batch) or not self.current():
            return await self.fetch(uri)
        if self.cache.get(key) is not entry:
            return await self.fetch(uri)
        self.cache.move_to_end(key)
        return entry[1]


async def make_app():
    session = ClientSession(connector=TCPConnector(limit=6),timeout=ClientTimeout(total=7),
                            trust_env=False,cookie_jar=DummyCookieJar())

    async def read(uri):
        try:
            async with session.get(URL(SOURCE+uri,encoded=True),allow_redirects=False) as res:
                if (res.status not in (200,400,401,403,404,409,422,429,503)
                        or res.content_type!='application/json' or res.content_length is None
                        or res.content_length>LIMIT):
                    return UNAVAILABLE
                return Reply(res.status,await res.read())
        except (ClientError,OSError,asyncio.TimeoutError,ValueError):
            return UNAVAILABLE

    async def close(_):
        await session.close()

    link = Path('/opt/softwork-a/current')
    release = os.environ['READ_RELEASE']
    batch = (os.environ['READ_VERSION'],os.environ['READ_TIME'],int(os.environ['READ_TOTAL']))
    gateway = Gateway(read,batch,current=lambda:os.readlink(link)==release)

    async def handle(request):
        uri = request.raw_path
        if not ROUTE.fullmatch(uri.partition('?')[0]) or request.can_read_body:
            raise web.HTTPBadRequest()
        try:
            reply = await asyncio.wait_for(gateway.get(uri),timeout=9.5)
        except (asyncio.TimeoutError,OSError):
            reply = UNAVAILABLE
        return web.Response(status=reply.status,body=reply.body,content_type='application/json',
                            charset='utf-8',headers={'Cache-Control':'no-store'})

    app = web.Application()
    app.router.add_get('/api/v1/{route:.*}',handle,allow_head=False)
    app.on_cleanup.append(close)
    return app


if __name__=='__main__':
    web.run_app(make_app(),host='127.0.0.1',port=17644,backlog=2048,access_log=None,print=None)
