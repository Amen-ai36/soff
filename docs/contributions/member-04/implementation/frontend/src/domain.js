export function normalizeQuery(input = {}) {
  return {
    keyword: String(input.keyword ?? '').trim(),
    type: input.type || '全部',
    year: input.year || '全部',
    page: Math.max(1, Number.parseInt(input.page, 10) || 1),
    pageSize: Math.min(20, Math.max(1, Number.parseInt(input.pageSize, 10) || 5)),
  }
}

export function filterWorks(rows, query) {
  const normalized = normalizeQuery(query)
  const keyword = normalized.keyword.toLocaleLowerCase()
  return rows.filter((row) => {
    const searchable = `${row.title} ${row.abstract ?? ''} ${row.field ?? ''}`.toLocaleLowerCase()
    const keywordMatch = keyword.length === 0 || searchable.includes(keyword)
    const typeMatch = normalized.type === '全部' || row.type === normalized.type
    const yearMatch = normalized.year === '全部' || String(row.year ?? '') === String(normalized.year)
    return keywordMatch && typeMatch && yearMatch && row.public !== false
  })
}

export function paginate(rows, page, pageSize) {
  const normalizedPage = Math.max(1, Number.parseInt(page, 10) || 1)
  const normalizedSize = Math.max(1, Number.parseInt(pageSize, 10) || 5)
  const start = (normalizedPage - 1) * normalizedSize
  return {
    rows: rows.slice(start, start + normalizedSize),
    total: rows.length,
    page: normalizedPage,
    pageSize: normalizedSize,
    totalPages: Math.max(1, Math.ceil(rows.length / normalizedSize)),
  }
}

export function createRequestGate() {
  let current = 0
  return {
    next() {
      current += 1
      return current
    },
    isCurrent(token) {
      return token === current
    },
  }
}

export function validateClaim(input = {}) {
  const relation = String(input.relation ?? '').trim()
  if (relation.length < 8) return { ok: false, field: 'relation', message: '请至少填写 8 个字说明申请关系。' }
  if (/[<>]/.test(relation)) return { ok: false, field: 'relation', message: '关系说明不能包含 HTML 标记。' }
  return { ok: true, value: { relation } }
}

export function publicScholarView(scholar) {
  if (!scholar) return null
  return {
    id: scholar.id,
    name: scholar.name,
    institution: scholar.institution ?? '未提供',
    field: scholar.field ?? '未知',
    bio: scholar.bio ?? '未提供',
    claimed: Boolean(scholar.claimed),
  }
}

export function publicClaimView(claim) {
  return {
    id: claim.id,
    scholarId: claim.scholarId,
    applicant: claim.applicant,
    relation: claim.relation,
    status: claim.status,
    submittedAt: claim.submittedAt,
    reason: claim.reason,
    simulated: Boolean(claim.simulated),
  }
}

export function collaborationEdges(rows) {
  const edges = new Map()
  for (const row of rows) {
    const authors = [...new Set((row.authors ?? []).filter(Boolean))].sort()
    for (let index = 0; index < authors.length; index += 1) {
      for (let next = index + 1; next < authors.length; next += 1) {
        const key = `${authors[index]}::${authors[next]}`
        const edge = edges.get(key) ?? { a: authors[index], b: authors[next], weight: 0, workIds: [] }
        edge.weight += 1
        edge.workIds.push(row.id)
        edges.set(key, edge)
      }
    }
  }
  return [...edges.values()]
}
