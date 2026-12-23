const types = { paper: '论文', patent: '专利', project: '项目', award: '获奖' }

function work(row) {
  return {
    id: row.work_id,
    title: row.title,
    type: types[row.type] || row.type,
    year: row.year,
    authors: [],
    institution: '',
    field: '',
    version: row.source_version,
    source: row.source_id,
    updatedAt: row.publication_date,
    abstract: row.doi ? 'DOI ' + row.doi : '',
    simulated: row.is_simulated,
  }
}

export function createRealProvider(config) {
  let token = ''
  const request = async (path, options = {}) => {
    const response = await fetch(config.base + path, {
      ...options,
      headers: { Accept: 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}), ...(options.headers || {}) },
    })
    const payload = await response.json().catch(() => null)
    if (!response.ok) throw Error(payload?.message || `后端请求失败（${response.status}）`)
    return payload
  }
  const scope = encodeURIComponent(config.scope)
  const list = async (query = {}) => {
    const params = new URLSearchParams({ scope: config.scope, simulated: 'false', ...query })
    return request('/works?' + params)
  }
  const unsupported = () => { throw Error('该页面功能尚未接入当前真实后端接口') }
  return {
    current: async () => null,
    institutions: () => ({}),
    searchWorks: async (query) => {
      const result = await list({ q: query.keyword || '', page: query.page, page_size: query.pageSize, sort: query.sort })
      return { rows: result.items.map(work), total: result.total, page: result.page, pageSize: result.page_size, version: scope, context: '' }
    },
    searchPeople: async () => ({ rows: [], total: 0, page: 1, pageSize: 20, version: scope, context: '' }),
    getWork: async (id) => work(await request('/works/' + encodeURIComponent(id) + '?scope=' + scope + '&simulated=false')),
    getScholar: unsupported,
    getStats: async () => {
      const result = await request('/statistics?scope=' + scope + '&simulated=false')
      return {
        total: result.total,
        types: Object.entries(result.by_type).map(([id, count]) => ({ label: types[id] || id, count })),
        institutions: [],
        fields: [],
        version: scope,
        updatedAt: '',
        rule: '当前已发布真实公开成果快照',
      }
    },
    getCollaborations: async () => ({ version: 'empty', next: '', nodes: [], edges: [] }),
    portal: async (id) => {
      const p = await request('/portals/' + encodeURIComponent(id))
      return { id, name: id, bio: p.biography, field: p.interests.join('、'), claimed: true, version: p.version, rows: [], sections: [], total: 0 }
    },
    portalPage: async () => [],
    published: unsupported,
    snapshot: unsupported,
    login: async (input) => {
      const result = await request('/sessions', { method: 'POST', body: JSON.stringify({ account_id: input.username, password: input.password }), headers: { 'Content-Type': 'application/json' } })
      token = result.token
      return { displayName: input.username, role: 'user' }
    },
    logout: async () => { if (token) await request('/sessions/logout', { method: 'POST' }); token = '' },
    upload: unsupported,
    createClaim: async ({ scholarId, evidence }) => request('/claims', { method: 'POST', body: JSON.stringify({ portal_id: scholarId, evidence_ref: evidence, statement: '本人申请公开门户' }), headers: { 'Content-Type': 'application/json' } }),
    listClaims: async () => (await request('/me/claims')).items,
    listReviewClaims: async (id) => id ? [await request('/claims/' + encodeURIComponent(id))] : [],
    decideClaim: async (id, input) => request('/admin/claims/' + encodeURIComponent(id) + '/reviews', { method: 'POST', body: JSON.stringify({ decision: input.decision, reason: input.reason }), headers: { 'Content-Type': 'application/json' } }),
    updateProfile: async (id, input) => request('/portals/' + encodeURIComponent(id) + '/profile', { method: 'POST', body: JSON.stringify({ biography: input.bio, interests: input.field.split(/[,，、]/).filter(Boolean), expected_version: input.version }), headers: { 'Content-Type': 'application/json' } }),
    submitFeedback: unsupported,
    listTasks: async (id) => {
      const path = id ? '/admin/collection-tasks/' + encodeURIComponent(id) : '/admin/collection-tasks?limit=100'
      const result = await request(path)
      return id ? [result] : result.items
    },
    createTask: async (source) => request('/admin/collection-tasks', { method: 'POST', body: JSON.stringify({ manifest_id: source, idempotency_key: crypto.randomUUID() }), headers: { 'Content-Type': 'application/json' } }),
    updateTask: async (id, action) => request('/admin/collection-tasks/' + encodeURIComponent(id) + '/' + action, { method: 'POST' }),
  }
}
