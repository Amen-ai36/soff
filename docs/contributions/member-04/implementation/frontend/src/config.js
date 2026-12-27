// Prefer the indexed catalog when configured. Keep explicit access to the OpenAlex batch.
const local = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const requested = new URLSearchParams(location.search).get('dataset')
async function catalog() {
  try {
    const response = await fetch('/api/v1/catalog', { cache: 'no-store' })
    if (!response.ok) throw Error('无法读取已发布数据集')
    const data = await response.json()
    if (typeof data.dblp !== 'boolean') throw Error('数据集配置无效')
    return data
  } catch (error) {
    document.querySelector('#app').textContent = '暂时无法读取已发布数据集，请稍后刷新页面。'
    throw error
  }
}
const { dblp } = await catalog()
export const config = {
  mode: 'real',
  base: '/api/v1',
  scope: dblp && requested !== 'openalex' ? 'dblp-real' : 'openalex-sample',
  directory: dblp && requested !== 'openalex',
  switchDataset: dblp,
  readOnly: !local,
}
