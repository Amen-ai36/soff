import { config } from './config.js'
import { normalizeQuery, createRequestGate, validateClaim, coauthorPath, relatedWorks } from './domain.js'
import {
  esc,
  enc,
  label,
  empty,
  link,
  heading,
  input,
  area,
  select,
  searchForm,
  results,
  card,
  person,
  stats,
  network,
} from './views.js'

const real = config.mode === 'real'
const directory = real && config.directory
const dataset = config.scope === 'dblp-real' ? 'DBLP 真实公开论文' : 'OpenAlex 真实公开样本'
let graphData
const mock = config.mode === 'mock'
const demo = mock || config.sandbox
const provider = mock
  ? (await import('./local.js')).createLocalProvider()
  : config.mode === 'real'
    ? (await import('./real.js')).createRealProvider(config)
    : (await import('./http.js')).createHttpProvider(config)
const accounts = config.members ? await import('./member.js') : null
const gate = createRequestGate()
const app = document.querySelector('#app')
let session = null,
  returnTo = '',
  info = '',
  fault = false,
  people = false,
  submitting = false
let query = { ...normalizeQuery(), sort: 'relevance' }
let context = '',
  publicationQuery = ''
const action = (key, text) => `<button type="button" data-action="${key}">${text}</button>`
const primary = (text) => `<button class="primary">${text}</button>`
const form = (name, body, attrs = '') =>
  `<form class="card auth-card" data-form="${name}" ${attrs}>${body}</form>`
