// Prefer the indexed catalog when configured. Keep explicit access to the OpenAlex batch.
const local = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const requested = new URLSearchParams(location.search).get('dataset')
const response = await fetch('/api/v1/catalog', { cache: 'no-store' })
if (!response.ok) throw Error('无法读取已发布数据集')
const { dblp } = await response.json()
export const config = {
  mode: 'real',
  base: '/api/v1',
  scope: dblp && requested !== 'openalex' ? 'dblp-real' : 'openalex-sample',
  directory: dblp && requested !== 'openalex',
  switchDataset: dblp,
  readOnly: !local,
}
