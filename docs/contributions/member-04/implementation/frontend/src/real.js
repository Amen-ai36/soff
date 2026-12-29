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
export function courseFields(row) {
  const fields = {
    paper: [['DOI','doi']],
    patent: [['专利局','patent_office'],['公开号','publication_number']],
    project: [['资助方','funder'],['项目编号','funder_award_id']],
    award: [['公告编号','notice_id'],['奖项类别','category'],['奖项编号','award_no']],
  }[row.type]
  if (!Array.isArray(fields)) throw Error('不支持的成果类型')
  return fields.map(([title,key])=>[title,row[key] ?? '未提供'])
}
function work(row) {
  if (row.is_simulated !== false) throw Error('真实范围返回模拟或未标记成果，已停止展示。')
  return {
    id: row.work_id,
    title: row.title,
    type: types[row.type] || row.type,
    year: row.year,
    authors: [...new Set((row.authors || []).map((a) => a.scholar_id).filter(Boolean))],
    signatures: (row.authors || []).map((a) => ({ id: a.scholar_id, name: a.name })),
    institution: (row.organization_ids || []).join('、'),
    field: (row.field_ids || []).join('、'),
    version: row.data_version || row.source_version,
    source: row.source_id,
    updatedAt: row.publication_date,
    attributes: Object.hasOwn(types,row.type) ? courseFields(row) : [],
    license: row.license_ref,
    abstract: row.doi ? 'DOI ' + row.doi : '',
    simulated: row.is_simulated,
  }
}

