import {createRealProvider} from './real.js'
import {esc, select, input, results, heading} from './views.js'

const frozen = new URLSearchParams(location.search).get('dataset')==='frozen'
const batch = 'soff-scale-1m-v1'
const freeze = 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec'
const counts = {paper:1000000,patent:8,project:25,award:36}
const main = document.querySelector('#main')
const kinds = {
  paper:['论文','论文','DBLP','标题或 DOI'],
  patent:['专利','专利','EPO','标题或公开号'],
  project:['科研项目','项目','NSF','标题或项目编号'],
  award:['获奖成果','获奖','Nobel Prize','标题或公告编号'],
}
const fmt = n => Number(n).toLocaleString('zh-CN')
const defaults = () => ({keyword:'',year:'',page:1,pageSize:5,sort:'relevance'})
const queries = new Map()
let provider, stats, serial = 0, current
if (location.hash.startsWith('#open/')) {
  sessionStorage.setItem('entry',location.hash.slice(6))
  history.replaceState(null,'','#all')
}
function courseFetch(path, options={}) {
  return fetch(path,{...options,headers:{...options.headers,'X-Course':sessionStorage.getItem('entry') || ''},
    cache:'no-store',redirect:'error',credentials:'omit'})
}
async function connect() {
  const r = await courseFetch('/api/v1/catalog',{signal:AbortSignal.timeout(10000)})
  if (!r.ok) throw Error('连接已关闭，请重新打开四类成果入口。')
  const {metadata:m} = await r.json()
  if (frozen) {
    if (m?.scope!==batch || m.freeze!==freeze || Object.keys(counts).some(k=>counts[k]!==m.counts?.[k]))
      throw Error('冻结清单或分类计数不匹配，已停止展示。')
    document.querySelector('.simulation-banner').textContent='A 组 · 团队冻结版 · 仅限课程内部使用 · 禁止转发'
  } else if (!m || !/^site-real-[a-f0-9]{16}$/.test(m.scope)) throw Error('当前服务尚未启用课程真实目录。')
  if (stats && stats.version!==m.scope) throw Error('数据版本已变化，请重新载入。')
  const api = createRealProvider({base:'/api/v1',readOnly:true,scope:m.scope,course:true,courseFetch})
  const data = await api.getStats()
  if (Object.values(kinds).some(([,type])=>!data.types.some(x=>x.label===type && x.count>0)) ||
      Object.entries(kinds).some(([key,[,type]])=>data.types.find(x=>x.label===type).count!==m.counts[key]) ||
      data.types.reduce((n,x)=>n+x.count,0)!==data.total) throw Error('目录与统计不一致，请重新载入。')
  if (frozen && (data.total!==1000069 || data.types.length!==4)) throw Error('冻结版总量不一致。')
  stats=data
  provider=api
}
function tabs(key) {
  return '<div class="types">'+Object.entries(kinds).map(([k,[name,type,source]])=>
    '<a href="#'+k+'" '+(key===k?'aria-current="page"':'')+'><small>'+source+'</small><strong>'+name+
    '</strong><span>'+fmt(stats.types.find(x=>x.label===type).count)+' 条</span></a>').join('')+'</div>'
}
function filters(q,hint) {
  return '<form id="search">'+input('keyword','关键词',q.keyword,'maxlength="200" placeholder="'+hint+'"')+
    input('year','年份',q.year,'inputmode="numeric" placeholder="不限" pattern="[1-9][0-9]{3}"')+
    select('sort','排序方式',{relevance:'相关性',year_desc:'年份从新到旧',year_asc:'年份从旧到新'},q.sort)+
    '<button class="primary">搜索</button><button type="button" data-action="reset">清除</button></form>'
}
function detail(w,key) {
  const type=Object.values(kinds).find(([,t])=>t===w.type)
  if (!type || (key!=='all' && type!==kinds[key])) throw Error('记录类别不匹配，请返回重新查找。')
  const fields = [...w.attributes,['来源',w.source],['日期',w.updatedAt],['许可依据',w.license],
    ['数据版本',w.version],['成果编号',w.id]]
  if (w.signatures.length) fields.unshift(['作者',w.signatures.map(a=>a.name).join('、')])
  return '<a href="#'+key+'">← 返回'+(kinds[key]?.[0] || '全部成果')+'</a>'+
    heading(w.title,type[0]+' · '+type[2])+'<dl class="card">'+fields.map(([k,v])=>
    '<dt>'+esc(k)+'</dt><dd>'+esc(v || '未提供')+'</dd>').join('')+'</dl>'
}
async function render() {
  const ticket=++serial
  const [key='all',id] = (location.hash.slice(1)||'all').split('/')
  main.innerHTML='<p role="status">正在读取成果…</p>'
  try {
    if (!provider || key==='stats') await connect()
    if (ticket!==serial) return
    if (!Object.hasOwn(kinds,key) && !['all','stats'].includes(key)) throw Error('页面不存在。')
    let body
    if (key==='stats') {
      body=heading('分类统计',fmt(stats.total)+' 条真实成果 · '+stats.version)+tabs(key)+
        '<p>按当前课程库内的公开成果编号去重。点击类别查看明细。'+(frozen?'冻结版只读库 · 真实成果 1,000,069 条 · 模拟成果 0 条。':'课程补充库与联合验收冻结批次分别统计。')+'</p>'
    } else if (id) {
      if (!/^[a-f0-9]{64}$/.test(id)) throw Error('无效的记录编号。')
      body=detail(await provider.getWork(id),key)
    } else {
      current=key
      if (!queries.has(key)) queries.set(key,defaults())
      const q = queries.get(key)
      const kind = kinds[key]
      const data = await provider.searchWorks({...q,type:kind?.[1]})
      const expected=kind ? stats.types.find(x=>x.label===kind[1]).count : stats.total
      if (data.total>expected || (!q.keyword && !q.year && data.total!==expected) || data.page!==q.page ||
          data.rows.some(w=>(kind && w.type!==kind[1]) || (q.year && String(w.year)!==q.year)))
        throw Error('返回数据与筛选条件不符。')
      for (const w of data.rows) {
        w.courseSummary=w.attributes.filter(([,v])=>v && v!=='未提供').map(([k,v])=>k+' '+v).join(' · ') || '编号未提供'
      }
      body=heading(kind?.[0] || '全部成果',fmt(stats.total)+' 条真实成果 · '+stats.version)+tabs(key)+
        filters(q,kind?.[3] || '检索四类成果')+results(data,false).replaceAll('href="#work/','href="#'+key+'/')
    }
    if (ticket===serial) {
      main.innerHTML=body
      document.title=main.querySelector('h1').textContent+' · A 组课程目录'
      window.scrollTo(0,0)
    }
  } catch(e) {
    if (ticket===serial) main.innerHTML='<p role="alert">'+esc(e.message)+'</p><button data-action="retry">重新载入</button>'
  }
}
main.addEventListener('submit',e=>{
  e.preventDefault()
  const q=queries.get(current), fields=Object.fromEntries(new FormData(e.target))
  if (e.target.id==='search') Object.assign(q,fields,{keyword:fields.keyword.trim(),page:1})
  else q.page=Number(fields.page)
  render()
})
main.addEventListener('click',e=>{
  const act=e.target.dataset.action
  const q=queries.get(current)
  if (act==='retry') return location.reload()
  if (act==='reset') queries.set(current,defaults())
  else if (act==='page-prev') q.page=Math.max(1,q.page-1)
  else if (act==='page-next') q.page++
  else return
  render()
})
window.addEventListener('hashchange',render)
render()
