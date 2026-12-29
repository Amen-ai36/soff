// Prefer the indexed catalog when configured. Keep explicit access to the OpenAlex batch.
const local = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const requested = new URLSearchParams(location.search).get('dataset')
async function catalog() {
  const app = document.querySelector('#app')
  while (true) {
    app.innerHTML = '<main class="container main-content" id="main"><p role="status">正在读取已发布数据集…</p></main>'
    try {
      const response = await fetch('/api/v1/catalog', {
        cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(12000),
      })
      if (!response.ok) throw Error('无法读取已发布数据集')
      const data = await response.json()
      if (typeof data?.dblp !== 'boolean') throw Error('数据集配置无效')
      return { ...data, members: response.headers.get('X-Soff-Members') === '1' && location.protocol === 'https:' }
    } catch {
      app.innerHTML = '<main class="container main-content" id="main"><div class="notice error" role="alert">暂时无法读取已发布数据集，请检查网络后重试。 <button type="button" id="retry-catalog">重试</button></div></main>'
      const button = app.querySelector('#retry-catalog')
      await new Promise(resolve => button.addEventListener('click', resolve, { once: true }))
    }
  }
}
const { dblp, members } = await catalog()
export const config = {
  mode: 'real',
  members: members && dblp && requested !== 'openalex',
  base: '/api/v1',
  scope: dblp && requested !== 'openalex' ? 'dblp-real' : 'openalex-sample',
  directory: dblp && requested !== 'openalex',
  switchDataset: dblp,
  readOnly: !local,
}
