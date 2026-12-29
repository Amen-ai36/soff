import assert from 'node:assert/strict'
import { test } from 'node:test'
import { runStage } from './unified_load.mjs'

const queries = JSON.parse(await import('node:fs/promises').then(fs => fs.readFile(new URL('../docs/deliverables/05-implementation/freeze-v1/queries.json', import.meta.url), 'utf8')))
const freeze = JSON.parse(await import('node:fs/promises').then(fs => fs.readFile(new URL('../docs/deliverables/05-implementation/freeze-v1/freeze.json', import.meta.url), 'utf8')))

test('unified load stage validates all three read operations', async () => {
  const config = { group: 'b', common: {}, stats: '/api/v1/statistics/distributions?dimension=type', search: '/api/v1/works' }
  const request = async path => {
    const url = new URL(path, 'http://127.0.0.1')
    if (url.pathname === '/api/v1/statistics/distributions') {
      return { status: 200, body: JSON.stringify({ data_version: freeze.dataset_version, denominator: freeze.real,
        groups: Object.entries(freeze.by_type).map(([id, count]) => ({ id, count })) }) }
    }
    if (url.pathname.startsWith('/api/v1/works/')) {
      const workId = decodeURIComponent(url.pathname.split('/').at(-1))
      return { status: 200, body: JSON.stringify({ data_version: freeze.dataset_version, work_id: workId, simulation: false }) }
    }
    const query = url.searchParams.get('q')
    const index = queries.indexOf(query)
    const total = freeze.calibration.title_hits[index]
    const item = { work_id: `fixture-${index}`, simulation: false }
    return { status: 200, body: JSON.stringify({ data_version: freeze.dataset_version, total,
      items: total ? Array.from({ length: Math.min(total, 20) }, () => item) : [] }) }
  }

  const report = await runStage(config, 3, 0.2, request)
  assert.equal(report.failure, null)
  assert.equal(report.covered_queries, 100)
  assert.equal(report.metrics.search.success > 0, true)
  assert.equal(report.metrics.detail.success > 0, true)
  assert.equal(report.metrics.stats.success > 0, true)
})
