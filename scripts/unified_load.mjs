// SPEC-SCALE-001 and SPEC-CAP-1000: unified read-only A/B load runner.
// Run only against an approved isolated loopback service. Never point this at production traffic.
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { Agent, get } from 'node:http'
import { createHistogram, performance } from 'node:perf_hooks'
import { setTimeout as delay } from 'node:timers/promises'

const ROOT = new URL('../docs/deliverables/05-implementation/freeze-v1/', import.meta.url)
const freezeBytes = readFileSync(new URL('freeze.json', ROOT))
const queriesBytes = readFileSync(new URL('queries.json', ROOT))
const freeze = JSON.parse(freezeBytes)
const queries = JSON.parse(queriesBytes)
const PROFILE = JSON.parse(readFileSync(new URL('../docs/deliverables/05-implementation/capacity-1000/profile.json', import.meta.url)))
const FREEZE_SHA256 = 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec'

function sha256(bytes) {
  return createHash('sha256').update(bytes).digest('hex')
}

function assertInputs() {
  if (sha256(freezeBytes) !== FREEZE_SHA256) throw Error('freeze.json digest mismatch')
  if (sha256(queriesBytes) !== freeze.sha256['queries.json']) throw Error('queries.json digest mismatch')
  if (!Array.isArray(queries) || queries.length !== 100) throw Error('expected exactly 100 frozen queries')
}

assertInputs()

function configuration(group, base) {
  if (!['a', 'b'].includes(group)) throw Error('group must be a or b')
  const url = new URL(base)
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port ||
      url.pathname !== '/' || url.search || url.hash) {
    throw Error('Only an isolated HTTP loopback origin is allowed')
  }
  const token = process.env.SOFF_A_COURSE_TOKEN ?? process.env.SOFF_COURSE_TOKEN
  if (group === 'a' && !token) throw Error('SOFF_A_COURSE_TOKEN is required for A')
  const common = group === 'a' ? { scope: freeze.dataset_version, simulated: 'false', data_version: freeze.dataset_version } : {}
  const stats = group === 'a' ? '/api/v1/statistics' : '/api/v1/statistics/distributions?dimension=type'
  return { group, url, token, common, stats, search: '/api/v1/works' }
}

function pathWith(config, path, extra = {}) {
  const separator = path.includes('?') ? '&' : '?'
  const params = new URLSearchParams({ ...config.common, ...extra })
  return params.toString() ? `${path}${separator}${params}` : path
}

function searchPath(config, query) {
  return pathWith(config, config.search, { page: 1, page_size: 20, q: query })
}

function detailPath(config, workId) {
  return pathWith(config, `/api/v1/works/${encodeURIComponent(workId)}`)
}

function statsPath(config) {
  return pathWith(config, config.stats)
}

function request(config, agent, path) {
  return new Promise((resolve, reject) => {
    const started = performance.now()
    const headers = { Accept: 'application/json' }
    if (config.group === 'a') headers['X-Course'] = config.token
    const req = get({ hostname: '127.0.0.1', port: config.url.port, path, headers, agent,
      signal: AbortSignal.timeout(15000) }, res => {
      let body = ''
      res.setEncoding('utf8')
      res.on('data', chunk => {
        body += chunk
        if (body.length > 4 * 1024 * 1024) req.destroy(Error('response exceeds 4 MiB'))
      })
      res.on('error', reject)
      res.on('end', () => resolve({ status: res.statusCode, body, elapsed_ms: performance.now() - started }))
    })
    req.on('error', reject)
  })
}

function parse(body) {
  try {
    return JSON.parse(body)
  } catch {
    throw Error('response is not valid JSON')
  }
}

function validStats(config, data) {
  if (data.data_version !== freeze.dataset_version) return false
  if (config.group === 'a') {
    return data.total === freeze.real && Object.entries(freeze.by_type).every(([id, count]) => data.by_type?.[id] === count)
  }
  return data.denominator === freeze.real && Array.isArray(data.groups) &&
    Object.entries(freeze.by_type).every(([id, count]) => data.groups.some(row => row.id === id && row.count === count))
}

function validWork(config, work) {
  return config.group === 'a' ? work.is_simulated === false : work.simulation === false
}

function validSearch(config, data, queryIndex) {
  const expected = freeze.calibration.title_hits[queryIndex]
  return data.data_version === freeze.dataset_version && data.total === expected &&
    Array.isArray(data.items) && data.items.length === Math.min(expected, 20) &&
    data.items.every(work => validWork(config, work))
}

function validDetail(config, data, workId) {
  return data.data_version === freeze.dataset_version && data.work_id === workId && validWork(config, data)
}

function percentile(histogram, percentile) {
  return histogram.count ? histogram.percentile(percentile) / 1000 : null
}

