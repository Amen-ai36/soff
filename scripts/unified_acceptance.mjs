// SPEC-SCALE-001: read-only unified preflight for the isolated A and B loopback APIs.
// This tool never follows redirects, writes data, or accepts a non-loopback origin.
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { Agent, get } from 'node:http'
import { performance } from 'node:perf_hooks'

const ROOT = new URL('../docs/deliverables/05-implementation/freeze-v1/', import.meta.url)
const freezeBytes = readFileSync(new URL('freeze.json', ROOT))
const queriesBytes = readFileSync(new URL('queries.json', ROOT))
const freeze = JSON.parse(freezeBytes)
const queries = JSON.parse(queriesBytes)
const FREEZE_SHA256 = 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec'

function sha256(bytes) {
  return createHash('sha256').update(bytes).digest('hex')
}

function assertFrozenInputs() {
  if (sha256(freezeBytes) !== FREEZE_SHA256) throw Error('freeze.json digest mismatch')
  if (sha256(queriesBytes) !== freeze.sha256['queries.json']) throw Error('queries.json digest mismatch')
  if (!Array.isArray(queries) || queries.length !== 100) throw Error('expected exactly 100 frozen queries')
  if (freeze.calibration.title_hits.length !== queries.length) throw Error('query calibration length mismatch')
  if (freeze.calibration.filter_totals.length !== freeze.probes.filters.length) throw Error('filter calibration length mismatch')
}

assertFrozenInputs()

function configuration(group, base) {
  if (!['a', 'b'].includes(group)) throw Error('group must be a or b')
  const url = new URL(base)
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port ||
      url.pathname !== '/' || url.search || url.hash) {
    throw Error('Only an isolated HTTP loopback origin is allowed')
  }
  const token = process.env.SOFF_A_COURSE_TOKEN ?? process.env.SOFF_COURSE_TOKEN
  if (group === 'a' && !token) throw Error('SOFF_A_COURSE_TOKEN is required for A')
  const version = freeze.dataset_version
  const common = group === 'a' ? { scope: version, simulated: 'false', data_version: version } : {}
  const routes = group === 'a'
    ? { stats: '/api/v1/statistics', search: '/api/v1/works', detail: id => `/api/v1/works/${encodeURIComponent(id)}` }
    : { stats: '/api/v1/statistics/distributions?dimension=type', search: '/api/v1/works', detail: id => `/api/v1/works/${encodeURIComponent(id)}` }
  return { group, url, version, common, token, routes }
}

function request(config, agent, path) {
  if (!path.startsWith('/') || path.includes('://')) throw Error('request path must be relative')
  return new Promise((resolve, reject) => {
    const started = performance.now()
    const headers = { Accept: 'application/json' }
    if (config.group === 'a') headers['X-Course'] = config.token
    const req = get({ hostname: '127.0.0.1', port: config.url.port, path, headers, agent,
      signal: AbortSignal.timeout(15000) }, res => {
      let text = ''
      res.setEncoding('utf8')
      res.on('data', chunk => {
        text += chunk
        if (text.length > 4 * 1024 * 1024) req.destroy(Error('response exceeds 4 MiB'))
      })
      res.on('error', reject)
      res.on('end', () => resolve({ status: res.statusCode, text, elapsed_ms: Math.round(performance.now() - started) }))
    })
    req.on('error', reject)
  })
}

async function json(config, agent, path) {
  const response = await request(config, agent, path)
  if (response.status !== 200) throw Error(`HTTP ${response.status}`)
  try {
    return { ...JSON.parse(response.text), elapsed_ms: response.elapsed_ms }
  } catch {
    throw Error('response is not valid JSON')
  }
}

function queryPath(config, q, extra = {}) {
  const params = new URLSearchParams({ ...config.common, ...extra })
  if (q !== undefined) params.set('q', q)
  return `${config.routes.search}?${params}`
}

function statsPath(config) {
  if (config.group === 'b') return config.routes.stats
  return `${config.routes.stats}?${new URLSearchParams(config.common)}`
}

function countsFromStats(group, data) {
  if (group === 'a') return data.by_type
  if (!Array.isArray(data.groups)) throw Error('B statistics.groups is missing')
  return Object.fromEntries(data.groups.map(row => [row.id, row.count]))
}

function totalFromStats(group, data) {
  return group === 'a' ? data.total : data.denominator
}

function realWork(group, work) {
  return group === 'a' ? work.is_simulated === false : work.simulation === false
}

