export const esc = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
export const enc = encodeURIComponent
export const label = (s, fallback = '未提供') => esc(s || fallback)
export const empty = (msg) => `<p class="empty-state">${esc(msg)}</p>`
export const link = (route, title) => `<a class="button" href="#${esc(route)}">${esc(title)}</a>`
export const heading = (title, note = '') =>
  `<div class="page-heading"><div><h1>${esc(title)}</h1><p class="muted">${esc(note)}</p></div></div>`
export const input = (name, title, value = '', extra = 'required') =>
  `<label>${esc(title)}<input id="${name}" name="${name}" value="${esc(value)}" ${extra}></label>`
export const area = (name, title, value = '') =>
  `<label>${title}<textarea id="${name}" name="${name}" required maxlength="1000">${esc(value)}</textarea></label>`
export function select(name, title, options, value) {
  return `<label>${title}<select name="${name}" id="${name}">${Object.entries(options)
    .map(([k, v]) => `<option value="${esc(k)}" ${k === value ? 'selected' : ''}>${esc(v)}</option>`)
    .join('')}</select></label>`
}
export function searchForm(q, people, home = false, orgs = {}, real = false, directory = false) {
  return `<form data-form="search" class="search-form ${home ? 'landing' : ''}">
    ${input('keyword', '关键词', q.keyword, 'maxlength="200" placeholder="输入检索关键词"')}
    ${real && !directory ? '<input type="hidden" name="object" value="works">' : select('object', '查找', { works: '成果', scholars: '学者' }, people ? 'scholars' : 'works')}
    ${
      home || people
        ? ''
        : select(
            'type',
            '成果类型',
            { 全部: '全部', 论文: '论文', 项目: '项目', 专利: '专利', 获奖: '获奖' },
            q.type,
          ) +
          input(
            'year',
            '年份',
            q.year === '全部' ? '' : q.year,
            'inputmode="numeric" placeholder="不限" pattern="[1-9][0-9]{3}"',
          ) +
          select(
            'sort',
            '排序方式',
            { relevance: '相关性', year_desc: '年份从新到旧', year_asc: '年份从旧到新' },
            q.sort,
          )
    }
    <button class="primary">搜索</button>
    ${home || real ? '' : `<details ${q.institution || q.field ? 'open' : ''}><summary>机构与领域筛选</summary>${(Object.keys(orgs).length ? select('institution', '机构', { '': '不限', ...orgs }, q.institution) : input('institution', '机构标识', q.institution, '')) + input('field', '领域标识', q.field, '')}</details>`}
  </form>`
}
export function card(w) {
  return `<article class="result-card"><div class="result-heading"><h3><a href="#work/${enc(w.id)}">${esc(w.title)}</a></h3><span class="badge">${esc(w.type)}</span></div>
    <p>${label(w.year, '年份未知')} · ${label(w.source)} ${w.simulated ? ' · 模拟' : ''}</p>
    <p class="small muted">${w.courseSummary ? esc(w.courseSummary) : label(w.institution, '机构未提供')+' · '+label(w.field, '领域未提供')}</p></article>`
}
export function person(p) {
  return `<article class="result-card"><h3><a href="#scholar/${enc(p.id)}">${esc(p.name)}</a></h3>
    <p>${label(p.institution)} · ${label(p.field)}</p><details><summary>学者编号</summary>${esc(p.id)}</details></article>`
}
export function results(r, people) {
  const pages = Math.max(1, Math.ceil(r.total / r.pageSize))
  return `<div class="result-list">${r.rows.map(people ? person : card).join('') || empty('没有匹配记录，请调整关键词或筛选条件。')}</div>
    <div class="result-footer"><span>共 ${Number(r.total)} 条 · ${esc(r.version)}</span><div class="pagination">
    <button data-action="page-prev" ${r.page <= 1 ? 'disabled' : ''}>上一页</button>第 ${Number(r.page)}/${pages} 页
    <button data-action="page-next" ${r.page >= pages ? 'disabled' : ''}>下一页</button></div>
    ${
      pages > 2
        ? `<form data-form="jump" class="page-jump">
      <input aria-label="目标页码" name="page" type="number" inputmode="numeric" min="1" max="${pages}" step="1" required value="${Number(r.page)}">
      <button>跳转</button></form>`
        : ''
    }</div>`
}
export function stats(s) {
  return (
    heading('公开统计', `共 ${s.total} 条成果 · ${s.version} · ${s.rule || '按公开成果编号去重'}`) +
    `<div class="grid three-columns">${[
      ['成果类型', s.types],
      ['机构排名', s.institutions],
      ['领域分布', s.fields],
    ]
      .map(
        ([title, rows]) =>
          `<article class="card"><h2>${title}</h2>${rows.map((r) => `<p>${esc(r.label)} · ${Number(r.count)} 条</p><meter min="0" max="${Math.max(1, s.total)}" value="${Number(r.count)}"></meter>`).join('') || empty('当前版本暂无该维度数据。')}</article>`,
      )
      .join('')}</div>`
  )
}
// Bound the drawing, but keep all supporting works in the list below.
function graph(edges, names) {
  if (!edges.length) return ''
  const top = [...edges].sort((x, y) => y.weight - x.weight).slice(0, 10)
  const ids = [...new Set(top.flatMap((e) => [e.a, e.b]))].slice(0, 8)
  const points = new Map(
    ids.map((id, i) => {
      const angle = (i / ids.length) * 2 * Math.PI - Math.PI / 2
      return [id, { x: 260 + 173 * Math.cos(angle), y: 179 + 139 * Math.sin(angle) }]
    }),
  )
  const lines = top
    .filter((e) => points.has(e.a) && points.has(e.b))
    .map((e) => {
      const u = points.get(e.a),
        v = points.get(e.b)
      return `<line data-a="${esc(e.a)}" data-b="${esc(e.b)}" x1="${u.x}" y1="${u.y}" x2="${v.x}" y2="${v.y}" stroke="#79adab" stroke-width="${Math.min(10, 2 + Math.sqrt(e.weight))}"><title>共同成果 ${Number(e.weight)} 条</title></line>`
    })
    .join('')
  const nodes = ids
    .map((id, i) => {
      const { x, y } = points.get(id)
      const name = names.get(id) || id
      return `<a data-node="${esc(id)}" href="#scholar/${enc(id)}" aria-label="打开学者 ${i + 1} ${esc(name)}"><title>${esc(name)}</title><rect x="${x - 62}" y="${y - 20}" width="124" height="40" rx="20" fill="#105c55"/><text x="${x}" y="${y + 6}" font-size="16" text-anchor="middle" fill="white">${i + 1} · ${esc([...name].slice(0, 5).join(''))}</text></a>`
    })
    .join('')
  return `<article class="card graph"><h2>合作网络</h2><p>选取本页共同成果较多的关系，最多展示 8 人。线越粗，共同成果越多。点击姓名进入门户。查找路径后，橙色线条标出图中对应的合作关系。</p><svg viewBox="0 0 520 358" aria-label="共同署名关系图">${lines}${nodes}</svg></article>`
}
export function network(data) {
  const names = new Map(data.nodes.map((n) => [n.id, n.name]))
  const edges = data.edges
  const high = Math.max(1, ...edges.map((e) => e.weight))
  return (
    heading('合作关系探索', `${data.version} · 按共同公开成果计算，点击成果可查看依据。`) +
    graph(edges, names) +
    (edges.length && data.nodes.length > 1
      ? `<article class="card route-finder">
      <h2>两位学者如何相连</h2><p>按学者编号区分同名作者。只使用本页有成果佐证的共同署名，查找最少合作步数。</p>
      <form data-form="path">
        ${['起点', '终点'].map((label, index) => `<label>${label}<select name="${index ? 'end' : 'start'}">${data.nodes.map((n, i) => `<option value="${esc(n.id)}" ${i === (index ? data.nodes.length - 1 : 0) ? 'selected' : ''}>${esc(n.name)} · ${esc(n.id)}</option>`).join('')}</select></label>`).join('')}
        <button class="primary">查找路径</button>
      </form><div id="path-result" role="status"></div></article>`
      : '') +
    (edges.length
      ? `<div class="result-list">${edges
          .map(
            (e) => `<article class="card">
    <div class="pair"><a href="#scholar/${enc(e.a)}">${esc(names.get(e.a) || e.a)}</a>
    <meter max="${high}" value="${Number(e.weight)}" aria-label="共同成果数量"></meter>
    <a href="#scholar/${enc(e.b)}">${esc(names.get(e.b) || e.b)}</a></div>
    <details><summary>共同成果 ${Number(e.weight)} 条</summary>${e.workIds.map((id, i) => link('work/' + enc(id), '查看成果 ' + (i + 1))).join(' ')}</details></article>`,
          )
          .join('')}</div>`
      : empty('当前公开数据没有共同署名记录，同名学者不会被合并。')) +
    (data.next ? link('collab/' + enc(data.next), '下一页') : '')
  )
}
