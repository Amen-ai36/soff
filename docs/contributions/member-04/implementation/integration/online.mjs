import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
const browser = await chromium.launch({ channel: process.env.BROWSER || 'chrome' })
const auth = process.env.M4_CHECK === 'yes' ? JSON.parse(readFileSync(0, 'utf8')) : null
const page = await browser.newPage({ viewport: { width: 1366, height: 768 } })
page.setDefaultTimeout(8000)
const url = 'http://localhost:17404/'
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
page.on('response', (r) => {
  if (r.status() >= 400) console.log(r.status(), new URL(r.url()).pathname)
})
const click = async (s) => {
  await page.locator(s).first().click()
  await page.waitForTimeout(230)
}
const go = async (hash) => {
  await page.goto(url + '#' + hash)
  await page.waitForTimeout(160)
}
const wait = (s) => page.locator(s).first().waitFor()
const match = async (re) => {
  await page.getByText(re).first().waitFor()
}
const shoot = async (name) => {
  if (process.env.M4_SHOTS)
    await page.screenshot({ path: process.env.M4_SHOTS + '/' + name + '.png', fullPage: true })
}
const login = async (name) => {
  await wait('#username')
  await page.fill('#username', name)
  await page.fill('#password', auth[name])
  await click('form[data-form=login] button')
}
const signout = async () => {
  await click('[data-action=logout]')
  await wait('.hero')
}
try {
  await go('home')
  await wait('.hero')
  await shoot('home')
  console.log('home ms', Math.round(await page.evaluate(() => performance.now())))
  await click('.hero button')
  await wait('.result-card')
  await match(/共 6 条/)
  await shoot('catalog')
  await click('[data-action=page-next]')
  await match(/第 2\/2 页/)
  await page.selectOption('#sort', 'year_desc')
  await click('form[data-form=search] button.primary')
  await match(/第 1\/2 页/)
  await page.fill('#keyword', '无匹配条件xyz')
  await click('form[data-form=search] button.primary')
  await match(/没有匹配/)
  await page.route('**/works?*', (route) => route.fulfill({ status: 503, json: { message: 'offline' } }), {
    times: 1,
  })
  await page.fill('#keyword', '')
  await click('form[data-form=search] button.primary')
  await wait('[role=alert]')
  await click('[data-action=reload]')
  await wait('.result-card')
  await click('a[href^="#work/"]')
  await wait('a[href^="#feedback/"]')
  const work = page.url().split('#')[1]
  await go('stats')
  await wait('meter')
  await shoot('stats')
  await go('collab')
  await match(/没有共同署名/)
  await go('scholars')
  await wait('a[href^="#scholar/"]')
  const paths = await page
    .locator('a[href^="#scholar/"]')
    .evaluateAll((els) => els.map((e) => e.hash.slice(1)))
  assert.notEqual(paths[0], paths[1])
  await go(paths[0])
  await wait('aside')
  console.log(
    'PASS live search, page, sort, empty, failure/retry, detail, stats, graph and distinct scholars',
  )
  await go('published')
  await wait('h1')
  assert.equal(await page.locator('h1').innerText(), '已发布的真实成果')
  await wait('form[data-form=published]')
  await page.fill('#term', 'course')
  await click('form[data-form=published] button')
  await wait('form[data-form=published]')
  assert.equal(await page.locator('[role=alert]').count(), 0)
  if (auth) {
    await go(paths[0])
    await click('a[href^="#claim/"]')
    await click('main a[href="#login"]')
    await login('reader')
    await wait('form[data-form=claim]')
    const denied = await page.evaluate(async () => [
      await fetch('/api/v1/demo/reviews').then((r) => r.status),
      await fetch('/api/v1/claims', { method: 'POST', body: '{}' }).then((r) => r.status),
    ])
    assert.deepEqual(denied, [403, 403])
    await click('form[data-form=claim] button')
    await match(/PENDING/)
    await go('claim/' + paths[0].split('/')[1])
    await click('form[data-form=claim] button')
    await match(/重复/)
    await go(work)
    await click('a[href^="#feedback/"]')
    await page.fill('#message', '课程测试，建议统一显示标题')
    await click('form[data-form=feedback] button')
    await match(/纠错已提交/)
    await signout()
    await go('login')
    await login('reviewer')
    await go('admin/review')
    await page.fill('#reason', '已核验演示编号')
    await click('button[value=APPROVED]')
    await match(/APPROVED/)
    await go('admin/tasks')
    await click('form[data-form=task] button')
    await click('[data-action=reload]')
    await match(/SUCCEEDED/)
    await match(/独立库检索 6 条 · 类型统计合计 6 条/)
    await shoot('admin')
    await signout()
    await go('login')
    await login('reader')
    await go('claims')
    await click('a[href^="#maintain/"]')
    await page.fill('#bio', '放弃本次修改')
    await click('[data-action=discard]')
    await wait('aside')
    assert(!(await page.locator('main').innerText()).includes('放弃本次修改'))
    await click('a[href^="#maintain/"]')
    await page.fill('#bio', '门户保存验收')
    await click('form[data-form=maintain] button.primary')
    await match(/门户保存验收/)
    await page.reload()
    await match(/门户保存验收/)
    await signout()
    console.log(
      'PASS cookie login, CSRF, role denial, claim, duplicate, feedback, review, ETL, edit/discard, persistence, logout',
    )
  }
  await page.setViewportSize({ width: 360, height: 800 })
  for (const h of ['home', 'works', work, 'stats', 'collab', 'scholars', paths[0], 'login']) {
    await go(h)
    await wait('h1')
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360, h)
    if (h === 'works') await shoot('mobile')
  }
  assert.deepEqual(errors, [])
  console.log('PASS mobile 8 pages and no page errors')
} catch (e) {
  console.log((await page.locator('main').innerText()).slice(0, 380))
  throw e
} finally {
  await browser.close()
}
