import { esc, results } from './views.js'

const el = (id) => document.getElementById(id)
const outlet = el('results')
let lastPage = 1
let pending

function go(q, page = 1) {
  const hash = '#' + new URLSearchParams({ q, page })
  if (location.hash === hash) render()
  else location.hash = hash
}

async function render() {
  pending?.abort()
  const controller = new AbortController()
  pending = controller
  const hash = location.hash.slice(1)
  const detail = hash.startsWith('work/')
  const args = new URLSearchParams(hash)
  const term = detail ? hash.slice(5) : args.get('q') || ''
  const page = detail ? 1 : Number(args.get('page') || 1)
  el('q').value = term
  outlet.replaceChildren()
  el('status').textContent = '正在读取已发布快照…'
  try {
    const res = await fetch('/catalog?' + new URLSearchParams({ q: term, page }), {
      signal: controller.signal,
    })
    if (!res.ok) throw Error(res.status === 400 ? '页码或查询无效，请返回全部论文。' : '快照读取失败。')
    const data = await res.json()
    if (controller.signal.aborted) return
    const { source, items, total, pageSize } = data
    el('total').textContent = source.total.toLocaleString('en-US')
    el('version').textContent = '版本 ' + source.version + ' · SQLite 只读 · 每页 ' + pageSize + ' 条'
    el('origin').textContent = [
      '快照 ' + source.snapshot,
      '清单指纹 ' + source.manifest,
      '发布时间 ' + source.published,
    ].join('\n')
    lastPage = Math.ceil(source.total / pageSize)
    if (detail) {
      const row = items[0]
      if (!row || String(row.n) !== term) throw Error('找不到这条成果。')
      el('status').textContent = '模拟论文 · 第 ' + (row.n + 1).toLocaleString('en-US') + ' 条'
      outlet.innerHTML = `<article class="card"><h2>${esc(row.title)}</h2>
        <p>模拟 DOI　${esc(row.doi)}</p><p>规范成果编号　${esc(row.work_id)}</p>
        <p>来源　synthetic · 课程合成数据</p><button id="back">返回成果列表</button></article>`
      el('back').onclick = () => go('', Math.floor(row.n / pageSize) + 1)
      return
    }
    const start = (page - 1) * pageSize
    el('status').textContent = total
      ? '第 ' +
        (start + 1) +
        ' – ' +
        (start + items.length) +
        ' 条，共 ' +
        total.toLocaleString('en-US') +
        ' 条匹配'
      : '共 0 条匹配'
    outlet.innerHTML = results(
      {
        page,
        pageSize,
        total,
        version: '模拟快照 v' + source.version,
        rows: items.map((item) => ({
          id: item.n,
          title: item.title,
          source: item.doi,
          type: '论文',
          simulated: true,
        })),
      },
      false,
    )
    outlet.querySelector('[data-action=page-prev]').onclick = () => go(term, page - 1)
    outlet.querySelector('[data-action=page-next]').onclick = () => go(term, page + 1)
    const jump = outlet.querySelector('[data-form=jump]')
    if (jump)
      jump.onsubmit = (event) => {
        event.preventDefault()
        go(term, jump.elements.page.valueAsNumber)
      }
  } catch (err) {
    if (!controller.signal.aborted) el('status').textContent = err.message
  }
}
el('search').onsubmit = (event) => {
  event.preventDefault()
  go(el('q').value.trim())
}
el('reset').onclick = () => go('')
el('last').onclick = () => go('', lastPage)
el('example').onclick = () => go('Simulated work 999999')
window.addEventListener('hashchange', render)
render()