export function createRealProvider(config) {
  let token = ''
  let release = config.course ? config.scope : ''
  const stale = () => Object.assign(Error('数据版本已变化，请重新加载当前页面。'), { status:409, stale:true })
  if (!['/api/v1', '/sample-api'].includes(config.base)) throw Error('请使用同源接口')
  // Only concurrent public reads on this provider may share a response.
  const pending = new Map()
  const request = (path, options = {}) => {
    if (!config.readOnly || options.method || token) return send(path, options)
    const key = JSON.stringify([release, path])
    if (!pending.has(key)) {
      pending.set(key, send(path, options).finally(() => pending.delete(key)))
    }
    return pending.get(key)
  }
  const send = async (path, options) => {
    if (config.readOnly && options.method) throw Error('公开样本只读')
    const dbRead = (config.directory || config.course) && !options.method && /^\/(works|statistics|scholars)(?:[/?]|$)/.test(path)
    const reference = dbRead && /^(?:\/works[/?]|\/statistics\?)/.test(path)
    if (reference && release) path += (path.includes('?')?'&':'?')+'data_version='+encodeURIComponent(release)
    const response = await (config.courseFetch || fetch)(config.base + path, {
      ...options,
      redirect: 'error',
      cache: 'no-store',
      signal: AbortSignal.timeout(12000),
      headers: {
        Accept: 'application/json',
        ...(token ? { Authorization: 'Bearer ' + token } : {}),
        ...(options.headers || {}),
      },
    }).catch(error => {
      if (!config.readOnly) throw error
      if (error.name === 'TimeoutError') throw Error('请求超时，请稍后重试。')
      throw Error('网络连接中断，请检查网络后重试。')
    })
    const payload = await response.json().catch(() => null)
    if (!response.ok) {
      if (dbRead && response.status === 409) throw stale()
      if (response.status === 401) token = ''
      throw Object.assign(Error(payload?.message || `后端请求失败（${response.status}）`), {
        status: response.status,
      })
    }
    if (config.readOnly && !payload) throw Error('未收到完整数据，请重试。')
    if (dbRead) {
      const version = payload?.data_version
      if (version) {
        if (typeof version !== 'string' || (release && version !== release)) throw stale()
        release=version
      } else if (config.course || !/^\/(works|scholars)\/[^/?]+(?:\?|$)/.test(path)) {
        throw Error('当前发布版本缺失，请稍后重试。')
      }
    }
    return payload
  }
  const scope = encodeURIComponent(config.scope)
  const list = async (query = {}) => {
    const params = new URLSearchParams({ scope: config.scope, simulated: 'false', ...query })
    return request('/works?' + params)
  }
  const scholar = (row) => ({
    id: row.scholar_id,
    name: row.name,
    institution: row.institution_ids.join('、'),
    field: row.field_ids.join('、'),
  })
  const portalWork = (row) => work({
    ...row,
    source_id: row.sources[0].source_id,
    is_simulated: row.simulation,
    publication_date: row.year,
  })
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
        version: result.data_version || scope,
        context: '',
      }
    },
    async searchPeople(query) {
      const params = new URLSearchParams({
        name: query.keyword || '', page: query.page, page_size: query.pageSize,
      })
      if (query.context) params.set('query_context', query.context)
      const r = await request('/scholars?' + params)
      return { rows: r.items.map(scholar), total: r.total, page: r.page, pageSize: r.page_size,
        version: r.data_version, context: r.query_context }
    },
    relatedCandidates: async () =>
      (await list({ page: 1, page_size: 100, sort: 'relevance' })).items.map(work),
    getWork: async (id) =>
      work(await request('/works/' + segment(id) + '?scope=' + scope + '&simulated=false')),
    getScholar: async (id) => {
      segment(id)
      return config.directory ? scholar(await request('/scholars/' + segment(id))) : { id, name: id }
    },
    getStats: async () => {
      const result = await request('/statistics?scope=' + scope + '&simulated=false')
      return {
        total: result.total,
        types: Object.entries(result.by_type).map(([id, count]) => ({ label: types[id] || id, count })),
        institutions: (result.organizations || []).map(([label, count]) => ({ label, count })),
        fields: (result.fields || []).map(([label, count]) => ({ label, count })),
        version: result.data_version || scope,
        updatedAt: result.updated_at || '',
        rule: '当前已发布真实公开成果快照',
      }
    },
    getCollaborations: async (cursor = '') => {
      const params = new URLSearchParams({ edge_limit: 30, scope: config.scope })
      if (cursor) params.set('cursor', cursor)
      const r = await request('/statistics/cooperations?' + params)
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
    portal: async (id) => {
      if (config.directory) {
        const p = await request('/scholars/' + segment(id) + '/portal?page_size=5')
        const sections = Object.entries(types).map(([category, label]) => ({
          category, label, items: p[category].items.map(portalWork), total: p[category].total,
          context: p[category].query_context, version: p[category].data_version,
        }))
        return {
          ...scholar(p.scholar), bio: p.biography, field: p.interests.join('、'),
          claimed: p.is_claimed, version: p.version, sections,
          rows: sections.flatMap((section) => section.items),
          total: sections.reduce((total, section) => total + section.total, 0),
        }
      }
      const p = await request('/portals/' + segment(id))
      return {
        id,
        name: id,
        bio: p.biography,
        field: p.interests.join('、'),
        claimed: p.is_claimed,
        version: p.version,
        rows: [],
        sections: [],
        total: 0,
      }
    },
    async portalPage(id, category, page, context, version) {
      const params = new URLSearchParams({ category, page, page_size: 5, query_context: context })
      const r = await request('/scholars/' + segment(id) + '/portal/works?' + params)
      if (r.data_version !== version) throw Error('数据已更新，请刷新门户。')
      return r.items.map(portalWork)
    },
    published: unsupported,
    snapshot: unsupported,
    login: async (input) => {
      const result = await request('/sessions', {
        method: 'POST',
        body: JSON.stringify({ account_id: input.username, password: input.password }),
        headers: { 'Content-Type': 'application/json' },
      })
      token = result.token
      return { displayName: input.username, role: result.role }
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
    listReviewClaims: async (id) => id
      ? [claim(await request('/claims/' + segment(id)))]
      : (await request('/admin/claims')).items.map(claim),
    decideClaim: async (id, input) =>
      request('/admin/claims/' + segment(id) + '/reviews', {
        method: 'POST',
        body: JSON.stringify({ decision: input.decision, reason: input.reason, expected_version: input.version }),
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
