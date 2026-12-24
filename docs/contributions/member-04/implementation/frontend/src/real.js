const types = { paper: '论文', patent: '专利', project: '项目', award: '获奖' }

function segment(id) {
  if (!id || id === '.' || id === '..' || /[\\/]/.test(id)) throw Error('编号格式无效')
  return encodeURIComponent(id)
}
const claim = (row) => ({
  id: row.id,
  scholarId: row.portal_id,
  status: row.status,
  version: row.version,
  reason: row.reason,
})
const task = (row) => ({
  id: row.id,
  status: row.status,
  version: row.version,
  processed: row.checkpoint,
  published: row.published,
})
function work(row) {
  if (row.is_simulated !== false) throw Error('真实范围返回模拟或未标记成果，已停止展示。')
  return {
    id: row.work_id,
    title: row.title,
    type: types[row.type] || row.type,
    year: row.year,
    authors: [],
    institution: (row.organization_ids || []).join('、'),
    field: (row.field_ids || []).join('、'),
    version: row.source_version,
    source: row.source_id,
    updatedAt: row.publication_date,
    abstract: row.doi ? 'DOI ' + row.doi : '',
    simulated: row.is_simulated,
  }
}

export function createRealProvider(config) {
  let token = ''
  if (!['/api/v1', '/sample-api'].includes(config.base)) throw Error('请使用同源接口')
  const request = async (path, options = {}) => {
    if (config.readOnly && options.method) throw Error('公开样本只读')
    const response = await fetch(config.base + path, {
      ...options,
      redirect: 'error',
      cache: 'no-store',
      signal: AbortSignal.timeout(12000),
      headers: {
        Accept: 'application/json',
        ...(token ? { Authorization: 'Bearer ' + token } : {}),
        ...(options.headers || {}),
      },
    })
    const payload = await response.json().catch(() => null)
    if (!response.ok) {
      if (response.status === 401) token = ''
      throw Object.assign(Error(payload?.message || `后端请求失败（${response.status}）`), {
        status: response.status,
      })
    }
    return payload
  }
  const scope = encodeURIComponent(config.scope)
  const list = async (query = {}) => {
    const params = new URLSearchParams({ scope: config.scope, simulated: 'false', ...query })
    return request('/works?' + params)
  }
  const unsupported = () => {
    throw Error('该页面功能尚未接入当前真实后端接口')
  }
  return {
    current: async () => null,
    institutions: () => ({}),
    searchWorks: async (query) => {
      const params = {
        q: query.keyword || '',
        page: query.page,
        page_size: query.pageSize,
        sort: query.sort || 'relevance',
      }
      if (query.type && query.type !== '全部') {
        params.type = Object.keys(types).find((key) => types[key] === query.type)
        if (!params.type) throw Error('成果类型无效')
      }
      if (query.year && query.year !== '全部') params.year_from = params.year_to = query.year
      const result = await list(params)
      return {
        rows: result.items.map(work),
        total: result.total,
        page: result.page,
        pageSize: result.page_size,
        version: scope,
        context: '',
      }
    },
    searchPeople: unsupported,
    relatedCandidates: async () =>
      (await list({ page: 1, page_size: 100, sort: 'relevance' })).items.map(work),
    getWork: async (id) =>
      work(await request('/works/' + segment(id) + '?scope=' + scope + '&simulated=false')),
    getScholar: async (id) => {
      segment(id)
      return { id, name: id }
    },
    getStats: async () => {
      const result = await request('/statistics?scope=' + scope + '&simulated=false')
      return {
        total: result.total,
        types: Object.entries(result.by_type).map(([id, count]) => ({ label: types[id] || id, count })),
        institutions: (result.organizations || []).map(([label, count]) => ({ label, count })),
        fields: (result.fields || []).map(([label, count]) => ({ label, count })),
        version: scope,
        updatedAt: '',
        rule: '当前已发布真实公开成果快照',
      }
    },
    getCollaborations: async () => {
      const r = await request('/statistics/cooperations')
      return {
        version: r.data_version,
        next: '',
        nodes: r.nodes.map((n) => ({ id: n.scholar_id, name: n.name })),
        edges: r.edges.map((e) => ({
          a: e.source_scholar_id,
          b: e.target_scholar_id,
          weight: e.weight,
          workIds: e.supporting_work_ids,
        })),
      }
    },
    portal: async (id) => {
      const p = await request('/portals/' + segment(id))
      return {
        id,
        name: id,
        bio: p.biography,
        field: p.interests.join('、'),
        claimed: null,
        version: p.version,
        rows: [],
        sections: [],
        total: 0,
      }
    },
    portalPage: async () => [],
    published: unsupported,
    snapshot: unsupported,
    login: async (input) => {
      const result = await request('/sessions', {
        method: 'POST',
        body: JSON.stringify({ account_id: input.username, password: input.password }),
        headers: { 'Content-Type': 'application/json' },
      })
      token = result.token
      // The A login endpoint only returns a token. Confirm administrative access server-side.
      let role = 'user'
      try {
        const tasks = await request('/admin/collection-tasks?limit=1')
        if (Array.isArray(tasks.items)) role = 'admin'
      } catch (e) {
        if (e.status === 401) throw e
      }
      return { displayName: input.username, role }
    },
    logout: async () => {
      if (token) await request('/sessions/logout', { method: 'POST' })
      token = ''
    },
    upload: unsupported,
    createClaim: async ({ scholarId, evidence }) =>
      request('/claims', {
        method: 'POST',
        body: JSON.stringify({ portal_id: scholarId, evidence_ref: evidence, statement: '本人申请公开门户' }),
        headers: { 'Content-Type': 'application/json' },
      }),
    listClaims: async () => (await request('/me/claims')).items.map(claim),
    listReviewClaims: async (id) => (id ? [claim(await request('/claims/' + segment(id)))] : []),
    decideClaim: async (id, input) =>
      request('/admin/claims/' + segment(id) + '/reviews', {
        method: 'POST',
        body: JSON.stringify({ decision: input.decision, reason: input.reason }),
        headers: { 'Content-Type': 'application/json' },
      }),
    updateProfile: async (id, input) =>
      request('/portals/' + segment(id) + '/profile', {
        method: 'POST',
        body: JSON.stringify({
          biography: input.bio,
          interests: input.field.split(/[,，、]/).filter(Boolean),
          expected_version: input.version,
        }),
        headers: { 'Content-Type': 'application/json' },
      }),
    submitFeedback: unsupported,
    listTasks: async (id) => {
      const path = id ? '/admin/collection-tasks/' + segment(id) : '/admin/collection-tasks?limit=100'
      const result = await request(path)
      return (id ? [result] : result.items).map(task)
    },
    createTask: async (source) =>
      request('/admin/collection-tasks', {
        method: 'POST',
        body: JSON.stringify({ manifest_id: source, idempotency_key: crypto.randomUUID() }),
        headers: { 'Content-Type': 'application/json' },
      }),
    updateTask: async (id, action) =>
      request('/admin/collection-tasks/' + segment(id) + '/' + action, { method: 'POST' }),
  }
}
