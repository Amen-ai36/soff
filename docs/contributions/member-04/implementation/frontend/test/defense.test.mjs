import test from 'node:test'
import assert from 'node:assert/strict'
import { createRealProvider } from '../src/real.js'
import * as domain from '../src/domain.js'

function client(t, reply) {
  t.mock.method(globalThis, 'fetch', async (url, options) =>
    Response.json(reply(new URL(url, 'http://localhost'), options)),
  )
  return createRealProvider({ base: '/api/v1', scope: 'openalex-sample' })
}

test('real search passes filters and excludes mixed scope', async (t) => {
  const api = client(t, ({ searchParams: p }) => {
    assert.equal(p.get('type'), 'paper')
    assert.equal(p.get('year_from'), '1976')
    assert.equal(p.get('year_to'), '1976')
    assert.equal(p.get('simulated'), 'false')
    return { items: [{ is_simulated: true }] }
  })
  await assert.rejects(api.searchWorks({ type: '论文', year: '1976', page: 1, pageSize: 5 }), /模拟/)
})

test('real responses map portal and checkpoint fields', async (t) => {
  const api = client(t, ({ pathname }) =>
    pathname.endsWith('claims')
      ? { items: [{ id: 'c', portal_id: 'p', status: 'APPROVED' }] }
      : { items: [{ id: 't', status: 'QUEUED', checkpoint: 31 }] },
  )
  assert.equal((await api.listClaims())[0].scholarId, 'p')
  assert.equal((await api.listTasks())[0].processed, 31)
})

test('evidence-based shortest path separates names and ignores unsupported edges', () => {
  const graph = {
    nodes: ['1', '2', '3', '4'].map((id) => ({ id, name: '同名' })),
    edges: [
      { a: '1', b: '2', workIds: ['w1', 'w1'] },
      { a: '3', b: '2', workIds: ['w2'] },
      { a: '1', b: '3', workIds: [] },
      { a: '4', b: '1', workIds: [null] },
    ],
  }
  assert.deepEqual(domain.coauthorPath(graph, '1', '3'), [
    { a: '1', b: '2', workIds: ['w1'] },
    { a: '2', b: '3', workIds: ['w2'] },
  ])
  assert.deepEqual(domain.coauthorPath(graph, '1', '4'), [])
  assert.deepEqual(domain.coauthorPath(graph, '1', '1'), [])
})

test('recommendations explain overlap and exclude self, duplicates and generic words', () => {
  const seed = { id: 'a', title: 'Protein measurement with the reagent' }
  const candidate = { id: 'b', title: 'PROTEIN, protein analysis' }
  const rows = [
    seed,
    candidate,
    candidate,
    { id: 'c', title: 'with THE' },
    { id: 'd', title: 'Protein measurement' },
  ]
  assert.deepEqual(
    domain.relatedWorks(seed, rows).map((r) => [r.id, r.matches]),
    [
      ['d', ['protein', 'measurement']],
      ['b', ['protein']],
    ],
  )
})
