const types = { paper: '论文', patent: '专利', project: '项目', award: '获奖' }
const enc = encodeURIComponent
const key = () => crypto.randomUUID()
function checkPath(id) {
  if (!id || id === '.' || id === '..' || /[/\\]/.test(id)) throw Error('资源编号无效')
  return enc(id)
}
export function createClient(base, send = fetch) {
  if (base !== '/api/v1') throw Error('接口地址必须为同源 /api/v1')
  const pending = new Map()
  let csrf = ''
  async function request(path, method, body) {
    const headers = { Accept: 'application/json' }
    if (method !== 'GET') {
      if (!csrf) await get('/auth/session')
      headers['X-CSRF-Token'] = csrf
      if (body && !(body instanceof FormData)) {
        headers['Content-Type'] = 'application/json'
        body = JSON.stringify(body)
      }
    }
    let res
    try {
      res = await send(base + path, {
        method,
        body,
        headers,
        credentials: 'same-origin',
        redirect: 'error',
        cache: 'no-store',
        signal: AbortSignal.timeout(12000),
      })
    } catch {
      throw Error('连接超时或网络不可用，请检查连接后重试。')
    }
    if (res.status === 204) {
      csrf = ''
      return
    }
    const data = await res.json().catch(() => null)
    if (!res.ok) {
      if ([401, 403].includes(res.status)) csrf = ''
      const messages = {
        401: '登录信息无效或已过期，请重新登录。',
        403: '没有权限，或会话需要刷新。',
        404: '未找到资源或接口尚未开放。',
        409: '数据已变化或申请重复，请刷新后核对。',
        429: '请求较多，请稍后重试。',
      }
      throw Object.assign(
        Error(
          messages[res.status] || (res.status === 400 && data?.message) || '服务暂不可用，请稍后重试。',
        ),
        { status: res.status },
      )
    }
    if (!data) throw Error('接口返回格式异常。')
    if (path === '/auth/session') csrf = data.csrf_token
    return data
  }
  function get(path) {
    if (!pending.has(path))
      pending.set(
        path,
        request(path, 'GET').finally(() => pending.delete(path)),
      )
    return pending.get(path)
  }
  return { get, post: (path, body) => request(path, 'POST', body), request }
}

let institutions = {}
const orgNames = (ids) => ids.map((k) => institutions[k] || k).join('、')
function work(row) {
  return {
    id: row.work_id,
    title: row.title,
    type: types[row.type],
    year: row.year,
    authors: row.scholar_ids,
    institution: orgNames(row.institution_ids),
    field: row.field_ids.join('、'),
    version: row.version,
    source: row.sources.map((s) => s.source_id).join('、'),
    updatedAt: row.updated_at,
    abstract: row.doi && 'DOI ' + row.doi,
    simulated: row.simulation,
  }
}
function scholar(row) {
  return {
    id: row.scholar_id,
    name: row.name,
    institution: orgNames(row.institution_ids),
    field: row.field_ids.join('、'),
  }
}
const session = (s) =>
  s.authenticated
    ? {
        displayName: s.account_id,
        role: s.roles.some((r) => r.toLowerCase() === 'admin') ? 'admin' : 'user',
      }
    : null
const claim = (c) => ({
  id: c.application_id,
  scholarId: c.scholar_id,
  status: c.status,
  version: c.version,
  submittedAt: c.submitted_at,
  reason: c.review_reason,
})
const task = (t) => ({
  id: t.task_id,
  status: t.state,
  processed: t.processed_count,
  version: t.version,
  source: t.data_version || t.task_id,
})

