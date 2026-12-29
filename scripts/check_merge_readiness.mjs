// SPEC-SCALE-001: verify the evidence required before selecting and migrating one A/B implementation.
// This is an evidence gate. It never infers success from a missing report or from a test command exit alone.
import { existsSync, readFileSync, writeFileSync } from 'node:fs'

const EXPECTED = {
  dataset_version: 'soff-scale-1m-v1',
  query_version: 'soff-queries-100-v1',
  freeze_sha256: 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec',
  queries_sha256: '268ce91831055c9029f676e9983e72d27c28b4f2232e0b348d825c15ff1295c1',
  real: 1000069,
  simulated: 0,
  by_type: { paper: 1000000, project: 25, award: 36, patent: 8 },
  capacity_stages: [10, 50, 100, 250, 500, 750, 1000]
}

const failures = []
const warnings = []

function readJson(path, label) {
  if (!path || !existsSync(path)) {
    failures.push(`${label}: missing report ${path ?? '(not provided)'}`)
    return null
  }
  try {
    return JSON.parse(readFileSync(path, 'utf8'))
  } catch (error) {
    failures.push(`${label}: invalid JSON (${error.message})`)
    return null
  }
}

function equalCounts(actual, expected) {
  return actual && Object.keys(expected).length === Object.keys(actual).length &&
    Object.entries(expected).every(([key, value]) => actual[key] === value)
}

function checkRelease(path, group) {
  const report = readJson(path, `${group} release`)
  if (!report) return null
  const dataset = report.dataset ?? report.dataset_version
  if (report.formal !== true || report.ids_match !== true) failures.push(`${group} release: formal=true and ids_match=true are required`)
  if (dataset !== EXPECTED.dataset_version) failures.push(`${group} release: dataset mismatch`)
  if (report.real !== EXPECTED.real || report.simulated !== EXPECTED.simulated) failures.push(`${group} release: real/simulated counts mismatch`)
  if (!equalCounts(report.types ?? report.by_type, EXPECTED.by_type)) failures.push(`${group} release: type counts mismatch`)
  if (report.manifest_sha256 !== 'a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28') failures.push(`${group} release: manifest digest mismatch`)
  if (!report.data_version) failures.push(`${group} release: data_version is missing`)
  return report
}

function checkPreflight(path, group) {
  const report = readJson(path, `${group} preflight`)
  if (!report) return null
  if (report.status !== 'passed') failures.push(`${group} preflight: status is not passed`)
  for (const key of ['dataset_version', 'query_version', 'freeze_sha256', 'queries_sha256']) {
    if (report[key] !== EXPECTED[key]) failures.push(`${group} preflight: ${key} mismatch`)
  }
  if (report.checks?.details?.passed !== 90 || report.checks?.search_100?.queries !== 100) {
    failures.push(`${group} preflight: 100-query/90-detail coverage is incomplete`)
  }
  return report
}

function checkBaseline(path, group) {
  const report = readJson(path, `${group} baseline load`)
  if (!report) return null
  checkLoadReport(report, `${group} baseline load`, 10, 300)
  return report
}

function checkLoadReport(report, label, users, seconds) {
  const measurement = report.measurement
  if (report.status !== 'passed' || report.users !== users || report.measure_seconds !== seconds || report.warmup_seconds !== 30) {
    failures.push(`${label}: requires passed status, ${users} users, 30s warmup, and ${seconds}s measurement`)
  }
  if (!measurement?.within_limits || measurement.active !== users || measurement.peak !== users ||
      measurement.covered_queries !== 100 || measurement.elapsed_seconds < seconds ||
      measurement.server_error_rate >= 0.01) {
    failures.push(`${label}: concurrency, query coverage, duration, or error-rate evidence failed`)
  }
  const p95 = measurement?.metrics ?? {}
  for (const [operation, limit] of Object.entries({ search: 2000, detail: 2000, stats: 3000 })) {
    if (!Number.isFinite(p95[operation]?.p95_ms) || p95[operation].p95_ms > limit) {
      failures.push(`${label}: ${operation} P95 exceeds ${limit}ms or is missing`)
    }
  }
}

function checkCapacity(directory, group) {
  if (!directory || !existsSync(directory)) {
    failures.push(`${group} capacity: report directory is missing`)
    return []
  }
  const reports = []
  for (const users of EXPECTED.capacity_stages) {
    const path = `${directory}/stage-${users}.json`
    const report = readJson(path, `${group} capacity ${users}`)
    if (!report) continue
    reports.push(report)
    checkLoadReport(report, `${group} capacity ${users}`, users, 300)
  }
  return reports
}

function parseArgs(argv) {
  const args = {}
  for (let i = 0; i < argv.length; i++) {
    if (!argv[i].startsWith('--')) throw Error(`unexpected argument ${argv[i]}`)
    const key = argv[i].slice(2)
    const value = argv[++i]
    if (!value || value.startsWith('--')) throw Error(`missing value for --${key}`)
    args[key] = value
  }
  return args
}

export function checkReadiness(args) {
  failures.length = 0
  warnings.length = 0
  const releases = ['a', 'b'].map(group => checkRelease(args[`release-${group}`], group))
  const preflights = ['a', 'b'].map(group => checkPreflight(args[`preflight-${group}`], group))
  const baselines = ['a', 'b'].map(group => checkBaseline(args[`baseline-${group}`], group))
  const capacities = ['a', 'b'].map(group => checkCapacity(args[`capacity-${group}-dir`], group))

  if (releases.every(Boolean) && releases[0].data_version === releases[1].data_version) {
    warnings.push('A/B data_version values are equal; this is allowed, but ID equality is checked within each group, not between groups')
  }
  if (preflights.every(Boolean) && (preflights[0].queries_sha256 !== preflights[1].queries_sha256 ||
      preflights[0].dataset_version !== preflights[1].dataset_version)) {
    failures.push('A/B preflight inputs are not identical')
  }

  return { tool: 'merge-readiness-v1', status: failures.length ? 'blocked' : 'ready', failures: [...failures],
    warnings: [...warnings], requirements: {
      release_reconciliation: 'A and B each have formal RDS/CSS zero-difference evidence',
      unified_preflight: 'same frozen dataset, query digest, 100 queries, 90 details, 4 filters',
      baseline_load: '10 users, 30s warmup, 300s measurement, all thresholds passed',
      capacity_load: EXPECTED.capacity_stages.join(',') + ' user stages passed for both groups'
    }, artifact_counts: { release_reports: releases.filter(Boolean).length,
      preflight_reports: preflights.filter(Boolean).length, baseline_reports: baselines.filter(Boolean).length,
      capacity_reports: capacities.reduce((sum, reports) => sum + reports.length, 0) } }
}

if (import.meta.main) {
  try {
    const args = parseArgs(process.argv.slice(2))
    const report = checkReadiness(args)
    const text = JSON.stringify(report, null, 2)
    console.log(text)
    if (args.output) writeFileSync(args.output, `${text}\n`, 'utf8')
    if (report.status !== 'ready') process.exitCode = 1
  } catch (error) {
    console.error(error.message)
    process.exitCode = 2
  }
}
