import { esc, link, heading, input, area, empty } from './views.js'

export async function member(path, data) {
  const options = { cache:'no-store', redirect:'error', headers:{'X-Soff':'member'} }
  if (data) {
    options.method = 'POST'
    options.body = new FormData()
    for (const [key,val] of Object.entries(data)) options.body.append(key,val)
  }
  const res = await fetch('/member/'+path,options)
  const body = await res.json().catch(()=>null)
  if (!res.ok || !body) throw Object.assign(Error(body?.message ||
    (res.status===429?'请求过于频繁，请稍后重试':'服务暂不可用，请稍后再试')), {status:res.status})
  return body
}
const button = text => '<button class="primary">'+text+'</button>'
const field = (name,value) => '<input type="hidden" name="'+name+'" value="'+esc(value)+'">'
const form = (op,content,cls='card') => '<form class="'+cls+'" data-form="account-'+op+'" method="post">'+content+'</form>'
const reason = () => area('reason','处理意见（至少两个字）')
const tag = s => '<span class="badge">'+esc(s)+'</span>'
const id = encodeURIComponent
const titles = {PENDING:'待审核',APPROVED:'已通过',REJECTED:'已驳回'}
const line = (label,content) => '<section class="card member-section"><h2>'+label+'</h2>'+content+'</section>'
const list = (rows,view) => rows.map(x=>'<div class="member-row">'+view(x)+'</div>').join('') || empty('暂无记录')
const password = (name,label,mode) => input(name,label,'','type="password" required minlength="12" maxlength="128" autocomplete="'+mode+'"')
export function authPage(register) {
  return '<section class="access"><div><p class="eyebrow">学术成果分享平台</p><h1>'+
    (register?'创建你的账号':'登录个人空间')+'</h1><p>收藏论文，追踪认领进度，维护已授权的学者门户。</p></div>'+
    form(register?'register':'login',input('username','账号','','required autocomplete="username" pattern="[A-Za-z0-9_][A-Za-z0-9_.\\x2D]{2,39}" maxlength="40" placeholder="3–40 位英文、数字或 _ . -"')+
    (register?input('nickname','显示名称','','required maxlength="30"'):'')+
    password('password','密码（至少 12 位）',register?'new-password':'current-password')+
    (register?password('confirm','确认密码','new-password'):'')+
    '<div class="form-actions">'+link(register?'login':'register',register?'已有账号':'创建账号')+button(register?'注册并登录':'登录')+'</div>')+'</section>'
}
export function workTools(w,user) {
  return user ? '<div class="form-actions">'+form('save',field('wid',w.id)+button('收藏论文'),'inline')+
    link('suggest/'+id(w.id),'提交纠错')+'</div>' : link('login','登录后收藏或纠错')
}
const states = {DRAFT:'待启动',QUEUED:'排队中',RUNNING:'采集中',STOPPING:'正在停止',STOPPED:'已暂停',
  RETRY_WAIT:'等待重试',SUCCEEDED:'已完成',PARTIAL_SUCCESS:'部分完成',FAILED:'失败',CANCELLED:'已取消'}
const taskButton = (op,target,label,nonce='') => form('admin/tasks/'+op,
  field('target',target)+field('nonce',nonce)+button(label),'inline')
