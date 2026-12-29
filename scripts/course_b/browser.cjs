'use strict'

// SPEC-M8-JOINT and SPEC-M9-FINAL-INTEGRATION. Read-only browser check. See browser.md.
const path = require('node:path')
const fs = require('node:fs')
const https = require('node:https')
const { isIPv4 } = require('node:net')
const { lookup } = require('node:dns').promises
const LIMIT = 40
const started = performance.now()
const startPath = '/b-course/'
const apiPrefix = '/b-course/api/v1/b/'
const panels = { types: 'types', institutions: 'inst', fields: 'fields', hotspots: 'hot', collaborations: 'collab' }
const assetPattern = /^\/b-course\/assets\/(?:(?:index|vue-router|HomeView|WorkSearchView|WorkDetailView|WorkCard|PaginationBar|useAsync|display|ScholarPortalView|portalEntry|StatsView)-[A-Za-z0-9_-]{8,32}\.js|index-[A-Za-z0-9_-]{8,32}\.css|atlas-(?:mark|orbits)-[A-Za-z0-9_-]{8,32}\.svg)$/
const report = { requests: 0, blocked: 0, version_checked: [], errors: [] }
const last = new Map()
let stage = 'start'
let sealed = false
let origin, address, VERSION, TOTAL, TYPES

class Failure extends Error {}
function check(ok, reason) { if (!ok) throw new Failure(reason) }
function error(section, e) {
  const reason = e instanceof Failure ? e.message : e?.name === 'TimeoutError' ? 'timeout' : 'operation_failed'
  const code = section + '.' + reason
  if (!report.errors.includes(code)) report.errors.push(code)
}
function progress(name, fields = {}) {
  stage = name
  process.stdout.write(JSON.stringify({ stage, ...fields, elapsed_ms: Math.round(performance.now() - started) }) + '\n')
}

