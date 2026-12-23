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
  const request = async (path, options = {}) => {
    const response = await fetch(config.base + path, {
      ...options,
      headers: { Accept: 'application/json', ...(options.headers || {}) },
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
    searchPeople: unsupported,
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
    getCollaborations: unsupported,
    portal: unsupported,
    portalPage: unsupported,
    published: unsupported,
    snapshot: unsupported,
    login: unsupported,
    logout: async () => undefined,
    upload: unsupported,
    createClaim: unsupported,
    listClaims: async () => [],
    listReviewClaims: async () => [],
    decideClaim: unsupported,
    updateProfile: unsupported,
    submitFeedback: unsupported,
    listTasks: async () => [],
    createTask: unsupported,
    updateTask: unsupported,
  }
}
