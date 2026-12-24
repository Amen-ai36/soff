// SPEC-M4-005. Only a loopback demo URL is accepted.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
const url = process.argv[2] || 'http://127.0.0.1:17406/'
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+\/$/)
const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(6000)
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  const check = async (s) => page.getByText(s, { exact: true }).first().waitFor()
  const search = async (q) => {
    await page.fill('#q', q)
    await page.click('#search button')
  }
  for (const width of [1366, 360]) {
    await page.setViewportSize({ width, height: 800 })
    await page.goto(url)
    await check('1,000,000')
    await check('Simulated work 0')
    assert.equal(await page.locator('.result-card').count(), 5)
    await page.click('[data-action=page-next]')
    await check('Simulated work 5')
    await page.fill('[name=page]', '100001')
    await page.click('[data-form=jump] button')
    await check('Simulated work 500000')
    await page.click('#last')
    await check('Simulated work 999999')
    assert.match(await page.locator('.pagination').innerText(), /200000\/200000/)
    assert(await page.locator('[data-action=page-next]').isDisabled())
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width)
    await page.click('a[href="#work/999999"]')
    await check('模拟 DOI　10.9999/bench-999999')
    assert.match(await page.locator('#results').innerText(), /[0-9a-f]{64}/)
    await page.click('#back')
    await check('Simulated work 999995')
    await search('10.9999/bench-500001')
    await check('Simulated work 500001')
    assert.equal(await page.locator('.result-card').count(), 1)
    await search('1000000')
    await check('共 0 条匹配')
    await page.click('#example')
    await check('Simulated work 999999')
    await page.click('#reset')
    await check('Simulated work 0')
    console.log('PASS', width, 'page 1 / 2 / 100001 / 200000, details, exact lookup and empty state')
  }
  for (const [path, status] of [
    ['catalog?page=200001', 400],
    ['catalog?page=0', 400],
    ['catalog.db', 404],
  ]) {
    assert.equal((await page.request.get(url + path)).status(), status)
  }
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