// Limit the course client to one canonical hostname or public IPv4 address, port 443.
// Resolve DNS once, reject mixed public/private results, then pin the chosen address.
function publicIPv4(value) {
  if (!isIPv4(value)) return false
  const [a, b, c] = value.split('.').map(Number)
  return a > 0 && a < 224 && a !== 10 && a !== 127 &&
    !(a === 100 && b >= 64 && b <= 127) && !(a === 169 && b === 254) &&
    !(a === 172 && b >= 16 && b <= 31) &&
    !(a === 192 && (b === 168 || (b === 0 && [0, 2].includes(c)) || (b === 88 && c === 99))) &&
    !(a === 198 && (b === 18 || b === 19 || (b === 51 && c === 100))) &&
    !(a === 203 && b === 0 && c === 113)
}
function approvedOrigin(raw) {
  check(typeof raw === 'string' && /^https:\/\/[A-Za-z0-9.-]{3,253}$/.test(raw), 'invalid_origin')
  const host = raw.slice(8).toLowerCase()
  const labels = host.split('.')
  check(isIPv4(host) ? publicIPv4(host) :
    labels.length >= 2 && /^[a-z]{2,63}$/.test(labels.at(-1)) &&
    labels.every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)), 'invalid_origin')
  const u = new URL(raw)
  check(u.hostname === host && u.origin === raw.toLowerCase(), 'invalid_origin')
  return u.origin
}
async function resolveAddress(host) {
  if (isIPv4(host)) return host
  const rows = await lookup(host, { family: 4, all: true })
  check(rows.length && rows.every(row => publicIPv4(row.address)), 'invalid_address')
  return rows[0].address
}
function localPath(value, directory) {
  const absolute = process.platform === 'win32' ? /^[A-Za-z]:[\\/]/ : /^\/[^/]/
  check(typeof value === 'string' && absolute.test(value) && !/[\x00-\x1f]/.test(value), 'invalid_local_path')
  const resolved = fs.realpathSync(value)
  check(absolute.test(resolved), 'invalid_local_path')
  const stat = fs.statSync(resolved)
  if (directory) {
    check(stat.isDirectory() && path.basename(resolved) === 'playwright-core', 'invalid_playwright')
    const pkg = JSON.parse(fs.readFileSync(path.join(resolved, 'package.json'), 'utf8'))
    check(pkg.name === 'playwright-core', 'invalid_playwright')
  } else {
    check(stat.isFile() && /^(msedge(?:\.exe)?|microsoft-edge(?:-stable)?)$/i.test(path.basename(resolved)),
      'invalid_edge')
    fs.accessSync(resolved, fs.constants.X_OK)
  }
  return resolved
}
function expected(version, counts) {
  check(typeof version === 'string' && /^dv_[0-9a-f]{32}$/.test(version), 'invalid_version')
  const keys = ['paper', 'patent', 'project', 'award']
  check(counts && typeof counts === 'object' && !Array.isArray(counts) && Object.keys(counts).length === 4 &&
    keys.every(k => Object.hasOwn(counts, k) && Number.isSafeInteger(counts[k]) && counts[k] >= 0),
    'invalid_counts')
  const sum = keys.reduce((total, k) => total + counts[k], 0)
  check(Number.isSafeInteger(sum) && sum >= 1000000, 'invalid_total')
  return { version, types: Object.freeze({ ...counts }), total: sum }
}
function configure(env) {
  check(!env.NODE_DEBUG && !env.DEBUG && !env.PWDEBUG && !env.SSLKEYLOGFILE &&
    env.NODE_TLS_REJECT_UNAUTHORIZED !== '0' && !/--(?:tls-keylog|inspect)/.test(env.NODE_OPTIONS || ''),
    'unsafe_environment')
  origin = approvedOrigin(env.SOFF_COURSE_ORIGIN)
  const username = env.SOFF_COURSE_USER
  check(typeof username === 'string' && /^[A-Za-z0-9_.-]{1,64}$/.test(username), 'invalid_user')
  let counts
  try { counts = JSON.parse(env.SOFF_COURSE_COUNTS) } catch { throw new Failure('invalid_counts') }
  const spec = expected(env.SOFF_COURSE_VERSION, counts)
  VERSION = spec.version
  TYPES = spec.types
  TOTAL = spec.total
  return { username, executablePath: localPath(env.SOFF_EDGE_EXE, false),
    playwright: localPath(env.SOFF_PLAYWRIGHT_CORE, true) }
}
function classify(p) {
  if (!p.startsWith(apiPrefix)) return null
  const k = p.slice(apiPrefix.length)
  if (k === 'catalog-status') return 'catalog'
  if (['works', 'session', 'facets'].includes(k)) return k
  if (/^works\/[A-Za-z0-9_-]{1,96}$/.test(k)) return 'detail'
  if (/^scholars\/[A-Za-z0-9_-]{1,96}\/portal$/.test(k)) return 'portal'
  if (k.startsWith('stats/') && Object.hasOwn(panels, k.slice(6))) return k.slice(6)
  return null
}
function record(kind, data, params) {
  check(data && typeof data === 'object' && !Array.isArray(data), 'invalid_json')
  const expectsVersion = !['catalog', 'detail', 'session'].includes(kind)
  if (expectsVersion || Object.hasOwn(data, 'data_version')) {
    check(data.data_version === VERSION, 'wrong_version')
    if (!report.version_checked.includes(kind)) report.version_checked.push(kind)
  }
  if (kind === 'session') {
    check(data.user_id === null, 'not_anonymous')
    return
  }
  if (kind === 'catalog') {
    check(data.real_count === TOTAL && data.simulation_count === 0, 'wrong_counts')
  }
  if (kind === 'works') {
    check(Array.isArray(data.items) && data.items.length && data.items.every(w => w.simulated === false),
      'missing_or_simulated')
    const q = params.get('q') || ''
    check(data.total > 0 && data.total <= TOTAL, 'wrong_total')
    check(data.page === Number(params.get('page') || 1) && data.query_context, 'invalid_page')
    if (data.page > 1) check(params.get('query_context') === data.query_context, 'context_mismatch')
    check(q === 'analysis' && data.page_size === 20 && Number.isInteger(data.total), 'unexpected_result')
  }
  if (kind === 'detail') check(data.simulated === false && data.id && data.title && data.source?.name, 'detail_data')
  if (kind === 'portal') check(data.scholar?.id && Array.isArray(data.works) &&
    data.works.every(w => w.simulated === false), 'portal_data')
  if (Object.hasOwn(panels, kind)) {
    const omitted = kind === 'hotspots' ? data.unknown_count : 0
    check(Number.isInteger(omitted) && omitted >= 0 && data.denominator + omitted === TOTAL, 'denominator')
    if (kind === 'types') check(data.groups?.length === 4 && Object.entries(TYPES).every(([k, n]) =>
      data.groups.some(g => g.type === k && g.count === n)), 'distribution')
    if (kind === 'collaborations') check(data.edges?.length > 0 && data.nodes?.length > 1, 'empty_graph')
  }
  last.set(kind, data)
}