const authenticated = () => session?.role === 'admin'
const route = () => location.hash.slice(1) || 'home'
function go(r) {
  if (route() === r) render()
  else location.hash = r
}
function message(text, err = false) {
  const box = document.querySelector('#notice')
  if (box)
    box.innerHTML = `<div class="notice ${err ? 'error' : 'success'}" role="${err ? 'alert' : 'status'}">${esc(text)}</div>`
}
function shell(content) {
  const nav = [
    ['works', '成果'],
    ...(directory || !config.readOnly ? [['scholars', real && !directory ? '门户' : '学者']] : []),
    ['stats', '统计'],
    ...((real ? directory : !config.readOnly) ? [['collab', '合作探索']] : []),
  ]
  if (config.sandbox) nav.push(['published', '真实成果'])
  if (accounts && authenticated()) nav.push(['admin','管理后台'])
  if (!accounts && session) nav.push(['claims', '我的认领'])
  if (!accounts && authenticated()) nav.push(['admin/review', '审核'], ['admin/tasks', '采集任务'])
  app.innerHTML = `<header class="site-header"><div class="container header-inner">
    <a class="brand" href="${config.defense ? '/defense.html' : '#home'}">学术成果分享平台</a><nav class="nav-links" aria-label="主导航">${nav.map(([url, name]) => `<a href="#${url}" ${route() === url ? 'aria-current="page"' : ''}>${name}</a>`).join('')}</nav>
    <div class="session-actions">${accounts ? (session ? link('me','个人中心') + action('logout','退出') : link('login','登录')+link('register','注册')) : config.readOnly ? '' : session ? `<span class="session-name">${esc(session.displayName)}</span>` + action('logout', '退出') : link('login', '登录')}</div></div></header>
    <div class="simulation-banner">${config.defense ? '<a href="/defense.html">返回答辩首页</a> · ' : ''}${real ? 'A 组 · ' + dataset : mock ? '本地模拟演示 · 数据只在本页保留' : config.sandbox ? (route().split('/')[0] === 'published' ? 'A 组联调 · 只读真实成果' : 'A 组联调 · 课程模拟数据 · 请勿输入真实材料') : '在线服务 · 公开数据以来源标记为准'}</div>
    <main class="container main-content" tabindex="-1" id="main"><div id="notice"></div>${content}</main>`
  document.title = (app.querySelector('h1')?.textContent || '首页') + ' · 学术成果分享平台'
}
function loginView() {
  const fields = mock
    ? input('displayName', '显示名称', '模拟用户') +
      select('role', '模拟角色', { user: '普通用户', admin: '管理员' }, 'user')
    : input('username', '平台账号', '', 'required autocomplete="username"') +
      input('password', '平台密码', '', 'required type="password" autocomplete="current-password"')
  return form(
    'login',
    heading('登录平台', config.sandbox ? '请使用演示账号，不要输入服务器密码。' : '') +
      fields +
      primary('登录'),
  )
}
async function page(name, id) {
  if (accounts && ['login','register','me','claims','claim','suggest','maintain','admin'].includes(name)) {
    if (!session) {
      if (name === 'login' || name === 'register') return accounts.authPage(name === 'register')
      returnTo = route()
      return heading('请先登录','登录后将返回当前操作。')+link('login','去登录')
    }
    return accounts.accountPage(name,id,session,provider)
  }
  if (real && name === 'feedback') return empty('该接口暂不支持在线纠错。')
  const publicPage = directory && ['scholars', 'scholar', 'collab'].includes(name)
  if (config.readOnly && !publicPage && !['home', 'works', 'work', 'stats'].includes(name))
    return empty('此入口只展示真实公开成果。')
  if (real && name === 'home')
    return `<section class="hero"><p class="eyebrow">${dataset}</p>
    <h1>检索公开学术成果</h1><p>${directory ? '按标题、DOI 或署名查找论文，打开详情查看相关成果与合作证据。' : '按标题、类型和年份查找论文，打开详情查看相关成果与匹配依据。'}</p>
    ${searchForm(query, false, true, {}, true, directory)}
    ${config.switchDataset ? (directory ? '<a href="?dataset=openalex#works">查看 OpenAlex 样本</a>' : '<a href="?dataset=dblp#works">查看 DBLP 论文与署名</a>') : ''}</section>`
  if (real && !directory && name === 'scholars')
    return (
      heading('按编号访问门户', '请输入已知的门户编号，当前接口未提供学者名录。') +
      form(
        'portal-id',
        input('portal', '门户编号', '', 'required maxlength="128"') +
          primary('查看门户') +
          '<button name="intent" value="claim">申请认领</button>',
      )
    )

  if (name === 'home')
    return `<section class="hero"><p class="eyebrow">学术发现 / 研究者门户</p>
    <h1>检索学术成果与学者</h1><p class="lead">按关键词、类型与年份查找公开成果，追溯来源和合作关系。</p>${searchForm(query, false, true)}</section>
    <div class="grid three-columns">${[
      ['works', '成果目录', '浏览论文、专利、科研项目和获奖记录'],
      ['stats', '成果分布', '按类型、机构与领域对比成果数量'],
      ['collab', '合作探索', '从共同成果了解学者之间的联系'],
    ]
      .map(([url, title, hint]) => `<a class="card feature" href="#${url}"><h2>${title} ↗</h2>${hint}</a>`)
      .join('')}</div>`
  if (['works', 'scholars'].includes(name)) {
    if (people !== (name === 'scholars')) {
      if (directory) query = { ...normalizeQuery(), sort: 'relevance' }
      people = !people
      query.page = 1
      context = ''
    }
    const top =
      heading(people ? '学者检索' : '成果检索') +
      searchForm(query, people, false, provider.institutions?.(), real, directory) +
      action('clear-query', '清除筛选') +
      (mock ? action('toggle-fault', fault ? '关闭模拟故障' : '模拟依赖故障') : '')
    const q = { ...query, context: query.page > 1 ? context : '' }
    try {
      const r = people
        ? await provider.searchPeople(q)
        : await provider.searchWorks(q, fault ? 'DEPENDENCY_UNAVAILABLE' : undefined)
      if (route() === name && q.page === query.page) context = r.context
      return top + results(r, people)
    } catch (e) {
      if (e.status === 409) {
        context = ''
        query.page = 1
      }
      return top + failure(e)
    }
  }
  if (name === 'stats') return stats(await provider.getStats())
  if (name === 'collab') {
    const data = await provider.getCollaborations(id)
    if (route().split('/')[0] === 'collab') graphData = data
    return network(data)
  }
  if (name === 'work') {
    const w = await provider.getWork(id)
    if (!w) return empty('该成果暂不可访问。')
    const authors = directory
      ? [...new Map(w.signatures.map((a) => [a.id, a])).values()]
      : await Promise.all(w.authors.map((a) => provider.getScholar(a)))
    const html = (
      heading(w.title, `${w.type} · ${w.year ?? '年份未知'}${w.simulated ? ' · 模拟' : ''}`) +
      `<div class="two-columns"><article class="card"><h2>成果信息</h2><p>${label(w.abstract, '暂无摘要或 DOI')}</p><p>机构　${label(w.institution)}</p>
      <p>来源　${label(w.source)}</p>${directory && w.version ? `<p class="muted">发布版本　${esc(w.version)}</p>` : ''}<p>${real ? '发表时间' : config.sandbox ? '读取时间' : '更新时间'}　${label(w.updatedAt)}</p><details><summary>成果编号</summary>${esc(w.id)}</details>
      ${real ? '' : link('feedback/' + enc(id), '提交纠错')} ${link('works', '返回成果')}${accounts ? accounts.workTools(w,session) : ''}</article><aside><h2>署名学者</h2>${authors.filter(Boolean).map(person).join('') || empty('暂无可核对的学者信息。')}</aside></div>`
    )
    return real ? { html: html + '<div data-related role="status">正在读取相关成果…</div>', work: w } : html
  }
  if (name === 'published' && config.sandbox) {
    const current = Math.max(1, Number.parseInt(id, 10) || 1)
    const data = await provider.published(current, publicationQuery)
    return (
      heading('已发布的真实成果', 'A 组后端公开记录，和课程模拟数据分开统计。') +
      form('published', input('term', '成果关键词', publicationQuery, 'maxlength="200"') + primary('搜索')) +
      (data.total
        ? `<p>共 ${Number(data.total)} 条 · 第 ${current} 页</p>` +
          data.items
            .map(
              (w) =>
                `<article class="result-card"><h2>${esc(w.title)}</h2><p>${label(w.type)} · ${label(w.year, '年份未知')} · ${label(w.source)}</p><p>${label(w.doi, '无 DOI')}</p></article>`,
            )
            .join('') +
          (current > 1 ? link('published/' + (current - 1), '上一页') : '') +
          (data.total > current * 10 ? link('published/' + (current + 1), '下一页') : '')
        : empty(publicationQuery ? '没有匹配的真实成果。' : '后端当前没有已发布的真实成果。'))
    )
  }
  if (name === 'scholar') {
    const p = await provider.portal(id)
    if (real && !directory) {
      const approved =
        session && (await provider.listClaims()).some((c) => c.scholarId === id && c.status === 'APPROVED')
      return (
        heading('门户 ' + id, p.field) +
        `<article class="card"><h2>门户简介</h2><p>${label(p.bio)}</p>
        ${approved ? link('maintain/' + enc(id), '维护门户') : config.readOnly ? '' : link('claim/' + enc(id), '申请认领')}</article>`
      )
    }
    const profile = accounts && await accounts.member('portal/'+enc(id))
    if (profile?.claimed) Object.assign(p,{claimed:true,bio:profile.bio,field:profile.field})
    const canEdit = accounts ? profile.canEdit : session && (mock || (p.claimed &&
      (await provider.listClaims()).some((c) => c.scholarId === id && c.status === 'APPROVED')))
    return (
      heading(p.name, [p.institution, p.field].filter(Boolean).join(' · ')) +
      `<div class="two-columns"><article><h2>已展示 ${p.rows.length} / ${p.total} 条公开成果</h2>${p.sections ? p.sections.map((s) => `<section class="work-section"><h3>${s.label} · ${Number(s.total)}</h3>${s.items.map(card).join('')}${s.total > s.items.length ? `<button data-action="more" data-id="${esc(id)}" data-context="${esc(s.context)}" data-version="${esc(s.version)}" data-category="${s.category}" data-page="1" data-total="${Number(s.total)}">加载更多${s.label}</button>` : ''}</section>`).join('') : p.rows.map(card).join('') || empty('暂无成果')}</article>
      <aside class="card"><h2>学者简介</h2><p>${label(p.bio)}</p><details><summary>学者编号</summary>${esc(id)}</details>${p.claimed ? '<p>已认领</p>' : config.readOnly && !accounts ? '' : link('claim/' + enc(id), '申请认领')}
      ${canEdit ? link('maintain/' + enc(id), '维护门户') : ''} ${link('collab', '合作探索')}</aside></div>`
    )
  }
  if (name === 'login') return loginView()
  if (!session) {
    returnTo = route()
    return heading('请先登录', '登录后会返回当前操作。') + link('login', '去登录')
  }
  if (name === 'claim') {
    const p = await provider.getScholar(id)
    if (!p) return empty('学者不存在。')
    return form(
      'claim',
      heading(
        '认领 ' + p.name + ' 的门户',
        demo ? '限合成演示。请勿填写个人敏感信息。' : '请填写已核验的私有证明编号。',
      ) +
        (mock
          ? area('relation', '关系说明（至少 8 个字）')
          : real
            ? input('evidence', '已核验的证明编号', '', 'required maxlength="64" autocomplete="off"')
            : demo
              ? input('evidence', '模拟证明编号', 'demo-proof', 'readonly')
              : '<label>上传私有证明（PDF、JPEG、PNG，不超过 10 MiB）<input type="file" name="proof" accept="application/pdf,image/jpeg,image/png"></label><p>也可以直接填写已核验的证明编号。文件将提交给平台审核。</p>' +
                input('evidence', '证明编号', '', 'maxlength="64" autocomplete="off"')) +
        primary('提交申请'),
    )
  }
  if (name === 'claims') {
    const rows = await provider.listClaims()
    return (
      heading('我的认领申请') +
      (rows
        .map(
          (
            c,
          ) => `<article class="card"><h2>${esc(c.id)} · ${esc(c.status)}</h2><p>${label(c.reason, '等待审核')}</p>
      ${link('scholar/' + enc(c.scholarId), '查看门户')} ${c.status === 'APPROVED' ? link('maintain/' + enc(c.scholarId), '维护门户') : ''}</article>`,
        )
        .join('') || empty('暂无申请，请从学者门户发起认领。'))
    )
  }
  if (name === 'maintain') {
    const p = await provider.portal(id)
    if (!mock && !(await provider.listClaims()).some((c) => c.scholarId === id && c.status === 'APPROVED'))
      return empty('当前账号尚未获得维护授权。')
    return form(
      'maintain',
      heading('维护 ' + p.name + ' 的门户') +
        area('bio', '个人简介', p.bio) +
        input('field', '研究领域', p.field, 'maxlength="300"') +
        `<div class="form-actions">${action('discard', '放弃修改')}${primary('保存修改')}</div>`,
      `data-version="${Number(p.version)}"`,
    )
  }
  if (name === 'feedback') {
    const w = await provider.getWork(id)
    return form(
      'feedback',
      heading('提交成果纠错') +
        input('title', '建议标题', w.title) +
        area('message', '修改理由') +
        primary('提交纠错'),
      `data-version="${Number(w.version)}"`,
    )
  }
  if (name !== 'admin' || !authenticated()) return empty('页面不存在或当前账号无权访问。')
  const find = form('lookup', input('number', '按编号查询') + primary('查询'))
  if (id === 'review') {
    const rows = await provider.listReviewClaims(lookup.review)
    return (
      heading('认领审核') +
      (demo ? '' : find) +
      (rows
        .map((c) =>
          form(
            'decision',
            `<h2>${esc(c.id)} · ${esc(c.status)}</h2><p>${link('scholar/' + enc(c.scholarId), '查看目标学者')}</p>` +
              (c.status === 'PENDING'
                ? area('reason', '审核理由', mock ? c.reason : '') +
                  `<button name="decision" value="REJECTED">驳回</button><button class="primary" name="decision" value="APPROVED">通过</button>`
                : label(c.reason)),
            `data-id="${esc(c.id)}" data-version="${Number(c.version)}"`,
          ),
        )
        .join('') || empty('暂无申请记录。'))
    )
  }
  if (id === 'tasks') {
    const rows = await provider.listTasks(lookup.tasks)
    const snapshot = config.sandbox ? await provider.snapshot() : null
    return (
      heading('采集任务', '创建后刷新查看进度。') +
      (demo ? '' : find) +
      form('task', input('source', '清单编号', demo ? 'demo' : '') + primary('创建采集任务')) +
      action('reload', '刷新状态') +
      (snapshot?.ready
        ? `<article class="card"><h2>本次发布结果</h2><p>独立库检索 ${Number(snapshot.total)} 条 · 类型统计合计 ${Number(snapshot.count)} 条</p><p>${esc(snapshot.titles.join('、'))}</p><small>快照 ${esc(snapshot.version)} · 不影响团队数据</small></article>`
        : '') +
      rows
        .map(
          (
            t,
          ) => `<article class="card"><h2>${esc(t.status)} · 已处理 ${Number(t.processed)} 条</h2><p>${esc(t.id)}</p>
      <div data-id="${esc(t.id)}" data-version="${Number(t.version)}">${real ? realTaskControls(t) : ['PENDING', 'RUNNING'].includes(t.status) ? action('stop', '停止') : ['FAILED', 'RETRY_WAIT'].includes(t.status) ? action('retry', '重试') : t.status === 'STOPPED' ? action('resume', '恢复') : ''}</div></article>`,
        )
        .join('')
    )
  }
  return empty('页面不存在。')
}
function realTaskControls(t) {
  if (['DRAFT', 'QUEUED', 'RETRY_WAIT'].includes(t.status)) return action('start', '启动')
  if (t.status === 'RUNNING') return action('stop', '停止')
  if (['STOPPED', 'PARTIAL_SUCCESS'].includes(t.status)) return action('resume', '恢复')
  if (t.published)
    return `<p>已发布 · 真实 ${Number(t.published.real_public_count)} 条 · 模拟 ${Number(t.published.simulated_count)} 条</p>`
  return ''
}
const lookup = {}
const failure = (e) =>
  `<div class="notice error" role="alert">${esc(e.message)} ${e.stale ? action('refresh-release','重新加载') : action('reload', '重试')} ${config.readOnly ? '' : link('login', '登录')}</div>`
