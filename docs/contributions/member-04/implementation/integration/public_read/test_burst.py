"""One-shot capacity regression in a fresh private network namespace only."""
import asyncio
import os
import socket
import time
import unittest
from unittest.mock import patch

from aiohttp import ClientSession, ClientTimeout, TCPConnector, web
from aiohttp.test_utils import TestServer
from gateway import make_app, STATS
from test_gateway import PAGE, BATCH, response


@unittest.skipUnless(os.getenv('M4_PRIVATE_TEST')=='yes','requires private network')
class Burst(unittest.IsolatedAsyncioTestCase):
    async def test_loopback(self):
        asyncio.get_running_loop().set_debug(False)
        self.assertEqual([name for _,name in socket.if_nameindex()],['lo'])
        calls = {'page':0,'gate':0}
        item = dict(work_id='a'*64,is_simulated=False,title='test paper')
        page = response(total=1,page=1,page_size=1,items=[item]).body
        stats = response(total=BATCH[2],by_type={'paper':BATCH[2]}).body

        async def source(req):
            is_check = req.raw_path==STATS
            calls['gate' if is_check else 'page'] += 1
            await asyncio.sleep(.03 if is_check else .12)
            return web.Response(body=stats if is_check else page,content_type='application/json')

        app = web.Application()
        app.router.add_get('/api/v1/{tail:.*}',source)
        env = {'READ_VERSION':BATCH[0],'READ_TIME':BATCH[1],'READ_TOTAL':str(BATCH[2]),
               'READ_RELEASE':os.readlink('/opt/softwork-a/current')}
        with patch.dict(os.environ,env):
            async with TestServer(app,port=8080) as origin, TestServer(await make_app()) as server:
                async with ClientSession(connector=TCPConnector(limit=1000),timeout=ClientTimeout(total=6)) as c:
                    url = server.make_url(PAGE+'test')
                    for n in (10,50,100,250,500,750,1000):
                        durations = []
                        active = peak = 0

                        async def fetch():
                            nonlocal active,peak
                            t = time.monotonic()
                            active += 1
                            peak = max(active,peak)
                            async with c.get(url,allow_redirects=False) as r:
                                self.assertEqual(r.status,200)
                                self.assertEqual(await r.read(),page)
                            active -= 1
                            durations.append(1000*(time.monotonic()-t))

                        await asyncio.gather(*(fetch() for _ in range(n)))
                        p95 = sorted(durations)[(n*95+99)//100-1]
                        print(n,peak,round(p95,1),calls,flush=True)
                        self.assertLessEqual(p95,2000)
                        self.assertEqual(calls['page'],1)
                        await asyncio.sleep(.2)