// The Basic header exists only in Node's individual, allowlisted HTTPS requests.
// Edge, page code and the Playwright cookie jar never receive the credentials.
function readAuthorization(username) {
  check(!process.stdin.isTTY, 'pipe_required')
  const input = Buffer.alloc(258)
  try {
    let length = 0
    while (length < input.length && fs.readSync(0, input, length, 1, null)) {
      if (input[length] === 10) break
      length++
    }
    if (length && input[length - 1] === 13) length--
    const line = input.subarray(0, length)
    check(length >= 1 && length <= 256 && line.every(b => b >= 32 && b <= 126) &&
      line.some(b => b !== 32), 'invalid_stdin')
    const credentials = Buffer.concat([Buffer.from(username + ':', 'ascii'), line])
    try { return 'Basic ' + credentials.toString('base64') } finally { credentials.fill(0) }
  } finally {
    input.fill(0)
  }
}

// The anonymous TLS challenge counts towards the limit, not as a page navigation.
let homeRequested = false
function allow(req) {
  const u = new URL(req.url())
  check(!sealed && u.origin === origin && !u.username && !u.password && !u.hash &&
    req.method() === 'GET' && !req.redirectedFrom(), 'outside_scope')
  const kind = classify(u.pathname)
  if (req.isNavigationRequest()) {
    check(!homeRequested && u.pathname + u.search === startPath, 'unexpected_navigation')
    homeRequested = true
  } else if (kind) {
    check(req.resourceType() === 'fetch', 'unexpected_resource')
    if (kind === 'works') {
      const fields = new Set(['q', 'sort', 'page', 'page_size', 'query_context'])
      for (const key of u.searchParams.keys()) {
        check(fields.delete(key), 'unexpected_parameter')
      }
      check(['1', '2'].includes(u.searchParams.get('page')) && u.searchParams.get('page_size') === '20' &&
        u.searchParams.get('q') === 'analysis' && u.searchParams.get('sort') === 'relevance' &&
        u.search.length <= 512, 'unexpected_search')
      check(u.searchParams.get('page') === '1' ? !u.searchParams.has('query_context') :
        !!last.get('works') && u.searchParams.get('query_context') === last.get('works').query_context, 'unexpected_context')
    } else check(!u.search, 'unexpected_parameter')
  } else {
    check(assetPattern.test(u.pathname) && !u.search, 'unexpected_path')
  }
  return { u, kind }
}

// Do not pass through browser headers, cookies, bodies or proxy settings. Only
// Content-Type and policy headers are exposed to Edge. No HTTP redirects or retries.
function getOnce(u, kind, authorization) {
  return new Promise((resolve, reject) => {
    const auth = authorization ? { Authorization: authorization } : {}
    const request = https.get({
      hostname: new URL(origin).hostname, port: 443, path: u.pathname + u.search,
      method: 'GET', agent: false, rejectUnauthorized: true, minVersion: 'TLSv1.2',
      family: 4, autoSelectFamily: false, lookup: (_host, _options, done) => done(null, address, 4),
      headers: { ...auth, Accept: kind ? 'application/json' : '*/*',
        'Accept-Encoding': 'identity' }
    }, res => {
      const chunks = []
      let n = 0
      res.on('error', () => reject(new Failure('incomplete_response')))
      res.on('data', chunk => {
        n += chunk.length
        if (n > 4194304) request.destroy(new Failure('response_too_large'))
        else chunks.push(chunk)
      })
      res.on('end', () => {
        if (!res.complete) return reject(new Failure('incomplete_response'))
        resolve({ code: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) })
      })
    })
    const timer = setTimeout(() => request.destroy(new Failure('timeout')), kind === 'collaborations' ? 45000 : 16000)
    request.on('close', () => clearTimeout(timer))
    request.on('error', e => {
      if (e instanceof Failure) reject(e)
      else reject(new Failure(/CERT|TLS|SSL|ISSUER|SELF_SIGNED/.test(e.code || '') ? 'tls' : 'transport'))
    })
  })
}

