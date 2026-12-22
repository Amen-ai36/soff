// Playwright is a test-only tool. Run with a temporary installation outside frontend/.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
const page = await browser.newPage({ viewport: { width: 1366, height: 768 } })
page.setDefaultTimeout(4500)
const base = process.argv[2] || 'http://localhost:4174/'
const go = async (route) => {
  await page.goto(base + '#' + route)
  await page.waitForTimeout(120)
}
const click = async (s) => {
  await page.click(s)
  await page.waitForTimeout(160)
}
const txt = (s) => page.locator(s).innerText()
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
try {
  await go('works')
  await click('form[data-form=search] button.primary')
  await click('[data-action=page-next]')
  assert.match(await txt('.pagination'), /2\s*\/\s*2/)
  await click('[data-action=page-prev]')
  await page.selectOption('#sort', 'year_asc')
  await click('form[data-form=search] button.primary')
  assert.equal(await page.inputValue('#sort'), 'year_asc')
  await go('claim/scholar-01')
  await click('main a[href="#login"]')
  await page.selectOption('#role', 'admin')
  await click('form[data-form=login] button')
  assert.match(page.url(), /#(claim|scholar)\/scholar-01$/)
  await go('admin/review')
  await click('button[value=APPROVED]')
  assert.match(await txt('main'), /APPROVED|已通过/)
  await go('maintain/scholar-01')
  await page.fill('#bio', 'CHECK-DISCARD')
  await click('form[data-form=maintain] button:first-child')
  await go('home')
  await go('maintain/scholar-01')
  assert.notEqual(await page.inputValue('#bio'), 'CHECK-DISCARD')
  await go('collab')
  assert.equal(await page.locator('svg line').count(),3)
  await click('svg a')
  await page.waitForSelector('aside')
  await go('works')
  await page.setViewportSize({width:360,height:800})
  await page.focus('#keyword')
  await page.keyboard.type('2026')
  await page.keyboard.press('Enter')
  await page.waitForSelector('.empty-state')
  await go('collab')
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),360)
  assert.deepEqual(errors, [])
  console.log('PASS pagination / sort / return / review / discard')
} finally {
  await browser.close()
}