export async function runStage(config, users, seconds, requestFn, ramp = false) {
  if (!Number.isInteger(users) || users < 1) throw Error('users must be a positive integer')
  const timings = { search: createHistogram(), detail: createHistogram(), stats: createHistogram() }
  const statuses = new Map()
  const failures = new Map()
  const covered = new Set()
  const started = performance.now()
  let end = Infinity
  let pending = 0
  let peak = 0
  let active = 0
  let skipped = 0
  let errors = 0
  let total = 0
  let failure = null

  async function sample(operation, path, validate) {
    const began = performance.now()
    let status = 0
    pending++
    peak = Math.max(peak, pending)
    try {
      const response = await requestFn(path)
      status = response.status
      if (status !== 200) throw Error(`HTTP ${status}`)
      const data = parse(response.body)
      if (!validate(data)) throw Error('content mismatch')
      timings[operation].record(Math.max(1, Math.ceil((performance.now() - began) * 1000)))
      return data
    } catch (error) {
      const reason = status ? `HTTP ${status}` : String(error?.message ?? error)
      failures.set(reason, (failures.get(reason) ?? 0) + 1)
      failure ??= { operation, reason }
      errors++
      return null
    } finally {
      pending--
      total++
      statuses.set(status, (statuses.get(status) ?? 0) + 1)
    }
  }

  const running = () => !failure && performance.now() < end
  async function worker(id) {
    if (!running()) return
    active++
    let lastWorkId
    for (let index = id % queries.length; running(); index = (index + 1) % queries.length) {
      const search = await sample('search', searchPath(config, queries[index]), data => validSearch(config, data, index))
      if (!search) break
      covered.add(index)
      lastWorkId = search.items[0]?.work_id ?? lastWorkId
      if (!running()) break
      if (lastWorkId) {
        const detail = await sample('detail', detailPath(config, lastWorkId), data => validDetail(config, data, lastWorkId))
        if (!detail) break
      } else {
        skipped++
      }
      if (running()) {
        const stats = await sample('stats', statsPath(config), data => validStats(config, data))
        if (!stats) break
      }
    }
  }

  const workers = []
  for (let id = 0; id < users && !failure; id++) {
    if (ramp && id && id % 25 === 0) await delay(50)
    workers.push(worker(id))
  }
  const rampSeconds = ramp ? (performance.now() - started) / 1000 : 0
  end = started + (rampSeconds + seconds) * 1000
  await Promise.all(workers)
  const elapsed = (performance.now() - started) / 1000
  const metrics = Object.fromEntries(Object.entries(timings).map(([operation, histogram]) => [operation, {
    success: histogram.count, p50_ms: percentile(histogram, 50),
    p95_ms: percentile(histogram, 95), p99_ms: percentile(histogram, 99)
  }]))
  const errorRate = total ? errors / total : 1
  const withinLimits = !failure && active === users && peak === users && covered.size === 100 &&
    errorRate < PROFILE.server_error_rate_exclusive && elapsed >= seconds &&
    Object.entries(metrics).every(([operation, metric]) => metric.success > 0 && metric.p95_ms <= PROFILE.p95_ms[operation])
  return {
    users, active, peak, ramp_seconds: rampSeconds, elapsed_seconds: elapsed,
    total_requests: total, rps: total / elapsed, server_error_rate: errorRate,
    failure, statuses: Object.fromEntries(statuses), failures: Object.fromEntries(failures),
    skipped_details: skipped, covered_queries: covered.size, metrics, within_limits: withinLimits
  }
}

export async function run(group, base, users, seconds = PROFILE.measure_seconds) {
  if (!PROFILE.stages.includes(users)) throw Error(`users must be one of ${PROFILE.stages.join(', ')}`)
  const config = configuration(group, base)
  const agent = new Agent({ keepAlive: true, maxSockets: users, maxFreeSockets: users })
  const requestFn = path => request(config, agent, path)
  try {
    const probe = await requestFn(statsPath(config))
    if (probe.status !== 200 || !validStats(config, parse(probe.body))) throw Error('statistics preflight failed')
    const warmup = await runStage(config, users, PROFILE.warmup_seconds, requestFn, true)
    const measurement = warmup.failure ? null : await runStage(config, users, seconds, requestFn)
    return {
      tool: 'unified-load-v1', group, status: measurement?.within_limits ? 'passed' : 'failed',
      origin_scope: '127.0.0.1-only', dataset_version: freeze.dataset_version,
      freeze_sha256: FREEZE_SHA256, queries_sha256: freeze.sha256['queries.json'],
      users, warmup_seconds: PROFILE.warmup_seconds, measure_seconds: seconds,
      thresholds: { p95_ms: PROFILE.p95_ms, server_error_rate_exclusive: PROFILE.server_error_rate_exclusive },
      warmup, measurement
    }
  } finally {
    agent.destroy()
  }
}

if (import.meta.main) {
  const [, , group, base, usersText, output] = process.argv
  if (!group || !base || !usersText || process.argv.length > 6) {
    console.error('Usage: node scripts/unified_load.mjs <a|b> http://127.0.0.1:<port>/ <10|50|100|250|500|750|1000> [report.json]')
    process.exitCode = 2
  } else {
    try {
      const report = await run(group, base, Number(usersText))
      const text = JSON.stringify(report, null, 2)
      console.log(text)
      if (output) writeFileSync(output, `${text}\n`, 'utf8')
      if (report.status !== 'passed') process.exitCode = 1
    } catch (error) {
      console.error(String(error?.message ?? error))
      process.exitCode = 1
    }
  }
}