export function collection(batch) {
  if (!batch?.enabled) return line('采集管理',empty('采集服务暂不可用，请检查清单配置。'))
  return line('采集管理 · 最近 20 个任务',
    '<p>处理已核准的组内数据。结果写入独立采集库，公网检索目录保持原版本。</p>'+
    '<button type="button" data-action="refresh-tasks">刷新进度</button>'+
    list(batch.inputs,s=>'<p>'+esc(s.scope)+' · 版本 '+esc(s.version)+'</p>'+
      taskButton('create',s.manifest_id,'创建任务',batch.nonce))+
    list(batch.items,j=>{
      const issues=Object.entries(j.issues).map(([k,v])=>esc(k)+' × '+esc(v)).join('，')
      const control=(op,label)=>taskButton(op,j.id,label)
      return tag(states[j.status]||j.status)+' '+esc(j.scope)+' · '+esc(j.id.slice(0,8))+
        '<p>已处理 '+esc(j.checkpoint)+' 条，已提交 '+esc(j.batches)+' 批'+
        (j.real==null?'':'，快照含真实成果 '+esc(j.real)+' 条，模拟成果 '+esc(j.simulated)+' 条')+'</p>'+
        (issues?'<details><summary>查看质量提示</summary>'+issues+'</details>':'')+
        (j.status==='DRAFT'?control('start','启动')+control('stop','取消任务'):'')+
        (['RUNNING','QUEUED','RETRY_WAIT'].includes(j.status)?control('stop','停止'):'')+
        (['STOPPED','PARTIAL_SUCCESS','RETRY_WAIT'].includes(j.status)?control('resume','恢复采集'):'')+
        (['RUNNING','STOPPING','QUEUED'].includes(j.status)?control('resume','检查并恢复中断任务'):'')
    }))
}
export async function accountPage(name,key,user,provider) {
  if (name==='admin') {
    if (user.role!=='admin') return empty('仅管理员可访问。')
    const a=await member('admin')
    const batch=await member('admin/tasks').catch(()=>null)
    return heading('管理员后台','核对原始依据后处理。审核结果和账号管理操作会记入审计日志。')+
      '<div class="grid three-columns">'+['注册账号','已授权门户','论文收藏'].map((k,i)=>line(k,'<strong>'+a.counts[i]+'</strong>')).join('')+'</div>'+
      line('认领审核 · '+a.claims.length,list(a.claims,c=>'<h3>'+esc(c.title)+'</h3><p>申请人 '+esc(c.name)+' · '+esc(c.created)+' UTC</p><p>'+esc(c.note)+'</p>'+
        link('scholar/'+id(c.sid),'核对学者门户')+(user.name===c.name?' 本人申请需由其他管理员处理':form('admin/review',
          field('id',c.id)+'<details><summary>查看脱敏证明</summary><img loading="lazy" alt="私有证明" src="/member/proof/'+c.id+'"></details>'+
          reason()+'<label class="checkbox"><input type="checkbox" name="verified" value="yes">已独立核验本人身份及署名关系</label>'+
          '<div class="form-actions"><button name="decision" value="REJECTED">驳回</button><button class="primary" name="decision" value="APPROVED">批准授权</button></div>'))))+
      line('纠错处理',list(a.feedback,f=>'<p>'+esc(f.title)+' · '+esc(f.name)+'</p><p>'+esc(f.note)+'</p>'+link('work/'+id(f.wid),'查看原文记录')+form('admin/reply',field('id',f.id)+reason()+button('回复并结案'))))+
      line('近期用户 · 最多 100 人',list(a.users,u=>esc(u.nickname)+' · '+esc(u.name)+' '+tag(u.role==='admin'?'管理员':u.enabled?'正常':'已停用')+
        (u.role==='admin'?'':form('admin/toggle',field('username',u.name)+field('enabled',u.enabled)+button(u.enabled?'停用账号':'恢复账号'),'inline'))))+
      '<div id="task-list">'+collection(batch)+'</div>'+
      line('最近操作',list(a.audit,r=>esc(r.created+' UTC · '+r.actor+' · '+r.action+' · '+r.target)))
  }
  if (name==='claim') {
    const p=await provider.getScholar(key)
    return form('claim',heading('认领 '+p.name+' 的门户','仅申请本人门户。请上传脱敏的署名证明，勿提交证件、住址或完整联系方式。')+
      field('sid',key)+area('note','署名关系与核验线索（8–500 字）')+
      '<label>证明图片（PNG 或 JPEG，最多 2 MiB）<input required type="file" name="proof" accept="image/png,image/jpeg"></label>'+
      '<p class="muted">仅供审核，处理后清除图片。提交不代表获得授权。</p>'+button('提交认领申请'),'card auth-card')
  }
  if (name==='maintain') {
    const p=await member('portal/'+id(key))
    if (!p.canEdit) return empty('当前账号没有维护权限。')
    return form('portal/'+id(key),heading('维护门户','简介和研究领域将公开显示。')+field('version',p.version)+area('bio','个人简介',p.bio)+
      input('field','研究领域',p.field,'maxlength="300"')+button('保存修改'),'card auth-card')
  }
  if (name==='suggest') return form('feedback',heading('提交成果纠错',(await provider.getWork(key)).title)+
    field('wid',key)+area('note','建议内容与依据')+button('提交建议'),'card auth-card')
  const m=await member('me')
  return heading('个人中心',user.nickname+' · '+user.name)+(user.role==='admin'?link('admin','进入管理员后台'):'')+
    '<div class="two-columns"><div>'+line('我的认领',list(m.claims,c=>tag(titles[c.status])+' '+esc(c.title)+'<p>'+esc(c.reason)+'</p>'+
    link('scholar/'+id(c.sid),'查看门户')+(c.status==='APPROVED'?link('maintain/'+id(c.sid),'维护门户'):'')))+
    line('收藏夹',list(m.saved,r=>'<a href="#work/'+id(r.wid)+'">'+esc(r.title)+'</a>'+form('remove',field('wid',r.wid)+button('移除'),'inline')))+
    line('纠错进度',list(m.feedback,f=>esc(f.title)+'<p>'+esc(f.reply||'等待处理')+'</p>'))+'</div><aside>'+
    line('搜索历史',m.searches.map(t=>'<button type="button" data-action="again" data-term="'+esc(t.term)+'">'+esc(t.term)+'</button>').join(' ')+
      (m.searches.length?form('clear',button('清空历史'),'inline'):'暂无搜索'))+
    form('nickname',input('nickname','显示名称',user.nickname,'required maxlength="30"')+button('更新名称'))+
    form('password',password('password','原密码','current-password')+password('newPassword','新密码','new-password')+button('修改密码并退出其他设备'))+
    '</aside></div>'
}
