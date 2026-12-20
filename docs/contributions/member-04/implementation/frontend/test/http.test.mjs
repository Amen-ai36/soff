import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createClient, createHttpProvider } from '../src/http.js'
import { createLocalProvider } from '../src/local.js'
import { esc, network } from '../src/views.js'
test('API base is same origin only', () => assert.throws(() => createClient('https://example.org')))
test('coalesces simultaneous reads, never caches later reads', async () => {
  let count = 0
  const c = createClient('/api/v1', async () => Response.json({ n: ++count }))
  const [x, y] = await Promise.all([c.get('/works'), c.get('/works')])
  assert.equal(x.n, y.n)
  assert.equal((await c.get('/works')).n, 2)
})
test('session token is rotated and attached to writes only', async () => {
  const calls = []
  const c = createClient('/api/v1', async (path, opts) => {
    calls.push(opts)
    return opts.method === 'DELETE'
      ? new Response(null, { status: 204 })
      : Response.json({ csrf_token: String(calls.length) })
  })
  await c.post('/auth/session', {})
  await c.request('/auth/session', 'DELETE')
  assert.deepEqual(
    calls.map((x) => x.headers['X-CSRF-Token']),
    [undefined, '1', '2'],
  )
  assert(calls.every((r) => r.credentials === 'same-origin' && r.redirect === 'error'))
})
test('server failures cannot become empty successes', async () => {
  for (const status of [400, 401, 403, 404, 409, 429, 503]) {
    const c = createClient('/api/v1', async () => Response.json({}, { status }))
    await assert.rejects(c.get('/works'), { status })
  }
  const c = createClient('/api/v1', async () => {
    throw Error()
  })
  await assert.rejects(c.get('/works'), /网络/)
})
test('real search preserves filters, pagination, sort and snapshot context', async (t) => {
  let sent
  t.mock.method(globalThis, 'fetch', async (path) => {
    sent = new URL(path, 'https://localhost').searchParams
    return Response.json({
      items: [],
      page: 2,
      total: 5,
      page_size: 3,
      data_version: 'v1',
      query_context: 'ok',
    })
  })
  const api = createHttpProvider({ base: '/api/v1' })
  const page = await api.searchWorks({
    keyword: 'A&B',
    page: 2,
    pageSize: 3,
    type: '论文',
    sort: 'year_desc',
    year: '2024',
    context: 'ok',
  })
  assert.equal(page.context, 'ok')
  assert.deepEqual(Object.fromEntries(sent), {
    q: 'A&B',
    page: '2',
    page_size: '3',
    type: 'paper',
    sort: 'year_desc',
    year_from: '2024',
    year_to: '2024',
    query_context: 'ok',
  })
})
test('mock sorting puts unknown years last and changes page', async () => {
  const p = createLocalProvider()
  for (const sort of ['year_asc', 'year_desc']) {
    const first = await p.searchWorks({ sort, page: 1, pageSize: 5 })
    const last = await p.searchWorks({ sort, page: 2, pageSize: 5 })
    assert.equal(first.rows.length, 5)
    assert.equal(last.rows[0].year, null)
    assert.equal(first.rows[0].year, sort === 'year_desc' ? 2026 : 2023)
  }
})
test('cooperation graph exposes linked works without raw markup', async () => {
  assert.equal(esc('<b>'), '&lt;b&gt;')
  assert.match(network(await createLocalProvider().getCollaborations()), /#work\/work-01/)
})