async function installGuard(context, page, authorization) {
  await context.routeWebSocket('**/*', async ws => {
    sealed = true
    report.blocked++
    error('network', new Failure('socket_blocked'))
    await ws.close().catch(() => {})
  })
  await context.route('**/*', async route => {
    let kind = null
    try {
      check(route.request().frame() === page.mainFrame(), 'unexpected_frame')
      const allowed = allow(route.request())
      const u = allowed.u
      kind = allowed.kind
      if (kind === 'detail') check(last.get('works')?.items.some(x =>
        u.pathname === apiPrefix + 'works/' + encodeURIComponent(x.id)), 'unexpected_work')
      if (kind === 'portal') check(last.get('detail')?.authors.some(a =>
        u.pathname === apiPrefix + 'scholars/' + encodeURIComponent(a.id) + '/portal'), 'unexpected_scholar')
      check(report.requests < LIMIT, 'request_limit')
      report.requests++
      const { code, headers, body } = await getOnce(u, kind, authorization)
      check(code < 300 || code >= 400, 'redirect_blocked')
      const mime = headers['content-type'] || ''
      if (!(kind === 'session' && code === 401)) {
        check(code === 200, 'http_' + code)
        if (kind) {
          check(/^application\/json\b/i.test(mime), 'expected_json')
          let data
          try { data = JSON.parse(body.toString('utf8')) } catch { throw new Failure('invalid_json') }
          record(kind, data, u.searchParams)
        }
      }
      const safe = { 'cache-control': 'no-store', 'referrer-policy': 'no-referrer', 'content-type': mime }
      for (const key of ['content-security-policy', 'x-content-type-options']) {
        if (headers[key]) safe[key] = headers[key]
      }
      await route.fulfill({ status: code, body, headers: safe })
    } catch (e) {
      sealed = true
      report.blocked++
      error(kind || 'network', e)
      await route.abort('blockedbyclient').catch(() => {})
    }
  })
}

