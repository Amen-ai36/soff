import asyncio
import unittest

from read_capacity import VersionCache


class ReadCapacity(unittest.IsolatedAsyncioTestCase):
    async def test_coalescing_and_versions(self):
        cache = VersionCache(2)
        calls = []

        async def query():
            calls.append(1)
            await asyncio.sleep(0.01)
            return str(len(calls)).encode()

        same = await asyncio.gather(*(cache.read('batch-one', 'term', query) for _ in range(50)))
        self.assertEqual(same, [b'1']*50)
        self.assertEqual(cache.joined, 49)
        self.assertEqual(await cache.read('batch-two', 'term', query), b'2')
        self.assertEqual(await cache.read('batch-one', 'term', query), b'1')
        await cache.read('batch-one', 'another', query)
        self.assertEqual(len(cache.values), 2)
        self.assertEqual(await cache.read('batch-two', 'term', query), b'4')

    async def test_no_failed_response_cached(self):
        cache = VersionCache()

        async def unavailable():
            raise RuntimeError()

        with self.assertRaises(RuntimeError):
            await cache.read('batch', 'term', unavailable)
        self.assertFalse(cache.values)
        self.assertFalse(cache.pending)

    async def test_cancelled_waiter_does_not_cancel_shared_work(self):
        cache = VersionCache()
        gate = asyncio.Event()

        async def operation():
            await gate.wait()
            return b'done'

        waiter = asyncio.create_task(cache.read('batch', 'term', operation))
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        gate.set()
        self.assertEqual(await cache.read('batch', 'term', operation), b'done')
        self.assertEqual(cache.misses, 1)
