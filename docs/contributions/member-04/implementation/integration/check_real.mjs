// The helper creates both test roles and supplies a temporary password through stdin.
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'

const password = readFileSync(0, 'utf8')
const base = 'http://127.0.0.1:' + Number(process.argv[2])
const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(5000)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route(base + '/**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.startsWith('/api/v1/')) return route.continue()
    if (!/^\/(?:styles\.css|src\/[a-z]+\.js)?$/.test(path)) return route.abort()
    const target = new URL('../frontend' + (path === '/' ? '/index.html' : path), import.meta.url)
    return route.fulfill({
      body: readFileSync(target),
      contentType:
        (path === '/' ? 'text/html' : path.endsWith('.js') ? 'text/javascript' : 'text/css') +
        '; charset=utf-8',
    })
  })
  const go = (hash) => page.goto(base + '/#' + hash)
  const wait = (text) => page.getByText(text).first().waitFor()
  const login = async (role) => {
    await go('login')
    await page.fill('#username', role)
    await page.fill('#password', password)
    await page.click('[data-form=login] button')
    await page.waitForSelector('[data-action=logout]')
  }
  const logout = async () => {
    await page.click('[data-action=logout]')
    await page.waitForSelector('.hero')
  }
  await login('reader')
  assert.equal(await page.locator('a[href="#admin/tasks"]').count(), 0)
  await go('scholars')
  await page.fill('#portal', 'test-portal')
  await page.click('button[value=claim]')
  await page.fill('#evidence', 'synthetic-only')
  await page.click('[data-form=claim] button')
  await wait(/PENDING/)
  const id = (await page.locator('main .card h2').innerText()).split(' ')[0]
  await logout()
  await login('operator')
  await page.click('a[href="#admin/review"]')
  await page.fill('#number', id)
  await page.click('[data-form=lookup] button')
  await page.fill('#reason', '隔离测试')
  await page.click('button[value=APPROVED]')
  await wait(/APPROVED/)
  await page.click('a[href="#admin/tasks"]')
  await page.fill('#source', 'demo')
  await page.click('[data-form=task] button')
  await page.click('[data-action=start]')
  for (let i = 0; i < 15; i++) {
    await page.waitForTimeout(200)
    if ((await page.locator('main').innerText()).includes('SUCCEEDED')) break
    await page.click('[data-action=reload]')
  }
  await wait(/SUCCEEDED.*8 条/)
  await wait(/模拟 6 条/)
  await logout()
  await login('reader')
  await page.click('a[href="#claims"]')
  await page.click('a[href="#maintain/test-portal"]')
  await page.fill('#bio', '隔离测试简介')
  await page.fill('#field', '测试领域')
  await page.click('[data-form=maintain] button.primary')
  await wait('隔离测试简介')
  await logout()
  assert.deepEqual(errors, [])
  console.log('PASS A HTTP sessions, claim, review, ETL start and publish, maintenance')
} finally {
  await browser.close()
}
