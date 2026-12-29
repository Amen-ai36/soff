import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { test } from 'node:test'
import { preflight } from './unified_acceptance.mjs'

const freezeRoot = new URL('../docs/deliverables/05-implementation/freeze-v1/', import.meta.url)
const freeze = JSON.parse(readFileSync(new URL('freeze.json', freezeRoot)))
const queryTotals = new Map(JSON.parse(readFileSync(new URL('queries.json', freezeRoot)))
  .map((q, i) => [q, freeze.calibration.title_hits[i]]))
const types = { paper: 1000000, project: 25, patent: 8, award: 36 }
const total = Object.values(types).reduce((a, b) => a + b, 0)
const knownTotals = [142306, 8, 25, 36]

function fixture(mode) {
  let calls = 0
  const server = createServer((req, res) => {
    calls++
    const url = new URL(req.url, 'http://127.0.0.1')
    const respond = data => { res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify(data)) }
    if (mode === 'a' && req.headers['x-course'] !== 'fixture-secret') {
      res.writeHead(403).end()
      return
    }
    if (url.pathname.endsWith('/statistics') && url.pathname === '/api/v1/statistics') {
      respond({ data_version: 'soff-scale-1m-v1', total,
        by_type: types })
      return
    }
    if (url.pathname === '/api/v1/statistics/distributions') {
      respond({ data_version: 'soff-scale-1m-v1', denominator: total,
        groups: Object.entries(types).map(([id, count]) => ({ id, count })) })
      return
    }
    if (url.pathname.startsWith('/api/v1/works/')) {
      respond({ work_id: 'fixture-id', data_version: 'soff-scale-1m-v1',
        ...(mode === 'a' ? { is_simulated: false } : { simulation: false }) })
      return
    }
    if (url.pathname === '/api/v1/works') {
      const q = url.searchParams.get('q')
      const expected = q !== null ? queryTotals.get(q) : undefined
      const count = q === null ? ({ paper: 142306, patent: 8, project: 25, award: 36 })[url.searchParams.get('type')] ?? total
        : expected
      const item = { work_id: 'fixture-id', ...(mode === 'a' ? { is_simulated: false } : { simulation: false }) }
      respond({ data_version: 'soff-scale-1m-v1', total: count,
        items: count ? Array.from({ length: Math.min(20, count) }, () => item) : [] })
      return
    }
    res.writeHead(404).end()
  })
  return { server, calls: () => calls }
}

test('preflight supports both frozen loopback response adapters', async t => {
  const servers = []
  t.after(async () => {
    await Promise.all(servers.map(server => new Promise(resolve => server.close(resolve))))
  })
  for (const group of ['a', 'b']) {
    const f = fixture(group)
    servers.push(f.server)
    f.server.listen(0, '127.0.0.1', 1024)
    await once(f.server, 'listening')
    if (group === 'a') process.env.SOFF_COURSE_TOKEN = 'fixture-secret'
    const report = await preflight(group, `http://127.0.0.1:${f.server.address().port}/`)
    assert.equal(report.status, 'passed', JSON.stringify(report))
    assert.equal(report.checks.details.passed, 90)
    assert.deepEqual(report.checks.filters.values.map(row => row.actual), knownTotals)
    assert.ok(f.calls() >= 192)
  }
  delete process.env.SOFF_COURSE_TOKEN
})

test('rejects public origins and missing A preview token', async () => {
  await assert.rejects(preflight('a', 'https://example.com/'), /loopback/)
  delete process.env.SOFF_COURSE_TOKEN
  await assert.rejects(preflight('a', 'http://127.0.0.1:8080/'), /required/)
})