function sameCounts(actual, expected) {
  if (!actual || typeof actual !== 'object') return false
  const keys = Object.keys(expected).sort()
  const actualKeys = Object.keys(actual).sort()
  return keys.length === actualKeys.length && keys.every(key => actual[key] === expected[key])
}

function assertResponseVersion(data, version) {
  if (data.data_version !== version) throw Error(`data_version mismatch: ${data.data_version ?? 'missing'}`)
}

export async function preflight(group, base) {
  const config = configuration(group, base)
  const agent = new Agent({ keepAlive: true, maxSockets: 16 })
  const started = performance.now()
  const result = {
    tool: 'unified-preflight-v1', group, status: 'failed',
    origin_scope: '127.0.0.1-only', dataset_version: freeze.dataset_version,
    query_version: freeze.query_version, freeze_sha256: FREEZE_SHA256,
    queries_sha256: freeze.sha256['queries.json'], source_digest: freeze.ordered_source_sha256,
    expected: { real: freeze.real, simulated: freeze.simulated, by_type: freeze.by_type,
      queries: 100, details: 90, filters: freeze.calibration.filter_totals },
    checks: {}, failures: []
  }
  try {
    const stats = await json(config, agent, statsPath(config))
    assertResponseVersion(stats, config.version)
    if (totalFromStats(group, stats) !== freeze.real || !sameCounts(countsFromStats(group, stats), freeze.by_type)) {
      throw Error('statistics total or type counts mismatch')
    }
    result.checks.statistics = { status: 'passed', total: totalFromStats(group, stats), by_type: countsFromStats(group, stats) }

    let details = 0
    let zeroResults = 0
    for (const [i, q] of queries.entries()) {
      const expected = freeze.calibration.title_hits[i]
      const data = await json(config, agent, queryPath(config, q, { page: 1, page_size: 20 }))
      assertResponseVersion(data, config.version)
      if (!Number.isInteger(data.total) || data.total !== expected || !Array.isArray(data.items) ||
          data.items.length !== Math.min(expected, 20) || data.items.some(work => !realWork(group, work))) {
        throw Error(`query Q${String(i + 1).padStart(3, '0')} mismatch`)
      }
      if (!expected) {
        zeroResults++
        continue
      }
      const item = data.items[0]
      if (!item?.work_id) throw Error(`query Q${String(i + 1).padStart(3, '0')} has no detail id`)
      const detail = await json(config, agent, `${config.routes.detail(item.work_id)}${config.group === 'a' ? `?${new URLSearchParams(config.common)}` : ''}`)
      assertResponseVersion(detail, config.version)
      if (!realWork(config.group, detail) || detail.work_id !== item.work_id) {
        throw Error(`detail Q${String(i + 1).padStart(3, '0')} mismatch`)
      }
      details++
    }
    result.checks.search_100 = { status: 'passed', queries: queries.length, zero_results: zeroResults }
    result.checks.details = { status: details === 90 ? 'passed' : 'failed', passed: details, expected: 90 }
    if (details !== 90) throw Error(`detail count mismatch: ${details}`)

    const filters = []
    for (const [i, filter] of freeze.probes.filters.entries()) {
      const data = await json(config, agent, queryPath(config, undefined, { page: 1, page_size: 20, ...filter }))
      assertResponseVersion(data, config.version)
      const expected = freeze.calibration.filter_totals[i]
      if (data.total !== expected) throw Error(`filter ${i + 1} mismatch: ${data.total} != ${expected}`)
      filters.push({ expected, actual: data.total })
    }
    result.checks.filters = { status: 'passed', values: filters }
    result.status = 'passed'
  } catch (error) {
    result.failures.push(String(error?.message ?? error).replace(/https?:\/\/[^\s]+/g, '[origin]'))
  } finally {
    result.elapsed_ms = Math.round(performance.now() - started)
    agent.destroy()
  }
  return result
}

if (import.meta.main) {
  const [, , group, base, output] = process.argv
  if (!group || !base || process.argv.length > 5) {
    console.error('Usage: node scripts/unified_acceptance.mjs <a|b> http://127.0.0.1:<port>/ [report.json]')
    process.exitCode = 2
  } else {
    const report = await preflight(group, base)
    const text = JSON.stringify(report, null, 2)
    console.log(text)
    if (output) writeFileSync(output, `${text}\n`, 'utf8')
    if (report.status !== 'passed') process.exitCode = 1
  }
}