const clean = s => String(s).replace(/\s+/g, ' ').trim()
async function run() {
  const { username, executablePath, playwright } = configure(process.env)
  const { chromium } = require(playwright)
  check(chromium && typeof chromium.launch === 'function', 'invalid_playwright')
  const authorization = readAuthorization(username)
  address = await resolveAddress(new URL(origin).hostname)
  // Only proceed if this exact TLS origin challenges anonymous visitors.
  report.requests++
  const probe = await getOnce(new URL(startPath, origin), null, null)
  check(probe.code === 401 && /^Basic(?:\s|$)/i.test(probe.headers['www-authenticate'] || ''),
    'expected_basic_challenge')
  const browserEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    /^(?:SystemRoot|WINDIR|TEMP|TMP|PATH|USERPROFILE|LOCALAPPDATA|APPDATA|ProgramFiles(?:\(x86\))?|SystemDrive|HOME|DISPLAY|XAUTHORITY|LANG)$/i.test(key)))
  const browser = await chromium.launch({ executablePath, headless: false, env: browserEnv,
    args: ['--inprivate', '--start-maximized', '--no-first-run', '--no-proxy-server',
      '--disable-background-networking', '--disable-sync', '--disable-component-update',
      '--disable-domain-reliability', '--disable-extensions', '--disable-breakpad',
      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp', '--host-resolver-rules=MAP * ~NOTFOUND'] })
  try {
    const context = await browser.newContext({ serviceWorkers: 'block', acceptDownloads: false,
      viewport: null, ignoreHTTPSErrors: false, locale: 'zh-CN' })
    const page = await context.newPage()
    await installGuard(context, page, authorization)
    page.setDefaultTimeout(18000)
    page.on('pageerror', () => error('page', new Failure('javascript_error')))
    page.on('popup', p => { error('page', new Failure('popup')); p.close().catch(() => {}) })
    page.on('download', d => { error('page', new Failure('download')); d.cancel().catch(() => {}) })
    const pause = ms => page.waitForTimeout(ms)
    const focus = async locator => {
      await locator.evaluate(el => el.scrollIntoView({ block: 'center', behavior: 'smooth' }))
      await pause(850)
    }
    const showTop = async () => {
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'smooth' }))
      await pause(800)
    }
    const cards = page.locator('main article.card h3 a')
    const summary = page.locator('section[aria-label="检索结果"] p[role="status"]').filter({ hasText: VERSION })
    const showResults = async (button, number) => {
      await Promise.all([
        page.waitForResponse(r => {
          const u = new URL(r.url())
          return r.status() === 200 && u.origin === origin && classify(u.pathname) === 'works' &&
            u.searchParams.get('q') === 'analysis' && u.searchParams.get('page') === String(number)
        }),
        button.click()
      ])
      const works = last.get('works')
      check(works?.page === number && works.total > works.page_size, 'missing_results')
      await summary.filter({ hasText: '共 ' + works.total + ' 条' }).waitFor()
      await page.locator('nav[aria-label="分页"] button[aria-current="page"]')
        .filter({ hasText: new RegExp('^' + number + '$') }).waitFor()
      await page.waitForFunction(ids => {
        const links = document.querySelectorAll('main article.card h3 a')
        return links.length === ids.length && ids.every((id, i) =>
          links[i].getAttribute('href') === '/b-course/works/' + encodeURIComponent(id))
      }, works.items.map(w => w.id))
      const titles = await cards.allTextContents()
      check(titles.length === works.items.length && titles.every((s, i) => clean(s) === clean(works.items[i].title)),
        'rendered_titles')
      await focus(summary)
      progress('results', { page: number, matches: works.total, version: VERSION })
      await pause(4000)
      return works
    }

    progress('opening')
    await page.goto(origin + startPath, { waitUntil: 'domcontentloaded' })
    await page.bringToFront()
    const search = page.locator('#home-q')
    await search.waitFor()
    await page.locator('p.mock-banner[role="note"]').filter({ hasText: '只读联调' })
      .filter({ hasText: String(TOTAL) }).waitFor()
    check(last.has('catalog') && !(await page.locator('header a[href^="/b-course/login"]').count()), 'read_only_banner')
    progress('home', { real: TOTAL, simulated: 0 })
    await pause(3200)
    await search.click()
    // Use a single input event, independent of focus changes and the OS input method.
    // Facets may render an empty state. Their API version is verified below.
    await search.fill('analysis')
    await pause(1300)
    check(await search.inputValue() === 'analysis', 'search_input')
    const first = await showResults(page.locator('form[role="search"] button[type="submit"]'), 1)
    const next = page.getByRole('button', { name: '下一页', exact: true })
    await focus(next)
    await pause(1400)
    const second = await showResults(next, 2)
    check(first.total === second.total && first.query_context === second.query_context &&
      second.items.every(w => !first.items.some(prev => prev.id === w.id)), 'page_mismatch')

    const i = second.items.findIndex(w => w.authors?.some(a => a.id))
    check(i >= 0, 'no_authored_work')
    const item = second.items[i]
    await focus(cards.nth(i))
    await cards.nth(i).hover()
    await pause(1200)
    await cards.nth(i).click()
    const title = page.locator('main article h1')
    await title.waitFor()
    const detail = last.get('detail')
    check(detail?.id === item.id && clean(await title.innerText()) === clean(item.title) &&
      clean(detail.title) === clean(item.title) &&
      (await page.locator('main article').innerText()).includes(detail.source.name), 'detail_identity')
    await showTop()
    progress('work_detail', { matched: true })
    await pause(5400)
    const link = page.locator('main article a[href^="/b-course/scholars/"]').first()
    const href = await link.getAttribute('href')
    await focus(link)
    await link.hover()
    await pause(1200)
    await link.click()
    await page.locator('main nav[aria-label="成果类型"]').waitFor()
    const portal = last.get('portal')
    check(portal && href === '/b-course/scholars/' + encodeURIComponent(portal.scholar.id) &&
      detail.authors.some(a => a.id === portal.scholar.id), 'scholar_identity')
    check(!(await page.locator('section[aria-label="认领状态"] a').count()), 'unexpected_write_entry')
    await showTop()
    progress('scholar_portal', { matched: true, version: VERSION })
    await pause(5500)

    const stats = page.locator('header nav a[href="/b-course/stats"]')
    await stats.hover()
    await pause(1000)
    await stats.click()
    await showTop()
    progress('statistics_loading')
    const typePanel = page.locator('main section[aria-labelledby="stats-types"]')
    await typePanel.locator('tbody tr').first().waitFor()
    await focus(typePanel)
    const loadGraph = page.getByRole('button', { name: '加载全部合作关系', exact: true })
    if (await loadGraph.isVisible()) await loadGraph.click()
    await Promise.all(Object.entries(panels).map(async ([kind, id]) => {
      const section = page.locator('main section[aria-labelledby="stats-' + id + '"]')
      const meta = section.locator('p').filter({ hasText: VERSION })
      await meta.waitFor({ timeout: kind === 'collaborations' ? 43000 : 18000 })
      const data = last.get(kind)
      check(data && (await meta.innerText()).includes('分母 ' + data.denominator + ' 条成果'), 'display_count')
      if (kind === 'types') {
        const cells = await section.locator('tbody tr td:nth-child(2)').allTextContents()
        check(cells.length === 4 && cells.every((s, i) => Number(s) === data.groups[i].count), 'type_table')
      }
    }))
    check(['facets', 'works', 'portal', ...Object.keys(panels)].every(k => report.version_checked.includes(k)),
      'missing_version')
    check(!report.errors.length && report.blocked === 0 && report.requests <= LIMIT, 'request_checks')
    sealed = true
    await focus(typePanel)
    progress('statistics_verified', { real: TOTAL, simulated: 0, counts: TYPES, version: VERSION, hold_seconds: 120 })
    await pause(120000)
    check(!report.errors.length && !report.blocked && new URL(page.url()).pathname === '/b-course/stats',
      'interrupted')
    await context.close()
  } finally {
    sealed = true
    await browser.close()
  }
}

