import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createHttpProvider } from '../src/http.js'

const mode = { base: '/api/v1', sandbox: false }
test('multipart evidence carries CSRF, status checked before claim', async (t) => {
  let valid = false,
    created = 0
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    if (path.endsWith('auth/session')) return Response.json({ csrf_token: 'current' })
    if (path.endsWith('private/evidence')) {
      assert.equal(options.headers['X-CSRF-Token'], 'current')
      assert(options.body instanceof FormData)
      assert(options.body.get('request_key'))
      assert.equal(options.body.get('file').name, 'sample.pdf')
      assert.equal(options.headers['Content-Type'], undefined)
      return Response.json({ valid: false, evidence_id: 'file1' }, { status: 202 })
    }
    if (path.endsWith('/file1')) return Response.json({ valid, evidence_id: 'file1' })
    assert(path.endsWith('/claims'))
    assert.deepEqual(JSON.parse(options.body).evidence_refs, ['file1'])
    created++
    return Response.json({ application_id: 'claim' })
  })
  const api = createHttpProvider(mode)
  const ref = await api.upload(new File(['%PDF-1.4'], 'sample.pdf', { type: 'application/pdf' }))
  const input = { scholarId: 's1', evidence: ref.evidence_id }
  await assert.rejects(api.createClaim(input), /校验/)
  assert.equal(created, 0)
  valid = true
  await api.createClaim(input)
  assert.equal(created, 1)
})
test('invalid evidence and demo uploads never leave browser', async (t) => {
  const send = t.mock.method(globalThis, 'fetch', () => {
    throw Error('unexpected')
  })
  const api = createHttpProvider(mode)
  for (const file of [
    new File(['a'], 'a.txt', { type: 'text/plain' }),
    new File([], 'b.png', { type: 'image/png' }),
    new File([new Uint8Array(10485761)], 'big.jpg', { type: 'image/jpeg' }),
  ]) {
    await assert.rejects(api.upload(file), /10 MiB/)
  }
  await assert.rejects(
    createHttpProvider({ ...mode, sandbox: true }).upload(
      new File(['x'], 'x.pdf', { type: 'application/pdf' }),
    ),
    /演示/,
  )
  assert.equal(send.mock.calls.length, 0)
})
test('portal uses lazy pages bound to the original context', async (t) => {
  t.mock.method(globalThis, 'fetch', async (path) => {
    const u = new URL(path, 'https://localhost')
    assert.equal(u.searchParams.get('query_context'), 'v#1')
    assert.equal(u.searchParams.get('category'), 'paper')
    assert.equal(u.searchParams.get('page'), '2')
    return Response.json({
      items: [],
      total: 12,
      page: 2,
      page_size: 5,
      data_version: 'v2',
      query_context: 'v#1',
    })
  })
  await assert.rejects(createHttpProvider(mode).portalPage('id', 'paper', 2, 'v#1', 'v1'), /更新/)
})
test('my claims beyond the first 100 are reachable', async (t) => {
  t.mock.method(globalThis, 'fetch', async (path) => {
    const p = Number(new URL(path, 'https://localhost').searchParams.get('page') || 1)
    return Response.json({
      page: p,
      total: 101,
      page_size: 100,
      items: Array.from({ length: p === 1 ? 100 : 1 }, (_, i) => ({
        application_id: String((p - 1) * 100 + i),
      })),
    })
  })
  const all = await createHttpProvider(mode).listClaims()
  assert.equal(all[100].id, '100')
})
