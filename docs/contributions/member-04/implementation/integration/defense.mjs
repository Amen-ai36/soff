// Read-only smoke tests through the member 4 SSH forward.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
const base = 'http://localhost:17404/'
const page = await browser.newPage()
page.setDefaultTimeout(7000)
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
const check = (text) => page.getByText(text).first().waitFor()
const fits = async () =>
  assert(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    new URL(page.url()).pathname,
  )
const click = (s) => page.locator(s).first().click()
const shoot = async (name) => {
  if (process.env.M4_SHOTS)
    await page.screenshot({ path: process.env.M4_SHOTS + '/' + name + '.png', fullPage: true })
}
const home = async () => {
  await page.getByText('返回答辩首页', { exact: true }).first().click()
  await page.waitForSelector('.showcase')
}
try {
  for (const width of [1366, 360]) {
    await page.setViewportSize({ width, height: 850 })
    await page.goto(base + 'defense.html')
    await fits()
    await shoot('defense-' + width)
    await click('a[href^="samples/"]')
    await check(/共 3 条/)
    await fits()
    await page.selectOption('#type', '专利')
    await click('.search-form button.primary')
    await check(/没有匹配/)
    await page.selectOption('#type', '论文')
    await page.fill('#year', '1976')
    await page.fill('#keyword', 'protein')
    await click('.search-form button.primary')
    await check(/共 1 条/)
    await click('.result-card a')
    await check(/共同词 · protein/i)
    await fits()
    await click('.related a')
    await check(/1951/)
    await click('a[href="#stats"]')
    await check(/共 3 条成果/)
    await fits()
    await home()
    await click('a[href^="graph/"]')
    await page.selectOption('[name=start]', 'scholar-03')
    await page.selectOption('[name=end]', 'scholar-04')
    await click('[data-form=path] button')
    await check(/最短路径 · 3 步/)
    assert.equal(await page.locator('#path-result li').count(), 3)
    assert.equal(await page.locator('.graph line.chosen').count(), 3)
    assert.equal(await page.locator('.graph a.chosen').count(), 4)
    await fits()
    if (width === 1366) await shoot('path')
    await click('#path-result .button')
    await page.waitForSelector('a[href^="#feedback/"]')
    await home()
    await click('a[href^="./#scholars"]')
    await page.waitForSelector('a[href^="#scholar/"]')
    await click('a[href="#published"]')
    await check(/共 3 条/)
    await home()
    await click('a[href^="capacity/"]')
    await check('1,000,000')
    await click('#last')
    await check('Simulated work 999999')
    await fits()
    await home()
    console.log(
      'PASS',
      width,
      'real filters, related works, stats, graph path, details, sandbox, last page and return',
    )
  }
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
