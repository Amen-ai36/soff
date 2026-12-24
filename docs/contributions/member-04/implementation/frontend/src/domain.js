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

export function coauthorPath(data, start, end) {
  const graph = new Map(data.nodes.map(({ id }) => [id, new Map()]))
  if (!graph.has(start) || !graph.has(end) || start === end) return []
  for (const { a, b, workIds } of data.edges) {
    if (!graph.has(a) || !graph.has(b) || a === b) continue
    for (const id of workIds ?? []) {
      if (typeof id !== 'string' || !id.trim()) continue
      const evidence = graph.get(a).get(b) ?? new Set()
      evidence.add(id)
      graph.get(a).set(b, evidence)
      graph.get(b).set(a, evidence)
    }
  }
  const queue = [start],
    previous = new Map([[start, null]])
  for (const a of queue) {
    for (const b of graph.get(a).keys()) {
      if (previous.has(b)) continue
      previous.set(b, a)
      if (b === end) {
        const path = []
        for (let node = end; node !== start; node = previous.get(node)) {
          const parent = previous.get(node)
          path.push({ a: parent, b: node, workIds: [...graph.get(parent).get(node)] })
        }
        return path.reverse()
      }
      queue.push(b)
    }
  }
  return []
}

const ignored = new Set(
  'about after also among analysis and based being between from into method methods of on study that their these this through using with without'.split(
    ' ',
  ),
)
function terms(title) {
  return new Set(
    (
      String(title ?? '')
        .normalize('NFKC')
        .toLowerCase()
        .match(/[a-z]{4,}|[一-龥]{2,}/g) ?? []
    ).filter((word) => !ignored.has(word)),
  )
}

export function relatedWorks(seed, candidates) {
  const words = terms(seed.title)
  const seen = new Set([seed.id])
  const related = []
  for (const row of candidates) {
    if (!row.id || seen.has(row.id) || row.simulated || row.public === false) continue
    seen.add(row.id)
    const other = terms(row.title)
    const matches = [...words].filter((word) => other.has(word))
    if (matches.length) related.push({ ...row, matches })
  }
  return related.sort((a, b) => b.matches.length - a.matches.length || a.id.localeCompare(b.id)).slice(0, 3)
}