async function showRelated(node, w) {
  let html
  try {
    const matches = relatedWorks(w, await provider.relatedCandidates())
    html = `<section class="card related"><h2>相关成果与推荐依据</h2>
      <p>从当前公开范围前 100 条中，按标题共同词的数量排序，最多展示 3 条。共同词仅供探索。</p>
      ${matches.map((r) => `<article><a href="#work/${enc(r.id)}">${esc(r.title)}</a><p>共同词 · ${esc(r.matches.join('、'))}</p></article>`).join('') || empty('当前候选中没有匹配的标题词。')}</section>`
  } catch (error) {
    html = error.stale ? failure(error) : empty('暂时无法读取相关成果，仍可查看当前详情。')
  }
  // A newer route replaces the entire shell, including this placeholder.
  if (node.isConnected) node.innerHTML = html
}
async function render() {
  const token = gate.next()
  const url = route()
  shell('<p role="status">加载中…</p>')
  let body
  try {
    body = await page(...url.split('/').map(decodeURIComponent))
  } catch (e) {
    if (e.status === 401 && gate.isCurrent(token) && route() === url) {
      session = null
      returnTo = url
    }
    body = failure(e)
  }
  if (!gate.isCurrent(token) || route() !== url) return
  shell(body.html ?? body)
  if (body.work) void showRelated(app.querySelector('[data-related]'), body.work)
  if (info) {
    message(info)
    info = ''
  }
  document.querySelector('main').focus({ preventScroll: true })
  window.scrollTo(0, 0)
}
async function submit(f, button) {
  const v = Object.fromEntries(new FormData(f))
  const id = decodeURIComponent(route().split('/')[1] || '')
  const version = Number(f.dataset.version)
  if (accounts && f.dataset.form.startsWith('account-')) {
    const op=f.dataset.form.slice(8)
    if (op==='register') {
      if (v.password!==v.confirm) throw Error('两次密码不一致')
      delete v.confirm
    }
    if (op==='admin/review') v.decision=button.value
    if (op==='claim') {
      if (v.proof.size>2097152) throw Error('图片不能超过 2 MiB')
      message('正在检查证明材料，请稍候…')
    }
    const r=await accounts.member(op,v)
    if (r.user) session=r.user
    if (op==='nickname') session=(await accounts.member('session')).user
    if (op==='register'||op==='login') {
      const dest=returnTo || 'me'
      returnTo=''
      return go(dest)
    }
    info=op==='claim'?'已提交，等待管理员审核。':op==='save'?'已收藏，可在个人中心查看。':'操作成功。'
    if (op==='save') {message(info);info='';return}
    if (op.startsWith('admin/tasks/')) {
      info=''
      await refreshTasks()
      return message(r.accepted?'操作已受理，请刷新进度查看结果。':'该任务已经结束，请查看结果。')
    }
    if (op.startsWith('admin/')) return render()
    return go(op.startsWith('portal/')?'scholar/'+enc(id):'me')
  }
  switch (f.dataset.form) {
    case 'portal-id':
      if (!v.portal.trim()) throw Error('请输入门户编号')
      return go((button?.value === 'claim' ? 'claim/' : 'scholar/') + enc(v.portal.trim()))
    case 'path': {
      const result = document.querySelector('#path-result')
      const steps = coauthorPath(graphData, v.start, v.end)
      for (const line of document.querySelectorAll('.graph line')) {
        const { a, b } = line.dataset
        line.classList.toggle(
          'chosen',
          steps.some((s) => (s.a === a && s.b === b) || (s.a === b && s.b === a)),
        )
      }
      for (const node of document.querySelectorAll('.graph [data-node]')) {
        node.classList.toggle(
          'chosen',
          steps.some((s) => [s.a, s.b].includes(node.dataset.node)),
        )
      }
      const byId = new Map(graphData.nodes.map((n) => [n.id, n.name]))
      const personLink = (id) => `<a href="#scholar/${enc(id)}">${esc(byId.get(id))}（${esc(id)}）</a>`
      result.innerHTML =
        v.start === v.end
          ? '请选择不同的学者。'
          : !steps.length
            ? '本页未找到有成果佐证的路径。'
            : `<p>最短路径 · ${steps.length} 步</p><ol>${steps.map((s) => `<li>${personLink(s.a)} → ${personLink(s.b)} <div>${s.workIds.map((wid, i) => link('work/' + enc(wid), '查看依据 ' + (i + 1))).join('')}</div></li>`).join('')}</ol>`
      return
    }
    case 'jump': {
      const target = Number(v.page)
      if (!Number.isSafeInteger(target) || target < 1 || target > Number(f.elements.page.max))
        throw Error('请输入有效页码。')
      query.page = target
      return render()
    }
    case 'published':
      publicationQuery = v.term.trim()
      return go('published/1')
    case 'search':
      if ([...v.keyword.normalize('NFKC')].length > 200) throw Error('关键词最多 200 个字符。')
      context = ''
      query = {
        ...normalizeQuery(v),
        sort: v.sort || 'relevance',
        field: v.field || '',
        institution: v.institution || '',
      }
      if (directory) people = v.object === 'scholars'
      if (accounts && session && query.keyword && !people)
        await accounts.member('search',{term:query.keyword}).catch(()=>{})
      return go(v.object)
    case 'login':
      session = await provider.login(v)
      if (!session) throw Error('未能建立会话。')
      go(returnTo || 'home')
      returnTo = ''
      return
    case 'claim': {
      if (mock) {
        const check = validateClaim(v)
        if (!check.ok) throw Error(check.message)
      }
      if (!demo) {
        if (v.proof?.name) {
          message('正在上传私有证明…')
          const meta = await provider.upload(v.proof)
          v.evidence = meta.evidence_id
          f.elements.proof.value = ''
          f.elements.evidence.value = v.evidence
          if (!meta.valid) {
            message('材料已登记，请稍后再次点击提交，系统将复查校验结果。')
            return
          }
        }
        if (!v.evidence.trim()) throw Error('请选择文件或填写已核验的证明编号。')
      }
      await provider.createClaim({ ...v, scholarId: id })
      return go('claims')
    }
    case 'maintain':
      await provider.updateProfile(id, { ...v, version })
      info = '已保存门户信息。'
      return go('scholar/' + enc(id))
    case 'feedback': {
      const r = await provider.submitFeedback({ ...v, version, id })
      info = '纠错已提交，编号 ' + (r.request_id || r.id)
      return go('work/' + enc(id))
    }
    case 'lookup':
      lookup[id] = v.number.trim()
      break
    case 'decision':
      if (!['APPROVED', 'REJECTED'].includes(button?.value)) throw Error('请选择审核决定。')
      await provider.decideClaim(f.dataset.id, { ...v, decision: button.value, version })
      info = '审核结果已保存。'
      break
    case 'task': {
      const t = await provider.createTask(v.source)
      if (!demo) lookup.tasks = t.id
      info = '任务已创建。'
      break
    }
  }
  return render()
}
async function click(b) {
  const k = b.dataset.action
  if (accounts && k==='again') {
    query={...normalizeQuery({keyword:b.dataset.term}),sort:'relevance'}
    people=false
    return go('works')
  }
  if (k === 'refresh-release') return location.reload()
  if (k === 'more') {
    const { id, category, context, version, total } = b.dataset
    const next = Number(b.dataset.page) + 1
    const rows = await provider.portalPage(id, category, next, context, version)
    if (!b.isConnected) return
    b.insertAdjacentHTML('beforebegin', rows.map(card).join(''))
    b.dataset.page = String(next)
    const article = b.closest('article')
    const count = article.querySelectorAll('.result-card').length
    const heading = article.querySelector('h2')
    heading.textContent = heading.textContent.replace(/^已展示 [0-9]+/, '已展示 ' + count)
    if (!rows.length || b.parentElement.querySelectorAll('.result-card').length >= Number(total)) b.remove()
    return
  }
  if (k === 'logout') {
    if (accounts) await accounts.member('logout',{})
    else await provider.logout()
    session = null
    returnTo = ''
    lookup.tasks = lookup.review = ''
    return go('home')
  }
  if (k === 'discard') return go('scholar/' + route().split('/')[1])
  if (k === 'clear-query') {
    query = { ...normalizeQuery({ keyword: query.keyword }), sort: 'relevance' }
    context = ''
  }
  if (k === 'toggle-fault') fault = !fault
  if (k === 'page-next') query.page++
  if (k === 'page-prev') query.page = Math.max(1, query.page - 1)
  if (['start', 'stop', 'retry', 'resume'].includes(k)) {
    const { id, version } = b.parentElement.dataset
    await provider.updateTask(id, k, Number(version))
  }
  return render()
}
async function run(fn, btn) {
  if (submitting) return
  submitting = true
  if (btn) btn.disabled = true
  try {
    await fn()
  } catch (e) {
    if (e.status === 401 && route() !== 'login' && route() !== 'register' && !btn?.closest('[data-form=account-password]')) {
      session = null
      returnTo = route()
      info = '请重新登录。'
      go('login')
      return
    }
    message(e.message, true)
    document.querySelector('#notice')?.scrollIntoView()
  } finally {
    submitting = false
    if (btn) btn.disabled = false
  }
}
app.addEventListener('change', (event) => {
  if (!event.target.closest('[data-form=path]')) return
  document.querySelector('#path-result').replaceChildren()
  document.querySelectorAll('.graph .chosen').forEach((node) => node.classList.remove('chosen'))
})
app.addEventListener('submit', (e) => {
  e.preventDefault()
  run(() => submit(e.target, e.submitter), e.submitter)
})
async function refreshTasks() {
  const list = document.getElementById('task-list')
  if (list && accounts) list.innerHTML = accounts.collection(await accounts.member('admin/tasks'))
}
app.addEventListener('click', (e) => {
  if (e.target.dataset.action==='refresh-tasks') return run(refreshTasks, e.target)
  const b = e.target.closest('[data-action]')
  if (b) run(() => click(b), b)
})
document.querySelector('.skip-link').onclick = (e) => {
  e.preventDefault()
  document.querySelector('main')?.focus()
}
try {
  session = accounts ? (await accounts.member('session')).user : await provider.current()
} catch (e) {
  info = e.message
}
window.addEventListener('hashchange', render)
render()
