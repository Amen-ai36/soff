import { createMockProvider, scholars, works } from './data.js'
import {
  collaborationEdges,
  createRequestGate,
  normalizeQuery,
  publicClaimView,
  publicScholarView,
  validateClaim,
} from './domain.js'

const app = document.querySelector('#app')
const provider = createMockProvider()
const gate = createRequestGate()
const state = {
  route: '',
  session: null,
  query: normalizeQuery({}),
  object: 'works',
  result: null,
  scholarResults: [],
  loading: false,
  error: '',
  fault: false,
  notice: '',
  claims: [],
  tasks: [],
  reviewId: '',
  draft: {},
}

const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (character) => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[character]))

const label = (value, fallback = '未提供') => value === null || value === undefined || value === '' ? fallback : esc(value)
const path = () => decodeURIComponent(location.hash.replace(/^#\/?/, '').split('?')[0] || 'home')
const go = (target) => {
  if (location.hash === `#${target}`) render()
  else location.hash = target
}

function header() {
  const admin = state.session?.role === 'admin'
  return `<header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="#home">学术成果分享平台</a>
      <nav aria-label="主导航" class="nav-links">
        <a href="#works">成果</a>
        <a href="#scholars">学者</a>
        <a href="#stats">统计</a>
        <a href="#collab">合作探索<span class="candidate">候选</span></a>
        ${state.session ? `<a href="#claims">我的认领</a>` : ''}
        ${admin ? '<a href="#admin/review">审核</a><a href="#admin/tasks">采集任务</a>' : ''}
      </nav>
      <div class="session-actions">
        ${state.session
          ? `<span class="session-name">${esc(state.session.displayName)} · ${state.session.role === 'admin' ? '管理员' : '登录用户'}</span><button class="button quiet" data-action="logout">退出</button>`
          : '<a class="button quiet" href="#login">登录</a>'}
      </div>
    </div>
  </header>
  <div class="simulation-banner" role="note">模拟模式：页面使用合成数据，写操作只在当前浏览器会话内生效，不连接真实后端。</div>`
}

function shell(content, title = '学术成果分享平台') {
  document.title = `${title} - 学术成果分享平台`
  app.innerHTML = `${header()}<main class="container main-content">${content}</main>`
}

function notice() {
  if (!state.notice) return ''
  return `<div class="notice success" role="status">${esc(state.notice)}</div>`
}

function errorNotice() {
  if (!state.error) return ''
  return `<div class="notice error" role="alert"><strong>本次操作未完成</strong><p>${esc(state.error)}</p><button class="button" data-action="clear-error">关闭</button></div>`
}

function homeView() {
  return `<section class="hero">
    <p class="eyebrow">公开学术成果发现</p>
    <h1>从关键词开始查找成果和学者</h1>
    <p class="lead">查看来源、更新时间、公开状态和可解释的统计口径。</p>
    <form class="search-form hero-search" data-form="search">
      <label for="home-keyword">关键词</label>
      <div class="search-row"><input id="home-keyword" name="keyword" placeholder="例如：知识增强检索" autocomplete="off" /><select name="object" aria-label="检索对象"><option value="works">成果</option><option value="scholars">学者</option></select><button class="button primary">开始检索</button></div>
    </form>
  </section>
  <section class="grid three-columns">
    <article class="card"><p class="eyebrow">公开成果</p><h2>10,240</h2><p class="muted">按公开成果 ID 去重，模拟统计。</p><a href="#stats">查看统计 →</a></article>
    <article class="card"><p class="eyebrow">检索状态</p><h2>可解释</h2><p class="muted">空结果、字段未知和依赖故障分别呈现。</p><a href="#works">打开成果检索 →</a></article>
    <article class="card"><p class="eyebrow">候选创新</p><h2>合作探索</h2><p class="muted">只使用公开模拟成果，附可读列表。</p><a href="#collab">查看候选 →</a></article>
  </section>`
}

function searchForm() {
  const q = state.query
  return `<form class="search-form" data-form="search">
    <div class="field"><label for="keyword">关键词</label><input id="keyword" name="keyword" value="${esc(q.keyword)}" placeholder="题名、摘要或领域" /></div>
    <div class="field"><label for="object">对象</label><select id="object" name="object"><option value="works" ${state.object === 'works' ? 'selected' : ''}>成果</option><option value="scholars" ${state.object === 'scholars' ? 'selected' : ''}>学者</option></select></div>
    <div class="field"><label for="type">成果类型</label><select id="type" name="type"><option>全部</option><option ${q.type === '论文' ? 'selected' : ''}>论文</option><option ${q.type === '项目' ? 'selected' : ''}>项目</option><option ${q.type === '专利' ? 'selected' : ''}>专利</option><option ${q.type === '获奖' ? 'selected' : ''}>获奖</option></select></div>
    <div class="field"><label for="year">年份</label><select id="year" name="year"><option>全部</option><option ${String(q.year) === '2026' ? 'selected' : ''}>2026</option><option ${String(q.year) === '2025' ? 'selected' : ''}>2025</option><option ${String(q.year) === '2024' ? 'selected' : ''}>2024</option><option ${String(q.year) === '2023' ? 'selected' : ''}>2023</option></select></div>
    <button class="button primary">查询</button>
  </form>`
}

function workCard(work) {
  return `<article class="result-card"><div class="result-heading"><h3><a href="#work/${encodeURIComponent(work.id)}">${esc(work.title)}</a></h3><span class="badge">${esc(work.type)}</span></div><p>${label(work.abstract)}</p><dl class="meta-list"><div><dt>年份</dt><dd>${label(work.year, '未知')}</dd></div><div><dt>机构</dt><dd>${label(work.institution, '未知')}</dd></div><div><dt>领域</dt><dd>${label(work.field, '未知')}</dd></div></dl><p class="muted small">来源：${label(work.source)} · 更新时间：${label(work.updatedAt)}</p></article>`
}

function scholarCard(scholar) {
  return `<article class="result-card"><div class="result-heading"><h3><a href="#scholar/${encodeURIComponent(scholar.id)}">${esc(scholar.name)}</a></h3><span class="badge">公开学者</span></div><dl class="meta-list"><div><dt>机构</dt><dd>${label(scholar.institution, '未知')}</dd></div><div><dt>领域</dt><dd>${label(scholar.field, '未知')}</dd></div></dl><p>${label(scholar.bio)}</p><p class="muted small">实体 ID：${esc(scholar.id)}。同名学者保持分开。</p></article>`
}

function resultsBody() {
  if (state.loading) return '<div class="empty-state" role="status">正在查询，请稍候…</div>'
  if (state.error) return errorNotice()
  if (state.object === 'scholars') {
    if (!state.scholarResults.length) return '<div class="empty-state"><h2>没有匹配学者</h2><p>请修改关键词后重新查询。</p><button class="button" data-action="clear-query">清空条件</button></div>'
    return `<div class="result-list">${state.scholarResults.map(scholarCard).join('')}</div>`
  }
  if (!state.result) return '<div class="empty-state"><h2>等待查询</h2><p>输入关键词或直接提交空条件查看公开模拟成果。</p></div>'
  if (!state.result.rows.length) return `<div class="empty-state"><h2>没有匹配成果</h2><p>当前条件没有公开成果。可以修改关键词或清除筛选。</p><button class="button" data-action="clear-query">清除筛选</button></div>`
  const pageCount = Math.max(1, Math.ceil(state.result.total / state.result.pageSize))
  return `<div class="result-list">${state.result.rows.map(workCard).join('')}</div><div class="result-footer"><span>共 ${state.result.total} 条 · 公开版本 ${esc(state.result.version)}</span><div class="pagination"><button class="button" data-action="page-prev" ${state.result.page <= 1 ? 'disabled' : ''}>上一页</button><span>第 ${state.result.page}/${pageCount} 页</span><button class="button" data-action="page-next" ${state.result.page >= pageCount ? 'disabled' : ''}>下一页</button></div></div>`
}

function worksView() {
  return `<section class="page-heading"><div><p class="eyebrow">P01 / P02</p><h1>成果与学者检索</h1><p class="muted">条件、总数、排序和公开版本会随结果一起显示。</p></div><button class="button" data-action="toggle-fault">${state.fault ? '关闭模拟故障' : '模拟依赖故障'}</button></section>${searchForm()}${notice()}${resultsBody()}`
}

async function workView(id) {
  const work = await provider.getWork(id)
  if (!work) return `<div class="empty-state"><h1>成果不可访问</h1><p>该公开对象不存在或已下线。</p><a class="button" href="#works">返回检索</a></div>`
  const authorRows = await Promise.all(work.authors.map((authorId) => provider.getScholar(authorId)))
  return `<section class="page-heading"><div><p class="eyebrow">P03 · 成果详情</p><h1>${esc(work.title)}</h1><p class="muted">公开模拟数据 · ${esc(work.id)}</p></div><span class="badge">${esc(work.type)}</span></section><div class="two-columns"><article class="card"><h2>公开元数据</h2><dl class="detail-list"><div><dt>发表年份</dt><dd>${label(work.year, '未知')}</dd></div><div><dt>机构</dt><dd>${label(work.institution, '未提供')}</dd></div><div><dt>领域</dt><dd>${label(work.field, '未知')}</dd></div><div><dt>来源</dt><dd>${label(work.source)}</dd></div><div><dt>更新时间</dt><dd>${label(work.updatedAt)}</dd></div></dl><h2>摘要</h2><p>${label(work.abstract)}</p><h2>作者与机构</h2>${authorRows.map((author) => author ? `<p><a href="#scholar/${encodeURIComponent(author.id)}">${esc(author.name)}</a> · ${label(author.institution, '未知')} · ${label(author.field, '未知')}</p>` : '').join('')}</article><aside class="card"><h2>可用操作</h2><a class="button block" href="#scholar/${encodeURIComponent(work.authors[0])}">查看作者门户</a><a class="button block" href="#feedback/${encodeURIComponent(work.id)}">提交来源反馈</a><p class="notice">来源外链使用模拟数据，页面不会自动跳转到未经校验地址。</p></aside></div>`
}

async function scholarView(id) {
  const scholar = publicScholarView(await provider.getScholar(id))
  if (!scholar) return `<div class="empty-state"><h1>学者门户不可访问</h1><a class="button" href="#scholars">返回学者检索</a></div>`
  const scholarWorks = await provider.listScholarWorks(id)
  const existing = state.claims.find((claim) => claim.scholarId === id && claim.status === 'PENDING')
  return `<section class="page-heading"><div><p class="eyebrow">P04 · 学者门户</p><h1>${esc(scholar.name)}</h1><p class="lead">${label(scholar.institution)} · ${label(scholar.field, '未知')}</p></div><span class="badge">${scholar.claimed ? '已有公开认领记录' : '公开浏览'}</span></section><div class="two-columns"><article class="card"><h2>研究方向与简介</h2><p>${label(scholar.bio)}</p><h2>公开成果（${scholarWorks.length}）</h2>${scholarWorks.length ? scholarWorks.map(workCard).join('') : '<p class="muted">暂无公开成果。</p>'}</article><aside class="card"><h2>门户操作</h2>${existing ? `<div class="notice">当前用户已有待审核申请 <a href="#claims">${esc(existing.id)}</a>。</div>` : `<button class="button primary block" data-action="claim" data-scholar="${esc(id)}">申请认领</button>`}<a class="button block" href="#collab">合作关系探索<span class="candidate">候选</span></a><p class="muted small">公开浏览不代表拥有该门户。证明材料和内部审核备注不会显示在公开页面。</p></aside></div>`
}

async function statsView() {
  const stats = await provider.getStats()
  return `<section class="page-heading"><div><p class="eyebrow">P05 · 公开统计</p><h1>公开统计</h1><p class="muted">统计快照 ${esc(stats.version)} · 更新时间 ${esc(stats.updatedAt)}</p></div></section><div class="grid four-columns">${[['公开成果', stats.total], ['学者门户', '1,286'], ['机构', '74'], ['领域未知', `${stats.unknownFieldCount} 条`]].map(([name, value]) => `<article class="card kpi"><p class="muted">${name}</p><strong>${esc(value)}</strong><span class="small">模拟公开集合</span></article>`).join('')}</div><div class="two-columns"><article class="card"><h2>成果类型</h2><table><caption class="visually-hidden">成果类型及占比</caption><thead><tr><th>类型</th><th>数量</th><th>占比</th></tr></thead><tbody>${stats.types.map((row) => `<tr><td>${esc(row.label)}</td><td>${row.count}</td><td>${row.share}%</td></tr>`).join('')}</tbody></table></article><article class="card"><h2>年度成果</h2><table><caption class="visually-hidden">年度成果数量</caption><thead><tr><th>年份</th><th>数量</th></tr></thead><tbody>${stats.years.map((row) => `<tr><td>${esc(row.label)}</td><td>${row.count}</td></tr>`).join('')}</tbody></table><p class="notice">真实 0、未知和未提供分别表达，图表不是唯一信息来源。</p></article></div><article class="card"><h2>机构排名</h2><table><thead><tr><th>机构</th><th>成果数</th></tr></thead><tbody>${stats.institutions.map((row) => `<tr><td>${esc(row.label)}</td><td>${row.count}</td></tr>`).join('')}</tbody></table></article>`
}

function loginView() {
  return `<section class="auth-card card"><p class="eyebrow">P06 · 模拟会话</p><h1>登录平台</h1><p>登录只建立模拟会话，不自动获得门户维护权。</p><form data-form="login"><div class="field"><label for="display-name">显示名称</label><input id="display-name" name="displayName" value="模拟用户" required /></div><div class="field"><label for="role">模拟角色</label><select id="role" name="role"><option value="user">普通登录用户</option><option value="admin">管理员</option></select></div><div class="form-actions"><a class="button" href="#home">返回</a><button class="button primary">登录</button></div></form></section>`
}

function claimView(id) {
  if (!state.session) return `<div class="empty-state"><h1>需要登录</h1><p>登录成功后会返回目标门户。登录不会直接授予维护权。</p><a class="button primary" href="#login">去登录</a></div>`
  const scholar = scholars.find((item) => item.id === id)
  if (!scholar) return '<div class="empty-state"><h1>认领目标不可访问</h1></div>'
  return `<section class="auth-card card"><p class="eyebrow">P07 · 认领申请</p><h1>申请认领 ${esc(scholar.name)} 的门户</h1><p class="notice">当前为模拟申请。不要填写真实证明材料、联系方式或密码。</p><form data-form="claim" data-scholar="${esc(id)}"><div class="field"><label for="relation">关系说明</label><textarea id="relation" name="relation" required placeholder="请说明你与该门户的关系，至少 8 个字。">${esc(state.draft.relation ?? '')}</textarea></div><label class="checkbox"><input type="checkbox" name="confirm" required /> 我确认本次内容仅用于模拟演示。</label><div class="form-actions"><a class="button" href="#scholar/${encodeURIComponent(id)}">取消</a><button class="button primary">提交模拟申请</button></div></form></section>`
}

async function claimsView() {
  const claims = await provider.listClaims()
  state.claims = claims.map(publicClaimView)
  return `<section class="page-heading"><div><p class="eyebrow">P08 · 我的认领</p><h1>我的认领申请</h1><p class="muted">仅显示当前模拟用户可见的申请。</p></div></section>${state.claims.length ? state.claims.map((claim) => `<article class="card claim-row"><div><h2>${esc(claim.id)}</h2><p>目标学者：${esc(scholars.find((item) => item.id === claim.scholarId)?.name ?? '未知')}</p><p class="muted">提交时间：${esc(claim.submittedAt)} · ${esc(claim.reason)}</p></div><span class="badge ${claim.status === 'APPROVED' ? 'success' : claim.status === 'REJECTED' ? 'danger' : ''}">${esc(claim.status)}</span></article>`).join('') : '<div class="empty-state"><h2>暂无申请</h2><p>从学者门户发起模拟认领。</p></div>'}`
}

function maintainView(id) {
  if (!state.session) return '<div class="empty-state"><h1>需要登录</h1><a class="button" href="#login">去登录</a></div>'
  return `<section class="page-heading"><div><p class="eyebrow">P09 · 门户维护</p><h1>维护公开门户</h1><p class="muted">当前模拟门户：${esc(id)} · 版本 v12</p></div><span class="badge">模拟授权</span></section><div class="two-columns"><form class="card" data-form="maintain" data-scholar="${esc(id)}"><h2>个人公开字段</h2><div class="field"><label for="bio">公开简介</label><textarea id="bio" name="bio">${esc(state.draft.bio ?? '研究方向、个人简介和公开联系方式……')}</textarea></div><div class="field"><label for="field">研究领域</label><input id="field" name="field" value="${esc(state.draft.field ?? '信息检索、知识图谱')}" /></div><div class="form-actions"><button class="button">放弃修改</button><button class="button primary">模拟保存</button></div></form><aside class="card"><h2>同步状态</h2><p>权威保存：模拟已保存</p><p>公开检索：待同步</p><div class="notice">当前版本 v12。保存冲突时应保留草稿并重新读取权威版本。</div></aside></div>`
}

function feedbackView(id) {
  return `<section class="auth-card card"><p class="eyebrow">P10 · 纠错与反馈</p><h1>提交公开内容反馈</h1><p>对象：${esc(id)}。私有联系方式和证明材料不会进入公开响应。</p><form data-form="feedback"><div class="field"><label for="feedback-type">问题类型</label><select id="feedback-type" name="type"><option>信息不完整</option><option>来源失效</option><option>重复成果</option><option>不当公开</option></select></div><div class="field"><label for="feedback-message">问题说明</label><textarea id="feedback-message" name="message" required></textarea></div><div class="form-actions"><a class="button" href="#home">取消</a><button class="button primary">提交模拟反馈</button></div></form></section>`
}

async function reviewView() {
  if (state.session?.role !== 'admin') return '<div class="empty-state"><h1>无权访问</h1><p>审核工作台只对模拟管理员显示。</p><a class="button" href="#home">返回首页</a></div>'
  const rows = await provider.listReviewClaims()
  const selected = rows.find((row) => row.id === state.reviewId) ?? rows[0]
  if (selected) state.reviewId = selected.id
  return `<section class="page-heading"><div><p class="eyebrow">P11 · 管理审核</p><h1>认领审核工作台</h1><p class="muted">模拟管理员不能审核自己的申请。决定保存和通知状态分开表达。</p></div></section><div class="review-layout"><aside class="card review-list"><h2>申请列表</h2>${rows.map((row) => `<button class="review-item ${row.id === selected?.id ? 'selected' : ''}" data-action="select-review" data-id="${esc(row.id)}"><strong>${esc(row.id)}</strong><span>${esc(row.status)}</span></button>`).join('')}</aside><article class="card review-detail">${selected ? `<div class="result-heading"><div><h2>${esc(selected.id)}</h2><p>申请人：${esc(selected.applicant)} · 目标：${esc(scholars.find((item) => item.id === selected.scholarId)?.name ?? '未知')}</p></div><span class="badge">${esc(selected.status)}</span></div><p>${esc(selected.relation)}</p><form data-form="decision" data-id="${esc(selected.id)}"><div class="field"><label for="decision-reason">公开审核理由</label><textarea id="decision-reason" name="reason" required>${esc(selected.reason ?? '')}</textarea></div><div class="form-actions"><button class="button" name="decision" value="REJECTED">模拟驳回</button><button class="button primary" name="decision" value="APPROVED">模拟通过</button></div></form>` : '<p>暂无待处理申请。</p>'}</article></div>`
}

async function tasksView() {
  if (state.session?.role !== 'admin') return '<div class="empty-state"><h1>无权访问</h1><a class="button" href="#home">返回首页</a></div>'
  state.tasks = await provider.listTasks()
  return `<section class="page-heading"><div><p class="eyebrow">P12 · 采集任务</p><h1>采集任务概览</h1><p class="muted">只展示模拟任务反馈，不重新定义数据管道业务状态。</p></div><button class="button primary" data-action="create-task">创建模拟任务</button></section><div class="grid three-columns">${state.tasks.map((task) => `<article class="card task-card"><div class="result-heading"><h2>${esc(task.source)}</h2><span class="badge">${esc(task.status)}</span></div><p>已处理：${task.processed} 条 · 公开水位 v${task.version}</p><div class="form-actions">${task.status === 'RUNNING' ? `<button class="button" data-action="task-stop" data-id="${esc(task.id)}">停止</button>` : `<button class="button" data-action="task-retry" data-id="${esc(task.id)}">重试</button>`}</div></article>`).join('')}</div>`
}

async function collabView() {
  const result = await provider.getCollaborations()
  const names = new Map(result.nodes.map((node) => [node.id, node.name]))
  const edges = collaborationEdges(works.filter((work) => work.public))
  return `<section class="page-heading"><div><p class="eyebrow">候选创新 · Innovation UI</p><h1>合作关系探索</h1><p class="muted">候选功能，只使用公开模拟成果。版本 ${esc(result.version)}。</p></div><span class="badge">候选</span></section><article class="card"><h2>可解释关系列表</h2><p>合作关系根据规范学者 ID 和共同公开成果生成，不从姓名推断，不包含私有材料。</p><table><thead><tr><th>学者 A</th><th>学者 B</th><th>支撑成果数</th></tr></thead><tbody>${edges.length ? edges.map((edge) => `<tr><td>${esc(names.get(edge.a) ?? edge.a)}</td><td>${esc(names.get(edge.b) ?? edge.b)}</td><td>${edge.weight}</td></tr>`).join('') : '<tr><td colspan="3">暂无公开支撑成果</td></tr>'}</tbody></table><div class="notice">图形化展示尚未纳入公共验收。此处提供文本表格替代。</div></article>`
}

async function render() {
  state.route = path()
  const route = state.route
  if (route === 'home') return shell(homeView(), '首页')
  if (route === 'works') return shell(worksView(), '成果检索')
  if (route === 'scholars') return shell(`<section class="page-heading"><div><p class="eyebrow">学者检索</p><h1>学者检索</h1><p class="muted">同名学者按实体 ID 分开显示。</p></div></section>${searchForm()}${resultsBody()}`, '学者检索')
  if (route.startsWith('work/')) return shell(await workView(route.slice(5)), '成果详情')
  if (route.startsWith('scholar/')) return shell(await scholarView(route.slice(8)), '学者门户')
  if (route === 'stats') return shell(await statsView(), '公开统计')
  if (route === 'login') return shell(loginView(), '登录')
  if (route.startsWith('claim/')) return shell(claimView(route.slice(6)), '认领申请')
  if (route === 'claims') return shell(await claimsView(), '我的认领')
  if (route.startsWith('maintain/')) return shell(maintainView(route.slice(9)), '门户维护')
  if (route.startsWith('feedback/')) return shell(feedbackView(route.slice(9)), '纠错反馈')
  if (route === 'admin/review') return shell(await reviewView(), '认领审核')
  if (route === 'admin/tasks') return shell(await tasksView(), '采集任务')
  if (route === 'collab') return shell(await collabView(), '合作探索')
  shell('<div class="empty-state"><h1>页面不存在</h1><a class="button" href="#home">返回首页</a></div>', '页面不存在')
}

async function search(form) {
  const formData = new FormData(form)
  state.object = formData.get('object') === 'scholars' ? 'scholars' : 'works'
  state.query = normalizeQuery({ keyword: formData.get('keyword'), type: formData.get('type'), year: formData.get('year'), page: 1 })
  state.loading = true
  state.error = ''
  const token = gate.next()
  render()
  try {
    if (state.object === 'scholars') {
      const rows = await provider.searchScholars(state.query.keyword)
      if (!gate.isCurrent(token)) return
      state.scholarResults = rows
      state.result = null
    } else {
      const result = await provider.searchWorks(state.query, state.fault ? 'DEPENDENCY_UNAVAILABLE' : undefined)
      if (!gate.isCurrent(token)) return
      state.result = result
      state.scholarResults = []
    }
  } catch (error) {
    if (gate.isCurrent(token)) state.error = error.code === 'DEPENDENCY_UNAVAILABLE' ? '公开检索依赖暂时不可用，请重试。' : error.message
  } finally {
    if (gate.isCurrent(token)) state.loading = false
    render()
  }
}

app.addEventListener('submit', async (event) => {
  event.preventDefault()
  const form = event.target
  if (form.dataset.form === 'search') {
    if (state.route === 'home') {
      const formData = new FormData(form)
      state.object = formData.get('object') === 'scholars' ? 'scholars' : 'works'
      go(state.object === 'works' ? 'works' : 'scholars')
      await search(form)
    } else await search(form)
  }
  if (form.dataset.form === 'login') {
    state.session = { displayName: String(new FormData(form).get('displayName')).trim() || '模拟用户', role: new FormData(form).get('role') === 'admin' ? 'admin' : 'user' }
    go('home')
  }
  if (form.dataset.form === 'claim') {
    const values = new FormData(form)
    const validation = validateClaim({ relation: values.get('relation') })
    if (!validation.ok) {
      state.error = validation.message
      state.draft.relation = values.get('relation')
      render()
      return
    }
    try {
      await provider.createClaim({ scholarId: form.dataset.scholar, relation: validation.value.relation })
      state.draft = {}
      go('claims')
    } catch (error) {
      state.error = error.code === 'DUPLICATE_CLAIM' ? `已有申请 ${error.claim.id}，不能重复创建。` : error.message
      render()
    }
  }
  if (form.dataset.form === 'maintain') {
    const values = new FormData(form)
    state.draft = { bio: values.get('bio'), field: values.get('field') }
    await provider.updateProfile(form.dataset.scholar, state.draft)
    state.notice = '模拟保存成功，公开检索显示为待同步。'
    render()
  }
  if (form.dataset.form === 'feedback') {
    const values = new FormData(form)
    await provider.submitFeedback({ type: values.get('type'), message: values.get('message') })
    state.notice = '模拟反馈已提交，可凭反馈编号查询处理状态。'
    go('home')
  }
  if (form.dataset.form === 'decision') {
    const values = new FormData(form)
    const decision = values.get('decision')
    try {
      await provider.decideClaim(form.dataset.id, { decision, reason: values.get('reason') })
      state.notice = '模拟审核决定已保存，通知状态单独处理。'
      render()
    } catch (error) {
      state.error = error.message
      render()
    }
  }
})

app.addEventListener('click', async (event) => {
  const target = event.target.closest('[data-action]')
  if (!target) return
  const action = target.dataset.action
  if (action === 'logout') { state.session = null; go('home') }
  if (action === 'clear-error') { state.error = ''; render() }
  if (action === 'clear-query') { state.query = normalizeQuery({}); state.result = null; state.scholarResults = []; render() }
  if (action === 'toggle-fault') { state.fault = !state.fault; render() }
  if (action === 'claim') go(`claim/${encodeURIComponent(target.dataset.scholar)}`)
  if (action === 'page-prev' || action === 'page-next') {
    const delta = action === 'page-prev' ? -1 : 1
    state.query.page = Math.max(1, state.query.page + delta)
    const form = document.querySelector('[data-form="search"]')
    if (form) await search(form)
  }
  if (action === 'select-review') { state.reviewId = target.dataset.id; render() }
  if (action === 'create-task') { await provider.createTask('课程模拟数据'); state.notice = '模拟任务已创建。'; render() }
  if (action === 'task-stop' || action === 'task-retry') { await provider.updateTask(target.dataset.id, action === 'task-retry' ? 'retry' : 'stop'); state.notice = '模拟任务状态已更新。'; render() }
})

window.addEventListener('hashchange', render)
render()
