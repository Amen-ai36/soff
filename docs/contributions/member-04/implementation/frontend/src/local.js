import { createMockProvider, scholars, works } from './data.js'
import { filterWorks, paginate, collaborationEdges } from './domain.js'
export function createLocalProvider() {
  const api = createMockProvider()
  const filtered = (rows, q) =>
    rows.filter(
      (r) =>
        (!q.institution || r.institution?.includes(q.institution)) &&
        (!q.field || r.field?.includes(q.field)),
    )
  return {
    ...api,
    async searchWorks(q, fault) {
      if (fault) await api.searchWorks(q, fault)
      const rows = filtered(filterWorks(works, q), q)
      if (q.sort !== 'relevance')
        rows.sort(
          (a, b) =>
            (a.year == null) - (b.year == null) ||
            (q.sort === 'year_desc' ? b.year - a.year : a.year - b.year),
        )
      return { ...paginate(rows, q.page, q.pageSize), version: '本地样例' }
    },
    async searchPeople(q) {
      return {
        ...paginate(filtered(await api.searchScholars(q.keyword), q), q.page, q.pageSize),
        version: '本地样例',
      }
    },
    current: async () => null,
    login: async (v) => ({ displayName: v.displayName.trim() || '模拟用户', role: v.role }),
    logout: async () => {},
    async portal(id) {
      const person = await api.getScholar(id)
      if (!person) throw Error('未找到学者。')
      const rows = await api.listScholarWorks(id)
      return { ...person, rows, total: rows.length }
    },
    async updateProfile(id, input) {
      const p = scholars.find((s) => s.id === id)
      if (!p) throw Error('学者不存在')
      Object.assign(p, { bio: input.bio, field: input.field })
      return { saved: true }
    },
    async getStats() {
      const rows = works.filter((w) => w.public)
      const group = (k) =>
        [...new Set(rows.map((w) => w[k]))]
          .map((v) => ({ label: v || '未知', count: rows.filter((w) => w[k] === v).length }))
          .sort((a, b) => b.count - a.count)
      return {
        total: rows.length,
        version: '本地样例',
        types: group('type'),
        institutions: group('institution'),
        fields: group('field'),
      }
    },
    async getCollaborations() {
      return {
        version: '本地样例',
        nodes: scholars,
        edges: collaborationEdges(works.filter((w) => w.public)),
      }
    },
  }
}
