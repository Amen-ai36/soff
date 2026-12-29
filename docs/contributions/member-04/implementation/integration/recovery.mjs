// Intercept every URL locally. No fault is injected into a shared service.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
try {
  const page = await browser.newPage({ viewport: { width: 360, height: 800 } })
  page.setDefaultTimeout(3500)
  const errors = []
  page.on('pageerror', e => errors.push(e.name))
  const origin = 'https://demo.invalid'
  const row = { work_id:'paper', title:'检索与验证', type:'paper', is_simulated:false, authors:[], year:2025 }
  let catalog = 0, searches = 0, release = 'v1', resume
  const wait = new Promise(resolve => { resume = resolve })
  let requested
  const requestedRelated = new Promise(resolve => { requested = resolve })
  await page.route('**/*', async route => {
    const req = route.request()
    const { origin:host, pathname:path, searchParams:params } = new URL(req.url())
    if (host !== origin || req.method() !== 'GET') return route.abort()
    if (/^\/(?:styles\.css|src\/[a-z]+\.js)?$/.test(path)) {
      const name = path === '/' ? '/index.html' : path
      const body = await readFile(new URL('../frontend'+name, import.meta.url))
      return route.fulfill({body,contentType:name.endsWith('.js')?'text/javascript':name.endsWith('.css')?'text/css':'text/html'})
    }
    const ok = data => route.fulfill({ json: {data_version:release,...data} })
    if (path === '/api/v1/catalog') return ++catalog === 1 ? route.fulfill({status:503}) : ok({dblp:true})
    if (path === '/api/v1/works/paper') return ok(row)
    if (path === '/api/v1/works') {
      if (params.get('page_size') === '100') {
        requested()
        await wait
      } else if (++searches === 1) return route.abort()
      return ok({page:1,page_size:5,total:1,items:[row]})
    }
    return route.abort()
  })
  const click = selector => page.locator(selector).first().click()
  const visible = selector => page.locator(selector).first().waitFor()
  await page.goto(origin+'/#works',{waitUntil:'commit'})
  await click('#retry-catalog')
  await visible('[role=alert]')
  assert.match(await page.locator('[role=alert]').innerText(),/网络/)
  await click('[data-action=reload]')
  await click('.result-card a')
  await visible('aside h2')
  await visible('[data-related]')
  assert.equal(await Promise.race([requestedRelated.then(()=>true),page.waitForTimeout(1500).then(()=>false)]),true)
  assert(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth))
  await click('a[href="#works"]')
  await visible('.result-card')
  const done = page.waitForResponse(r=>new URL(r.url()).searchParams.get('page_size')==='100')
  resume()
  await (await done).finished()
  assert.equal(await page.locator('.related').count(),0)
  release = 'v2'
  await click('.result-card a')
  await visible('[data-action=refresh-release]')
  await click('[data-action=refresh-release]')
  await visible('.related')
  assert.equal(catalog,3)
  assert.deepEqual(errors,[])
  console.log('PASS mobile catalog retry, network retry, nonblocking detail, late response, release refresh')
} finally {
  await browser.close()
}
