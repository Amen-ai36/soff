import assert from 'node:assert/strict'
import { Agent, createServer } from 'node:http'
import { once } from 'node:events'
import { test } from 'node:test'
import { localGet, profile, run, stage } from './run.mjs'

test('1000 users on an isolated HTTP fixture; no application performance claim', async t => {
  const users = profile.target_concurrency
  assert.equal(users, 1000)
  const first = new Map()
  const counts = { paper: 1000000, project: 25, award: 36, patent: 8 }
  const stats = { data_version: 'fixture', denominator: 1000069,
    groups: Object.entries(counts).map(([id, count]) => ({ id, count })) }
  const work = { work_id: 'test-id', simulation: false }
  let searches = 0, pending = 0, peak = 0
  const initial = []
  const server = createServer((req, res) => {
    peak = Math.max(peak, ++pending)
    res.on('finish', () => pending--)
    const url = new URL(req.url, 'http://127.0.0.1')
    let data
    if (url.pathname === '/api/v1/works') {
      const q = url.searchParams.get('q')
      if (searches++ < users) first.set(q, (first.get(q) ?? 0) + 1)
      const items = q.startsWith('soff-no-result') ? [] : [work]
      data = { data_version: 'fixture', total: items.length, items }
    } else if (url.pathname === '/api/v1/works/test-id') data = work
    else if (req.url === '/api/v1/statistics/distributions?dimension=type') data = stats
    else res.statusCode = 404
    const respond = () => res.end(JSON.stringify(data))
    // Hold the first wave until the server, not just the client, sees all users.
    if (url.pathname === '/api/v1/works' && searches <= users) {
      initial.push(respond)
      if (initial.length === users) initial.forEach(send => send())
    } else setTimeout(respond, 100)
  })
  const agent = new Agent({ keepAlive: true, maxSockets: users, maxFreeSockets: users })
  t.after(() => { agent.destroy(); server.close() })
  server.listen(0, '127.0.0.1', 2048)
  await once(server, 'listening')
  const port = server.address().port
  await assert.rejects(run(port, 'wrong-version', users), /preflight/)
  const request = path => localGet(port, agent, path)
  const warmup = await stage(users, 'fixture', 1, request, true)
  assert.equal(warmup.failure, null)
  assert.equal(peak, users)
  const result = await stage(users, 'fixture', 2, request)
  assert.equal(result.failure, null)
  assert.equal(result.peak, users)
  assert.equal(result.active, users)
  assert.equal(result.queries, 100)
  assert.equal(first.size, 100)
  assert.ok([...first.values()].every(n => n === 10))
  assert.ok(first.has('C++') && first.has('learning  algorithms'))
  for (const m of Object.values(result.metrics)) assert.ok(m.success > 0 && m.p95 > 0)
  t.diagnostic(`fixture: ${result.active} users, ${peak} server peak, ${result.queries} queries`)
})

test('reject invalid stages and stop on throttling, outage or wrong version', async () => {
  await assert.rejects(run(8080, 'fixture', 1001), /Expected/)
  for (const status of [429, 503, 200]) {
    const result = await stage(10, 'fixture', 1, async () => ({ status, body: '{"data_version":"other"}' }))
    assert.equal(result.withinLimits, false)
    assert.equal(result.total, 10)
    assert.equal(result.statuses[status], 10)
    assert.equal(result.serverErrorRate, status === 503 ? 1 : 0)
    assert.equal(result.failure.reason, status === 200 ? 'content' : `HTTP ${status}`)
  }
})