export function createHttpProvider(config) {
  const { get, post, request } = createClient(config.base)
  async function search(q, people) {
    const params = new URLSearchParams({
      page: q.page,
      page_size: q.pageSize,
      [people ? 'name' : 'q']: q.keyword,
    })
    if (!people) {
      params.set('sort', q.sort)
      if (q.type !== '全部')
        params.set(
          'type',
          Object.keys(types).find((k) => types[k] === q.type),
        )
      if (q.year !== '全部') {
        params.set('year_from', q.year)
        params.set('year_to', q.year)
      }
    }
    if (q.context) params.set('query_context', q.context)
    if (q.institution) params.set('institution_ids', q.institution)
    if (q.field) params.set('field_ids', q.field)
    const r = await get((people ? '/scholars?' : '/works?') + params)
    return {
      rows: r.items.map(people ? scholar : work),
      total: r.total,
      page: r.page,
      pageSize: r.page_size,
      version: r.data_version,
      context: r.query_context,
    }
  }
  return {
    searchWorks: (q) => search(q, false),
    searchPeople: (q) => search(q, true),
    getWork: async (id) => work(await get('/works/' + checkPath(id))),
    getScholar: async (id) => scholar(await get('/scholars/' + checkPath(id))),
    published: (page, q) => get('/demo/published?' + new URLSearchParams({ page, q })),
    snapshot: () => get('/demo/snapshot'),
    async portal(id) {
      const path = '/scholars/' + checkPath(id) + '/portal'
      const p = await get(path + '?page_size=5')
      const pages = Object.entries(types).map(([k]) => p[k])
      return {
        ...scholar(p.scholar),
        bio: p.biography,
        field: p.interests.join('、'),
        claimed: p.is_claimed,
        version: p.version,
        rows: pages.flatMap((r) => r.items.map(work)),
        sections: Object.keys(types).map((k) => ({
          category: k,
          label: types[k],
          items: p[k].items.map(work),
          total: p[k].total,
          page: p[k].page,
          size: p[k].page_size,
          context: p[k].query_context,
          version: p[k].data_version,
        })),
        total: pages.reduce((n, r) => n + r.total, 0),
      }
    },
    async portalPage(id, category, page, context, version) {
      const params = new URLSearchParams({ category, page, page_size: 5, query_context: context })
      const result = await get('/scholars/' + checkPath(id) + '/portal/works?' + params)
      if (result.data_version !== version) throw Error('数据已更新，请刷新门户。')
      return result.items.map(work)
    },
    async getStats() {
      const sets = await Promise.all(
        ['type', 'institution', 'field'].map((d) => get('/statistics/distributions?dimension=' + d)),
      )
      if (!sets.every((s) => s.data_version === sets[0].data_version))
        throw Error('数据已更新，请重新加载统计。')
      const groups = sets.map((s) =>
        s.groups.map((g) => ({ label: types[g.id] || institutions[g.id] || g.id, count: g.count })),
      )
      return {
        total: sets[0].denominator,
        types: groups[0],
        institutions: groups[1],
        fields: groups[2],
        version: sets[0].data_version,
        updatedAt: sets[0].updated_at,
        rule: sets[0].counting_rule,
      }
    },
    async getCollaborations(cursor = '') {
      const r = await get(
        '/statistics/cooperations?edge_limit=200' + (cursor ? '&cursor=' + enc(cursor) : ''),
      )
      return {
        version: r.data_version,
        next: r.next_cursor,
        nodes: r.nodes.map((n) => ({ id: n.scholar_id, name: n.name })),
        edges: r.edges.map((e) => ({
          a: e.source_scholar_id,
          b: e.target_scholar_id,
          weight: e.weight,
          workIds: e.supporting_work_ids,
        })),
      }
    },
    async current() {
      const s = session(await get('/auth/session'))
      if (config.sandbox) institutions = await get('/demo/institutions').catch(() => ({}))
      return s
    },
    institutions: () => institutions,
    login: async (input) =>
      session(await post('/auth/session', { username: input.username, password: input.password })),
    logout: () => request('/auth/session', 'DELETE'),
    async upload(file) {
      if (config.sandbox) throw Error('演示环境不接受真实文件。')
      if (
        !['application/pdf', 'image/jpeg', 'image/png'].includes(file?.type) ||
        !file.size ||
        file.size > 10 * 1024 * 1024
      )
        throw Error('请选择非空 PDF、JPEG 或 PNG，单份不超过 10 MiB。')
      const body = new FormData()
      body.append('file', file)
      body.append('request_key', key())
      const meta = await post('/private/evidence', body)
      if (!meta.evidence_id) throw Error('服务未返回材料编号。')
      return meta
    },
    async createClaim({ scholarId, evidence }) {
      if (!config.sandbox) {
        const meta = await get('/private/evidence/' + checkPath(evidence))
        if (meta.evidence_id !== evidence || meta.valid !== true)
          throw Error(
            meta.failure_reason ? '材料校验失败，请重新选择文件。' : '材料尚未通过校验，请稍后重试。',
          )
      }
      return claim(
        await post('/claims', { scholar_id: scholarId, evidence_refs: [evidence], request_key: key() }),
      )
    },
    async listClaims() {
      const rows = []
      for (let page = 1; ; page++) {
        const r = await get('/me/claims?page_size=100&page=' + page)
        if (r.page !== page || (!r.items.length && rows.length < r.total))
          throw Error('申请列表已变化，请刷新。')
        rows.push(...r.items.map(claim))
        if (rows.length >= r.total) return rows
      }
    },
    async listReviewClaims(id) {
      if (id) return [claim(await get('/claims/' + checkPath(id)))]
      return config.sandbox ? (await get('/demo/reviews')).items.map(claim) : []
    },
    decideClaim: (id, { decision, reason, version }) =>
      post('/admin/claims/' + checkPath(id) + '/reviews', {
        decision,
        reason,
        expected_version: version,
        request_key: key(),
      }),
    updateProfile: (id, { bio, field, version }) =>
      request('/me/portals/' + checkPath(id), 'PATCH', {
        biography: bio,
        interests: field
          .split(/[,，、]/)
          .map((s) => s.trim())
          .filter(Boolean),
        expected_version: version,
        request_key: key(),
      }),
    submitFeedback: ({ id, title, version, message }) =>
      post('/governance-requests', {
        work_id: id,
        proposed_changes: { title },
        reason: message,
        expected_version: version,
        request_key: key(),
      }),
    async listTasks(id) {
      if (id) return [task(await get('/admin/collection-tasks/' + checkPath(id)))]
      return config.sandbox ? (await get('/demo/tasks')).items.map(task) : []
    },
    createTask: async (source) =>
      task(
        await post('/admin/collection-tasks', {
          source_configuration_id: source,
          work_types: Object.keys(types),
          request_key: key(),
        }),
      ),
    updateTask: (id, action, version) =>
      action === 'resume'
        ? post('/admin/collection-tasks', {
            previous_task_id: id,
            source_configuration_id: 'demo',
            work_types: Object.keys(types),
            request_key: key(),
          })
        : post('/admin/collection-tasks/' + checkPath(id) + '/' + action + '-requests', {
            expected_version: version,
            request_key: key(),
          }),
  }
}
