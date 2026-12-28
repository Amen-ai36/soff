// Read-only checks for the A cloud release. No login, screenshots or personal metadata.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'

const publicSite = process.env.M4_PUBLIC_URL
const base = new URL(publicSite || 'http://localhost:17404/cloud/')
assert(['http:', 'https:'].includes(base.protocol) && !base.username && !base.password)
const api = publicSite ? '/api/v1/' : '/sample-api/'
const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(15000)
  const errors = []
  page.on('pageerror', e => errors.push(e.name))
  await page.route('**/*', route => {
    const req = route.request()
    return req.method() === 'GET' && new URL(req.url()).origin === base.origin ? route.continue() : route.abort()
  })
  const visible = s => page.locator(s).first().waitFor()
  const click = s => page.locator(s).first().click()
  const fits = async () => assert(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth))
  const response = async (path, action) => {
    const [res] = await Promise.all([
      page.waitForResponse(r=> new URL(r.url()).pathname===api+path), action(),
    ])
    assert.equal(res.status(),200)
    return res.json()
  }
  const go = hash => page.goto(base.href+'#'+hash)
  const first = await response('works',()=>go('works'))
  assert.equal(first.total,1000000)
  assert(first.data_version && first.items.every(w=>w.is_simulated===false))
  const same = r => assert.equal(r.data_version,first.data_version)
  await page.fill('[name=page]','200000')
  const last = await response('works',()=>click('[data-form=jump] button'))
  same(last)
  assert.equal(last.page,200000)
  assert.equal(last.items.length,5)
  await page.waitForSelector('[data-action=page-next]:disabled')
  const row = last.items.at(-1)
  const detail = await response('works/'+row.work_id,()=>page.locator('.result-card a').last().click())
  same(detail)
  assert(detail.doi && row.doi===detail.doi && detail.work_id===row.work_id && detail.is_simulated===false)
  await visible('aside a[href^="#scholar/"]')
  const author = detail.authors[0].scholar_id
  const portal = await response('scholars/'+author+'/portal',()=>click('aside a[href^="#scholar/"]'))
  same(portal)
  assert.equal(portal.scholar.scholar_id,author)
  await visible('aside h2')
  const claimLinks = await page.locator('a[href^="#claim/"]').count()
  assert.equal(await page.locator('input[type=password],a[href="#login"]').count(),0)
  if (!publicSite || process.env.M4_STRICT) assert.equal(claimLinks,0)
  await go('works')
  await page.fill('#keyword',detail.doi)
  const exact=await response('works',()=>click('.search-form button.primary'))
  same(exact)
  assert.equal(exact.total,1)
  assert.equal(exact.items[0].work_id,row.work_id)
  const stats=await response('statistics',()=>go('stats'))
  same(stats)
  assert.equal(stats.total,first.total)
  assert.equal(stats.by_type.paper,first.total)
  await visible('meter')
  await fits()
  await page.setViewportSize({width:360,height:800})
  const graph=await response('statistics/cooperations',()=>go('collab'))
  same(graph)
  await visible('.graph')
  await fits()
  const edge=graph.edges[0]
  await page.selectOption('[name=start]',edge.source_scholar_id)
  await page.selectOption('[name=end]',edge.target_scholar_id)
  await click('[data-form=path] button')
  await visible('#path-result .button')
  await fits()
  const proof=await response('works/'+edge.supporting_work_ids[0],()=>click('#path-result .button'))
  same(proof)
  const authors = new Set(proof.authors.map(a=>a.scholar_id))
  assert(authors.has(edge.source_scholar_id)&&authors.has(edge.target_scholar_id))
  await visible('aside h2')
  await fits()
  if (!publicSite) {
    await click('a[href="/defense.html"]')
    await visible('.showcase a[href^="cloud/"]')
  }
  assert.deepEqual(errors,[])
  console.log('PASS',publicSite?'ELB':'SSH',first.data_version,first.total,'page 200000, DOI, detail, portal, stats, coauthor evidence, read-only portal claim links',claimLinks)
}finally{await browser.close()}
