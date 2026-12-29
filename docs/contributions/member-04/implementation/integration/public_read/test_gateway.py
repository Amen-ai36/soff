import asyncio
import json
import unittest

from gateway import Gateway, STATS, Reply, classify

PAGE = '/api/v1/works?scope=dblp-real&simulated=false&page_size=1&q='
WORK = '/api/v1/works/'+'a'*64+'?scope=dblp-real&simulated=false'
BATCH = ('dblp-real-'+'1'*16, 'time', 1000000)


def response(**fields):
    return Reply(200, json.dumps(dict(data_version=BATCH[0], updated_at='time', **fields)).encode())


class Checks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.stats = response(total=1000000, by_type={'paper':1000000})
        self.page = response(total=1, page=1, page_size=1, items=[dict(work_id='a'*64,is_simulated=False)])

        async def read(path):
            self.calls.append(path)
            await asyncio.sleep(.003)
            return self.stats if path == STATS else self.page

        self.g = Gateway(read, BATCH, interval=.002)

    def test_routes(self):
        for path in ['/member/me','/api/v1/admin/tasks',PAGE+'&q=other',PAGE+'&scope=other',
                     PAGE+'&token=ignored',PAGE.replace('false','true'),PAGE.replace('dblp-real','demo'),
                     PAGE.replace('works','works/..'),PAGE+'&data_version=old']:
            self.assertIsNone(classify(path, BATCH[0]))
        self.assertIsNotNone(classify(WORK, BATCH[0]))

    async def test_join_and_expiry(self):
        results = await asyncio.gather(*(self.g.get(PAGE) for _ in range(40)))
        self.assertTrue(all(r == self.page for r in results))
        self.assertEqual(self.calls.count(PAGE),1)
        await self.g.get(PAGE+'different')
        self.assertEqual(self.calls.count(PAGE+'different'),1)
        await self.g.get(PAGE)
        self.assertEqual(self.calls.count(PAGE),1)
        self.g.ttl = 0
        await self.g.get(PAGE)
        self.assertEqual(self.calls.count(PAGE),2)

    async def test_fail_closed_and_transition(self):
        await self.g.get(PAGE)
        self.stats = Reply(503,b'{}')
        self.assertEqual((await self.g.get(PAGE)).status,503)
        self.assertFalse(self.g.cache)
        await self.g.get(PAGE)
        self.stats = response(total=999999, by_type={'paper':999999})
        self.page = Reply(409,b'{}')
        self.assertEqual((await self.g.get(PAGE)).status,409)
        self.assertFalse(self.g.cache)

    async def test_errors_and_size(self):
        self.page = Reply(429,b'{}')
        await self.g.get(PAGE)
        self.assertFalse(self.g.cache)
        self.page = response(work_id='b'*64,is_simulated=False)
        await self.g.get(WORK)
        self.assertFalse(self.g.cache)
        self.page = response(work_id='a'*64,is_simulated=False)
        self.g.max_bytes = 5
        await self.g.get(WORK)
        self.assertFalse(self.g.cache)

    async def test_fresh_round_for_late_arrival(self):
        first = asyncio.create_task(self.g.get(STATS))
        while not self.calls:
            await asyncio.sleep(0)
        second = asyncio.create_task(self.g.get(STATS))
        await asyncio.gather(first,second)
        self.assertEqual(self.calls,[STATS,STATS])
