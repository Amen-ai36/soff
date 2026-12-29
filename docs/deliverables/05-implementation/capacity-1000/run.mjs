// SPEC-CAP-1000: one manually selected stage on an isolated local service.
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { Agent, get } from 'node:http'
import { createHistogram, performance } from 'node:perf_hooks'
import { setTimeout as delay } from 'node:timers/promises'

function read(name, digest) {
  const bytes = readFileSync(new URL(name, import.meta.url))
  if (digest && createHash('sha256').update(bytes).digest('hex') !== digest) throw Error('digest: ' + name)
  return JSON.parse(bytes)
}

export const profile = read('profile.json')
const lock = read('../freeze-v1/freeze.json', profile.freeze_sha256)
const queries = read('../freeze-v1/queries.json', lock.sha256['queries.json'])
const api = lock.workload
const statsPath = `${api.stats}?dimension=${api.dimension}`
const searchPaths = queries.map(q => `${api.search}?page_size=${api.page_size}&q=${encodeURIComponent(q)}`)

export function localGet(port, agent, path) {
  return new Promise((resolve, reject) => {
    const req = get({ hostname: '127.0.0.1', port, path, agent, signal: AbortSignal.timeout(15000) }, res => {
      let body = ''
      res.setEncoding('utf8')
      res.on('error', reject)
      res.on('data', chunk => {
        body += chunk
        if (body.length > 4 * 1024 * 1024) req.destroy(Error('oversized response'))
      })
      res.on('end', () => resolve({ status: res.statusCode, body }))
    })
    req.on('error', reject)
  })
}

function validStats(data, version) {
  return data.data_version === version && data.denominator === lock.real &&
    data.groups.length === 4 && Object.entries(lock.by_type).every(([id, count]) =>
      data.groups.some(g => g.id === id && g.count === count))
}

// A measurement starts after every warmup request has drained. Never mix samples.
export async function stage(users, version, seconds, request, ramp = false) {
  const timings = { search: createHistogram(), detail: createHistogram(), stats: createHistogram() }
  const codes = new Map(), covered = new Set(), failures = new Map()
  const start = performance.now()
  let end = Infinity
  let pending = 0, peak = 0, active = 0, skipped = 0, failure = null, errors = 0, total = 0

  async function sample(op, path, validate) {
    const t = performance.now()
    peak = Math.max(peak, ++pending)
    let status = 0
    try {
      const result = await request(path)
      status = result.status
      if (status !== 200) throw Error('HTTP ' + status)
      const data = JSON.parse(result.body)
      if (!validate(data)) throw Error('content')
      timings[op].record(Math.max(1, Math.ceil((performance.now() - t) * 1000)))
      return data
    } catch (err) {
      const reason = status === 200 ? 'content' : status ? `HTTP ${status}` :
        err.name === 'AbortError' ? 'timeout' : err.code ?? 'transport'
      failure ??= { op, reason }
      failures.set(reason, (failures.get(reason) ?? 0) + 1)
      if (!status || status >= 500) errors++
    } finally {
      pending--
      total++
      codes.set(status, (codes.get(status) ?? 0) + 1)
    }
  }

  const running = () => !failure && performance.now() < end
  async function worker(id) {
    let last
    if (!running()) return
    active++
    for (let i = id % queries.length; running(); i = (i + 1) % queries.length) {
      const page = await sample('search', searchPaths[i], d => d.data_version === version &&
        Number.isInteger(d.total) && d.total >= 0 && d.total <= lock.real &&
        d.items.length === Math.min(d.total, api.page_size) &&
        d.items.every(w => typeof w.work_id === 'string' && w.work_id && w.simulation === false) &&
        (i !== 99 || d.total === 0))
      if (!page) break
      covered.add(i)
      last = page.items[0]?.work_id ?? last
      if (!running()) break
      if (last) {
        const path = api.detail.replace('{work_id}', encodeURIComponent(last))
        await sample('detail', path, d => d.work_id === last && d.simulation === false)
      } else skipped++
      if (running()) await sample('stats', statsPath, d => validStats(d, version))
    }
  }
  // Spread the initial TCP handshakes only. The measured stage reuses the warmed sockets.
  const workers = []
  for (let i = 0; i < users && !failure; i++) {
    if (ramp && i && i % 25 === 0) await delay(50)
    workers.push(worker(i))
  }
  const rampSeconds = ramp ? (performance.now() - start) / 1000 : 0
  end = start + (rampSeconds + seconds) * 1000
  await Promise.all(workers)
  const elapsed = (performance.now() - start) / 1000
  const metrics = Object.fromEntries(Object.entries(timings).map(([op, h]) => [op, {
    success: h.count, p50: h.count ? h.percentile(50) / 1000 : null,
    p95: h.count ? h.percentile(95) / 1000 : null, p99: h.count ? h.percentile(99) / 1000 : null,
  }]))
  const rate = total ? errors / total : 1
  const withinLimits = !failure && active === users && peak === users && covered.size === 100 &&
    rate < profile.server_error_rate_exclusive && elapsed >= seconds &&
    Object.entries(metrics).every(([op, m]) => m.success && m.p95 <= profile.p95_ms[op])
  return { active, peak, rampSeconds, elapsed, total, rps: total / elapsed, serverErrorRate: rate, failure,
    statuses: Object.fromEntries(codes), failures: Object.fromEntries(failures),
    skipped, queries: covered.size, metrics, withinLimits }
}

export async function run(port, version, users) {
  if (!Number.isInteger(port) || port < 1024 || port > 65535 || !version?.trim() ||
      !profile.stages.includes(users) || users > 1000) throw Error('Expected: local-port data_version stage')
  const agent = new Agent({ keepAlive: true, maxSockets: users, maxFreeSockets: users })
  const request = path => localGet(port, agent, path)
  try {
    const probe = await request(statsPath)
    if (probe.status !== 200) throw Error(`preflight HTTP ${probe.status}`)
    if (!validStats(JSON.parse(probe.body), version)) throw Error('preflight failed')
    const report = { profile: profile.id, version, users, freeze: profile.freeze_sha256,
      warmup: await stage(users, version, profile.warmup_seconds, request, true) }
    if (!report.warmup.failure) report.measurement = await stage(users, version, profile.measure_seconds, request)
    return report
  } finally {
    agent.destroy()
  }
}

if (import.meta.main) {
  const [, , port, version, users] = process.argv
  const result = await run(Number(port), version, Number(users))
  console.log(JSON.stringify(result, null, 2))
  if (!result.measurement?.withinLimits) process.exitCode = 1
}
