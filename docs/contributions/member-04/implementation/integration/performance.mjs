// Browser rendering benchmark with isolated paged API fixtures. No external services.
import { chromium } from 'playwright-core'
import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { performance } from 'node:perf_hooks'
import assert from 'node:assert/strict'

const seconds = Number(process.argv[2] || 300)
const total = Number(process.argv[3] || 1000000)
assert(Number.isSafeInteger(seconds) && seconds >= 2, 'Measure for at least two whole seconds')
assert([10000, 100000, 500000, 1000000].includes(total), 'Unsupported fixture size')
const workers = 10
const kinds = ['paper', 'project', 'patent', 'award']
const snapshot = {
  data_version: 'local-' + total,
  updated_at: '2026-12-22T00:00:00Z',
  query_context: 'bench',
}
const row = (i) => ({
  work_id: String(i),
  title: '学术成果样例 ' + i,
  type: kinds[i % 4],
  year: 2000 + (i % 26),
  doi: null,
  institution_ids: ['机构' + (i % 20)],
  field_ids: ['领域' + (i % 10)],
  scholar_ids: [],
  simulation: true,
  version: 1,
  updated_at: snapshot.updated_at,
  sources: [
    {
      source_id: 'demo',
      simulation: true,
      source_url: 'https://example.invalid/',
      observed_at: snapshot.updated_at,
    },
  ],
})
// Keep the original 10k fixture. Larger runs materialize full work objects only for the page.
const rows = Array.from({ length: total }, (_, i) =>
  total === 10000 ? row(i) : { title: '学术成果样例 ' + i, index: i },
)
function fixture(url) {
  const q = url.searchParams
  if (url.pathname.endsWith('/session'))
    return { authenticated: false, csrf_token: 'bench', roles: [], account_id: null }
  if (url.pathname.endsWith('/works')) {
    const page = Number(q.get('page')),
      size = Number(q.get('page_size'))
    const keyword = q.get('q') || ''
    const list = total > 10000 && !keyword ? rows : rows.filter((r) => r.title.includes(keyword))
    return {
      ...snapshot,
      total: list.length,
      page,
      page_size: size,
      items: list
        .slice((page - 1) * size, page * size)
        .map((r) => (r.index === undefined ? r : row(r.index))),
    }
  }
  if (url.pathname.endsWith('/distributions')) {
    const dimension = q.get('dimension')
    const n = { type: 4, institution: 20, field: 10 }[dimension]
    const groups = Array.from({ length: n }, (_, i) => ({
      id: dimension === 'type' ? kinds[i] : (dimension === 'field' ? '领域' : '机构') + i,
      count: total / n,
      rank: i + 1,
      share: 1 / n,
    }))
    return {
      ...snapshot,
      dimension,
      groups,
      denominator: total,
      counting_rule: '按公开成果编号去重',
      unknown_count: 0,
    }
  }
  throw Error(url.pathname)
}
const server = createServer(async (req, res) => {
  const u = new URL(req.url, 'http://localhost')
  try {
    if (u.pathname.startsWith('/api/v1/')) {
      res.setHeader('Content-Type', 'application/json')
      res.end(JSON.stringify(fixture(u)))
      return
    }
    const name = u.pathname === '/' ? 'index.html' : u.pathname.slice(1)
    if (!/^(index\.html|styles\.css|src\/[a-z]+\.js)$/.test(name)) throw Error(name)
    res.setHeader(
      'Content-Type',
      name.endsWith('.js')
        ? 'text/javascript'
        : name.endsWith('css')
          ? 'text/css'
          : 'text/html; charset=utf-8',
    )
    res.end(
      name === 'src/config.js'
        ? "export const config={mode:'http',base:'/api/v1',sandbox:false}"
        : await readFile(new URL('../frontend/' + name, import.meta.url)),
    )
  } catch {
    res.writeHead(404)
    res.end()
  }
})
await new Promise((ok) => server.listen(0, '127.0.0.1', ok))
const url = 'http://127.0.0.1:' + server.address().port + '/'
const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
const data = { search: [], stats: [] }
let errors = 0
async function checkMobile() {
  const p = await browser.newPage({ viewport: { width: 360, height: 800 } })
  p.setDefaultTimeout(6000)
  const fits = async () =>
    assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Horizontal overflow')
  const first = p.locator('.result-card h3 a').first()
  await p.goto(url + '#works')
  await first.waitFor()
  const size = await p.locator('.result-card').count()
  assert(size > 0 && size <= 20)
  assert.equal(await first.innerText(), '学术成果样例 0')
  await fits()
  await p.click('[data-action=page-next]')
  await p.getByText('学术成果样例 ' + size, { exact: true }).waitFor()
  assert((await p.locator('.pagination').innerText()).includes('第 2/' + Math.ceil(total / size) + ' 页'))
  await fits()
  await p.click('[data-action=page-prev]')
  await p.getByText('学术成果样例 0', { exact: true }).waitFor()
  const lastTitle = '学术成果样例 ' + (total - 1)
  const jump = p.locator('[data-form=jump] input')
  await jump.fill(String(Math.ceil(total / size) + 1))
  assert.equal(await jump.evaluate((el) => el.checkValidity()), false)
  await jump.fill(String(Math.ceil(total / size)))
  await p.click('[data-form=jump] button')
  await p.getByText(lastTitle, { exact: true }).waitFor()
  assert(await p.locator('[data-action=page-next]').isDisabled())
  await fits()
  await p.fill('#keyword', lastTitle)
  await p.click('form[data-form=search] button.primary')
  await p.locator('.result-footer span').filter({ hasText: '共 1 条' }).waitFor()
  await p.getByText(lastTitle, { exact: true }).waitFor()
  assert.equal(await p.locator('.result-card').count(), 1)
  assert(await p.locator('[data-action=page-next]').isDisabled())
  await p.goto(url + '#stats')
  await p.locator('meter').first().waitFor()
  const sums = await p
    .locator('article:has(meter)')
    .evaluateAll((cards) =>
      cards.map((card) => Array.from(card.querySelectorAll('meter')).reduce((sum, m) => sum + m.value, 0)),
    )
  assert.deepEqual(sums, [total, total, total])
  await fits()
  await p.close()
}
async function sample(page, kind, record) {
  const t = performance.now()
  const ok = await page.evaluate(
    async ({ kind, total }) => {
      const target = kind === 'search' ? 'works' : 'stats'
      location.hash = target
      const start = performance.now()
      while (performance.now() - start < 6000) {
        await new Promise((resolve) => setTimeout(resolve, 16))
        const node = document.querySelector(kind === 'search' ? '.result-footer' : 'h1 + p')
        if (
          node?.textContent.trim().startsWith('共 ' + total + ' 条') &&
          document.querySelector(kind === 'search' ? '.result-card' : 'meter')
        ) {
          await new Promise((resolve) => requestAnimationFrame(resolve))
          return true
        }
      }
      return false
    },
    { kind, total },
  )
  if (!record) {
    assert(ok)
    return
  }
  if (ok) data[kind].push(performance.now() - t)
  else errors++
}
try {
  await checkMobile()
  const pages = await Promise.all(
    Array.from({ length: workers }, async () => {
      const p = await browser.newPage({ viewport: { width: 1366, height: 768 } })
      await p.goto(url)
      await p.waitForSelector('.hero')
      await sample(p, 'search', false)
      await sample(p, 'stats', false)
      return p
    }),
  )
  const start = performance.now()
  await Promise.all(
    pages.map(async (p) => {
      for (let n = 0; performance.now() - start < seconds * 1000; n++) {
        const t = performance.now()
        await sample(p, n % 2 === 0 ? 'search' : 'stats', true)
        await new Promise((ok) => setTimeout(ok, Math.max(0, 1000 - performance.now() + t)))
      }
    }),
  )
  const elapsed = (performance.now() - start) / 1000
  const success = data.search.length + data.stats.length
  assert(data.search.length && data.stats.length)
  const report = {
    seconds: Math.round(elapsed),
    workers,
    simulated: total,
    mobile: 'passed',
    operationsPerSecond: Number((success / elapsed).toFixed(2)),
    errorRate: errors / (success + errors),
    errors,
    browser: browser.version(),
  }
  for (const [name, values] of Object.entries(data)) {
    values.sort((a, b) => a - b)
    const q = (p) => Math.round(values[Math.ceil(p * values.length) - 1])
    report[name] = { count: values.length, p50: q(0.5), p95: q(0.95), p99: q(0.99) }
  }
  console.log(JSON.stringify(report))
  assert.equal(errors, 0)
  assert(report.search.p95 <= 2000 && report.stats.p95 <= 3000)
} finally {
  await browser.close()
  server.close()
}
