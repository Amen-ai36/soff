import test from 'node:test'
import assert from 'node:assert/strict'
import {
  collaborationEdges,
  createRequestGate,
  filterWorks,
  normalizeQuery,
  paginate,
  publicClaimView,
  publicScholarView,
  validateClaim,
} from '../src/domain.js'

test('normalizes empty and invalid query values', () => {
  assert.deepEqual(normalizeQuery({ keyword: '  graph  ', page: 0, pageSize: 100 }), {
    keyword: 'graph', type: '全部', year: '全部', page: 1, pageSize: 20,
  })
})

test('filters public works and keeps unknown year distinct', () => {
  const rows = [
    { id: 'a', title: 'Graph search', abstract: null, type: '论文', year: null, public: true },
    { id: 'b', title: 'Other', abstract: 'graph', type: '项目', year: 2026, public: true },
    { id: 'c', title: 'Graph private', abstract: null, type: '论文', year: 2026, public: false },
  ]
  assert.deepEqual(filterWorks(rows, { keyword: 'graph', type: '论文', year: '全部' }).map((row) => row.id), ['a'])
  assert.deepEqual(filterWorks(rows, { keyword: '', type: '全部', year: 2026 }).map((row) => row.id), ['b'])
})

test('paginates without creating a second total semantic', () => {
  const result = paginate([1, 2, 3], 2, 2)
  assert.deepEqual(result, { rows: [3], total: 3, page: 2, pageSize: 2, totalPages: 2 })
})

test('request gate rejects late responses', () => {
  const gate = createRequestGate()
  const first = gate.next()
  const second = gate.next()
  assert.equal(gate.isCurrent(first), false)
  assert.equal(gate.isCurrent(second), true)
})

test('claim validation preserves non-sensitive input only', () => {
  assert.equal(validateClaim({ relation: '太短' }).ok, false)
  assert.equal(validateClaim({ relation: '本人申请维护公开门户' }).ok, true)
  assert.equal(validateClaim({ relation: '<script>alert(1)</script>' }).ok, false)
})

test('public views omit private claim and scholar fields', () => {
  assert.deepEqual(publicScholarView({ id: 's1', name: '李明', institution: null, field: null, bio: null, email: 'private' }), {
    id: 's1', name: '李明', institution: '未提供', field: '未知', bio: '未提供', claimed: false,
  })
  assert.deepEqual(publicClaimView({ id: 'c1', scholarId: 's1', applicant: '模拟用户', relation: '说明', status: 'PENDING', submittedAt: 'now', reason: '待审', simulated: true, evidence: 'private' }), {
    id: 'c1', scholarId: 's1', applicant: '模拟用户', relation: '说明', status: 'PENDING', submittedAt: 'now', reason: '待审', simulated: true,
  })
})

test('collaboration edges deduplicate authors and exclude self loops', () => {
  assert.deepEqual(collaborationEdges([
    { id: 'w1', authors: ['a', 'a', 'b'] },
    { id: 'w2', authors: ['b', 'a'] },
    { id: 'w3', authors: ['c'] },
  ]), [{ a: 'a', b: 'b', weight: 2, workIds: ['w1', 'w2'] }])
})