// Pure checks only. Never load Playwright, read stdin, resolve a host or open a socket.
function selfTest() {
  const assert = require('node:assert/strict')
  origin = approvedOrigin('https://course.invalid')
  for (const value of ['http://course.invalid', 'https://course.invalid/', 'https://user@course.invalid',
    'https://course.invalid:443', 'https://course.invalid?q', 'https://course.invalid#x', 'https://localhost']) {
    assert.throws(() => approvedOrigin(value), Failure)
  }
  const request = (path, method = 'GET', navigation = false) => ({
    url: () => new URL(path, origin).href, method: () => method, redirectedFrom: () => null,
    isNavigationRequest: () => navigation, resourceType: () => 'fetch'
  })
  report.requests = 1 // simulate successful anonymous challenge
  assert.throws(() => allow(request('/b-course/stats', 'GET', true)), Failure)
  assert.equal(allow(request(startPath, 'GET', true)).kind, null)
  assert.throws(() => allow(request(startPath, 'GET', true)), Failure)
  report.requests = 0
  assert.equal(allow(request('/b-course/assets/HomeView-abcdefgh.js')).kind, null)
  for (const name of ['atlas-mark', 'atlas-orbits']) {
    assert.equal(allow(request(`/b-course/assets/${name}-abcdefgh.svg`)).kind, null)
  }
  assert.throws(() => allow(request('/b-course/assets/unknown-abcdefgh.svg')))
  assert.equal(allow(request(apiPrefix + 'stats/types')).kind, 'types')
  const query = apiPrefix + 'works?q=analysis&page_size=20&sort=relevance&page='
  assert.equal(allow(request(query + '1')).kind, 'works')
  assert.throws(() => allow(request(query + '2')), Failure)
  last.set('works', { query_context: 'test' })
  assert.equal(allow(request(query + '2&query_context=test')).kind, 'works')
  for (const url of ['https://outside.invalid' + apiPrefix + 'session', '/api/v1/b/works', apiPrefix + 'claims',
    apiPrefix + 'session?extra=1', query + '1&q=other', '/b-course/../other', '/b-course/assets/unknown.js']) {
    assert.throws(() => allow(request(url)), Failure)
  }
  assert.throws(() => allow(request(apiPrefix + 'session', 'POST')), Failure)
  assert.throws(() => allow({ ...request(apiPrefix + 'session'), redirectedFrom: () => ({}) }), Failure)
  const counts = { paper: 1000000, patent: 1, project: 1, award: 1 }
  const version = 'dv_' + '0'.repeat(32)
  assert.equal(expected(version, counts).total, 1000003)
  assert.throws(() => expected(version, { ...counts, project: -1 }), Failure)
  assert.throws(() => expected('wrong', counts), Failure)
  sealed = true
  assert.throws(() => allow(request(apiPrefix + 'session')), Failure)
  progress('self_test', { passed: true, requests: 0, network: false })
}

async function main(args) {
  if (!args.length) return progress('offline', { network: false, requests: 0 })
  check(args.length === 1, 'invalid_options')
  if (args[0] === '--self-test') return selfTest()
  check(args[0] === '--allow-network', 'network_disabled')
  await run()
}
main(process.argv.slice(2)).catch(e => error('demo', e)).finally(() => {
  if (stage === 'offline' || stage === 'self_test') return
  const passed = !report.errors.length && report.blocked === 0
  process.exitCode = passed ? 0 : 1
  progress('finished', { passed, last_stage: stage, requests: report.requests, blocked: report.blocked, errors: report.errors })
})
