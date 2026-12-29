import test from 'node:test'
import assert from 'node:assert/strict'
import { createRealProvider } from '../src/real.js'

const config = { base: '/api/v1', directory: true, scope: 'dblp-real', readOnly: true }
const query = { page: 1, pageSize: 5 }
const listing = { total: 1, page: 1, page_size: 5, items: [], data_version: 'v1' }
test('DBLP uses one release for paging, detail, related works and totals', async (t) => {
  const urls = []
  t.mock.method(globalThis, 'fetch', async (url) => {
    urls.push(new URL(url, 'http://localhost'))
    return Response.json({...listing, is_simulated:false,by_type:{paper:1}})
  })
  const api = createRealProvider(config)
  await api.searchWorks(query)
  await api.searchWorks({...query,page:2})
  await api.getWork('w1')
  await api.relatedCandidates()
  await api.getStats()
  assert.deepEqual(urls.map(u=>u.searchParams.get('data_version')),[null,'v1','v1','v1','v1'])
  assert(urls.every(u=>u.searchParams.get('simulated')==='false'))
})
test('changed releases stop rendering, including cooperation pages', async (t) => {
  let version='v1'
  t.mock.method(globalThis,'fetch', async()=>Response.json({...listing,data_version:version,nodes:[],edges:[]}))
  const api=createRealProvider(config)
  await api.searchWorks(query)
  version='v2'
  await assert.rejects(api.searchWorks(query),/版本/)
  await assert.rejects(api.getCollaborations(),/版本/)
})
test('read-only DBLP never sends a write request',async (t)=>{
  const spy=t.mock.method(globalThis,'fetch', async()=>Response.json({}))
  await assert.rejects(createRealProvider(config).login({}),/只读/)
  assert.equal(spy.mock.callCount(),0)
})

test('only identical outstanding read-only requests share a fetch', async (t) => {
  const spy = t.mock.method(globalThis, 'fetch', async () => Response.json(listing))
  const api = createRealProvider(config)
  const other = createRealProvider(config)
  await Promise.all([api.searchWorks(query), api.searchWorks(query),
    api.searchWorks({...query, page:2}), other.searchWorks(query)])
  assert.equal(spy.mock.callCount(), 3)
  await api.searchWorks(query)
  assert.equal(spy.mock.callCount(), 4)
  const writable = createRealProvider({...config, readOnly:false})
  await Promise.all([writable.searchWorks(query), writable.searchWorks(query)])
  assert.equal(spy.mock.callCount(), 6)
})

test('failed reads are evicted and network errors are actionable', async (t) => {
  let n = 0
  t.mock.method(globalThis, 'fetch', async () => {
    if (++n === 1) throw new TypeError('Failed to fetch')
    return Response.json(listing)
  })
  const api = createRealProvider(config)
  const first = await Promise.allSettled([api.searchWorks(query),api.searchWorks(query)])
  assert(first.every(r => r.status === 'rejected' && /网络/.test(r.reason.message)))
  assert.equal((await api.searchWorks(query)).total,1)
  assert.equal(n,2)
})
