import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { checkReadiness } from './check_merge_readiness.mjs'

const freezeSha = 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec'
const queriesSha = '268ce91831055c9029f676e9983e72d27c28b4f2232e0b348d825c15ff1295c1'
const manifestSha = 'a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28'

function writeJson(path, data) {
  writeFileSync(path, `${JSON.stringify(data)}\n`, 'utf8')
  return path
}

test('merge gate stays blocked on missing artifacts', () => {
  const report = checkReadiness({})
  assert.equal(report.status, 'blocked')
  assert.ok(report.failures.some(message => message.includes('release')))
})

test('merge gate accepts a complete evidence set', () => {
  const root = mkdtempSync(join(tmpdir(), 'soff-merge-gate-'))
  try {
    const release = { formal: true, ids_match: true, dataset: 'soff-scale-1m-v1', manifest_sha256: manifestSha,
      real: 1000069, simulated: 0, types: { paper: 1000000, project: 25, award: 36, patent: 8 }, data_version: 'dv-test' }
    const preflight = { status: 'passed', dataset_version: 'soff-scale-1m-v1', query_version: 'soff-queries-100-v1',
      freeze_sha256: freezeSha, queries_sha256: queriesSha, checks: { details: { passed: 90 }, search_100: { queries: 100 } } }
    const metrics = { search: { p95_ms: 10 }, detail: { p95_ms: 10 }, stats: { p95_ms: 10 } }
    const baseline = { status: 'passed', users: 10, warmup_seconds: 30, measure_seconds: 300,
      measurement: { within_limits: true, active: 10, peak: 10, covered_queries: 100,
        elapsed_seconds: 300, server_error_rate: 0, metrics } }
    const args = {}
    for (const group of ['a', 'b']) {
      args[`release-${group}`] = writeJson(join(root, `release-${group}.json`), release)
      args[`preflight-${group}`] = writeJson(join(root, `preflight-${group}.json`), preflight)
      args[`baseline-${group}`] = writeJson(join(root, `baseline-${group}.json`), baseline)
      const directory = join(root, `capacity-${group}`)
      mkdirSync(directory)
      args[`capacity-${group}-dir`] = directory
      for (const users of [10, 50, 100, 250, 500, 750, 1000]) {
        writeJson(join(directory, `stage-${users}.json`), { status: 'passed', users, warmup_seconds: 30,
          measure_seconds: 300, measurement: { within_limits: true, active: users, peak: users,
            covered_queries: 100, elapsed_seconds: 300, server_error_rate: 0, metrics } })
      }
    }
    const report = checkReadiness(args)
    assert.equal(report.status, 'ready', JSON.stringify(report))
    assert.equal(report.failures.length, 0)
  } finally {
    rmSync(root, { recursive: true, force: true })
  }
})
