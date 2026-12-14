import {initMap} from './map.js'
const $=s=>document.querySelector(s)
const icons={
 grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
 history:'M3 5v5h5M3 10a9 9 0 1 1 1.8 7.7M12 7v5l3 2',
 list:'M8 5h13M8 12h13M8 19h13M3 5h.3M3 12h.3M3 19h.3',
 settings:'M10 2h4l.6 2.5 2 .9L19 4l2 3.5-1.7 1.9.2 2.6 2.1 1.7-1.6 4-2.8-.1-1.7 1.6L15 22h-5l-.6-2.6-2.1-1.5-2.6.3-2-3.9L4.6 12l-.1-2.4-1.7-2L5 4l2.5 1.2 2-.8ZM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0',
 stop:'M8 2h8l6 6v8l-6 6H8l-6-6V8ZM9 9h6v6H9z',
 map:'M2 5l6-3 8 4 6-3v16l-6 3-8-4-6 3ZM8 2v16M16 6v16',
 expand:'M9 3H3v6M15 3h6v6M9 21H3v-6m12 6h6v-6',
 plus:'M5 12h14M12 5v14',minus:'M5 12h14',x:'M6 6l12 12M6 18 18 6',
 focus:'M12 2v4m0 12v4M2 12h4m12 0h4M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 12h.1',
 terminal:'M3 5Q3 3 5 3H19Q21 3 21 5V19Q21 21 19 21H5Q3 21 3 19ZM7 8l4 4-4 4m6 0h4',
 cpu:'M5 5h14v14H5ZM9 9h6v6H9ZM9 2v3M15 2v3M9 19v3m6-3v3M2 9h3M2 15h3m14 0h3M19 9h3',
 down:'M6 9l6 6 6-6',right:'M9 6l6 6-6 6',
 send:'M21 3 3 10l7 3 4 8ZM10 13 21 3',
 drone:'M5 5l14 14M5 19 19 5M8 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M22 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M8 19a3 3 0 1 1-6 0 3 3 0 1 1 6 0M22 19a3 3 0 1 1-6 0 3 3 0 1 1 6 0M10 10h4v4h-4z',
 car:'M3 11l2-5q.5-1 2-1h10q1.5 0 2 1l2 5v7H3ZM3 11h18M6 14h2m8 0h2M5 18v2h2v-2m10 0v2h2v-2',
 split:'M4 4h4l10 16h3M17 16l4 4-4 3M4 20h4l3-5m3-7 3-4h4m-4-3 4 3-4 4',
 radio:'M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14M8 8a6 6 0 0 0 0 8M16 8a6 6 0 0 1 0 8M14 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
 pulse:'M2 12h5l3-9 4 18 3-9h5'
}
const glyph=k=>'<path d="'+icons[k]+'"/>'
const icon=k=>'<i><svg viewBox="0 0 24 24" aria-hidden="true">'+glyph(k)+'</svg></i>'
document.querySelectorAll('i[data-icon]').forEach(n=>n.outerHTML=icon(n.dataset.icon))
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const put=(el,v)=>{if(el.last!==v){el.innerHTML=v;el.last=v}}
const stage={stopping:'等待停止确认',queued:'排队中',returned:'已提前返回',thinking:'正在决策',planning:'校验路线',running:'执行中',complete:'已完成',preview:'仅预览',rejected:'已拦截',failed:'执行失败',stopped:'已中止',partial:'部分成功',unknown:'待核实',pending:'预备中',submitting:'正在提交'}
const title=id=>state.devices[id].profile.can_fly==null?'设备连接中':state.devices[id].profile.can_fly?'四旋翼无人机':'四驱小车'
function choices(site){
  const entries=Object.entries(state.devices).filter(([,d])=>d.online&&!d.alert&&d.profile.sites.includes(site))
  return entries.map(([id,d])=>{
    const air=d.profile.can_fly
    const multiple=entries.filter(([,v])=>v.profile.can_fly===air).length>1
    return {name:multiple?id:air?'无人机':'小车',air}
  })
}
function samples(){
  const air=choices('TOWER').filter(d=>d.air),cars=choices('MEDBAY').filter(d=>!d.air)
  const single=[...air,...cars].map(d=>{
    const text=d.name+'去'+(d.air?'通信塔':'医疗站')
    return '<button data-text="'+text+'">'+icon(d.air?'drone':'car')+text+'</button>'
  })
  if(air.length===1&&cars.length===1)single.push('<button data-text="'+cars[0].name+'去医疗站，同时让'+air[0].name+'去通信塔。">'+icon('split')+'双机并行</button>')
  if(air.length===1){
    single.push('<button data-text="无人机巡检通信塔">高空巡检</button><button data-text="无人机去充电">无人机充电</button>')
    const med=state.cargo?.find(c=>c.id==='MED8')
    if(med?.site&&cars.length===1){
      const dest=med.site==='MEDBAY'?'码头':'医疗站'
      single.push('<button data-text="把'+layout.names[med.site]+'的8公斤物资送到'+dest+'，同时巡检通信塔">配送 + 巡检</button>')
    }
  }
  if(cars.length===1)single.push('<button data-text="小车去充电">小车充电</button>')
  for(const d of [...air,...cars]){
    const command=d.name+'返回基地'
    single.push('<button data-text="'+esc(command)+'">'+esc(d.name)+'回家</button>')
  }
  put($('.samples'),single.length?'<span>快捷指令</span>'+single.join(''):'')
}
const fmt=(n,d=2)=>Number.isFinite(n)?Number(n.toFixed(d)).toFixed(d):'—'
const when=t=>new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false})
const modeLabel=m=>m==='sitl'?'Gazebo 仿真':'离线演练'
const toolLabel={inspect:'巡检',navigate:'导航',pickup:'装货',unload:'卸货',deliver:'配送',recharge:'模拟充电',drive:'小车行驶',fly:'无人机飞行',parallel:'多机并行',plan_route:'航线预览',plan_drive:'车程预览',UNKNOWN:'拒绝执行'}
const engines={deepseek:'DeepSeek Flash',mock:'本地规则 · Mock',lfm3:'本地 LFM3 · 2B'}
let mode='sitl',engine='mock',page='home',details=null,state,updating=false,submitting=false,layout,updateMap,timer,lastError
try{if(sessionStorage.getItem('campus.localModel')==='lfm3')engine='lfm3'}catch{}
$('#engine').textContent=engines[engine]
const showNote=text=>{
  const toast=$('#toast')
  toast.hidden=false;toast.textContent=text;clearTimeout(timer)
  timer=setTimeout(()=>toast.hidden=true,3600)
}
async function api(path,data){
  const r=await fetch('/api/'+path,data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{cache:'no-store'})
  if(!r.headers.get('content-type')?.includes('application/json'))throw Error('服务未响应')
  const result=await r.json()
  if(!r.ok)throw Error(result.error||'请求失败')
  return result
}
function input(text){$('#input').value=text;$('#input').focus();$('#site').hidden=true}
function pick({site,device}){
  if(device)return showDevice(device)
  const name=layout.names[site],box=$('#site')
  box.hidden=false
  const options=choices(site).map(d=>'<button>'+d.name+(site==='BASE'?'返回':'前往')+'</button>').join('')
  box.innerHTML='<strong>'+name+'</strong>　'+(site==='BASE'?'各设备返回自己的停靠点':layout.sites[site].join(', ')+' m')+'<div>'+options+'<button>关闭</button></div>'
  box.querySelectorAll('button').forEach(el=>el.onclick=()=>el.textContent==='关闭'?box.hidden=true:input(el.textContent+name))
}
function openDialog(name,content){
  $('#heading').textContent=name
  put($('#body'),content)
  $('#modal').showModal()
}
function settings(){
  if(!state)return
  details=null
  openDialog('调度设置',`<label>决策后端<select id="choice"><option value="mock">本地规则 · Mock</option><option value="lfm3">本地 LFM3 · 2B</option><option value="deepseek">DeepSeek Flash</option><option disabled>PC GPU · 待接入 IF-01</option><option disabled>ZCU102 FPGA · 待接入 IF-01</option></select></label>
  <p class="muted" id="engineHelp"></p>
  <div id="keyField"><label>DeepSeek API Key<input id="secret" type="password" maxlength="205" autocomplete="off" placeholder="${state.keyConfigured?'已配置，留空保留原密钥':'输入密钥，仅保存在服务进程内'}"></label>
  <p class="muted">仅向 DeepSeek 官方发送指令、仿真设备摘要和工具定义。每次发送指令调用一次付费 API。</p></div>
  <p class="muted" id="problem" role="alert"></p>
  <div class="pair"><button id="forget" ${state.keyConfigured?'':'disabled'}>清除已保存的密钥</button><button class="primary" id="save">保存设置</button></div>`)
  const choice=$('#choice')
  choice.value=engine
  const update=()=>{
    $('#keyField').hidden=choice.value!=='deepseek'
    $('#forget').hidden=choice.value!=='deepseek'
    $('#problem').textContent=''
    $('#engineHelp').textContent={
      mock:'不联网，支持快捷指令和明确的「设备 + 去 + 地标」组合。',
      lfm3:'LFM3-Omni-2B · 本机 CPU 推理，无需密钥。首次请求可能需要约 45 秒。服务未运行时，在 campus-sim 目录下执行 ./lfm3 start。',
      deepseek:'使用模型解析自然语言，再由本机校验并派单。'
    }[choice.value]
  }
  choice.onchange=update;update()
  async function save(forget){
    try{
      const key=$('#secret').value.trim()
      if(!forget&&choice.value==='deepseek'&&!key&&!state.keyConfigured)throw Error('请输入 API 密钥')
      if(forget||(key&&choice.value==='deepseek'))await api('key',{key:forget?'':key})
      engine=forget?'mock':choice.value;$('#engine').textContent=engines[engine]
      try{sessionStorage.setItem('campus.localModel',engine==='lfm3'?'lfm3':'')}catch{}
      $('#modal').close();showNote(forget?'已删除服务内的密钥':'已保存设置')
    }catch(e){$('#problem').textContent=e.message}
  }
  $('#save').onclick=()=>save(false);$('#forget').onclick=()=>save(true)
}
const stat=(name,value,unit='')=>'<div><span>'+name+'</span><b>'+value+'<small>'+(value==='—'?'':unit)+'</small></b></div>'
function badge(d){
  const title=d.alert?'需干预':!d.online?'离线':d.phase==='idle'?'空闲':layout.phases[d.phase]||'忙碌'
  return `<span class="badge ${!d.online||d.alert?'off':d.phase==='idle'?'':'busy'}">${title}</span>`
}
function inventory(){
  const rows=(state.cargo||[]).map(item=>{
    const location=item.carrier?'在 '+item.carrier+' 上':layout.names[item.site]
    const dest=item.site==='MEDBAY'?'码头':'医疗站'
    const command=item.carrier?item.carrier+'去医疗站卸载'+item.id:'把'+layout.names[item.site]+'的'+item.id+'送到'+dest
    return '<div class="stock"><div><b>'+esc(item.label)+' · '+esc(item.kg)+' kg</b><small>'+esc(item.id)+'　'+esc(location)+'</small></div><button data-order="'+esc(command)+'">'+(item.carrier?'卸到医疗站':'送到'+dest)+'</button></div>'
  })
  return '<p class="muted">模拟库存 · '+modeLabel(mode)+'。选择操作会填入指令，点击发送后才执行。</p>'+rows.join('')+'<p class="muted">无人机载重小于 1 kg，小车最多 10 kg。中途停止后，已装载的物资仍在设备上。</p>'
}
$('#inventory').onclick=()=>{
  if(!state)return
  details='inventory'
  openDialog('园区物资',inventory())
}
function deviceInfo(id,d){
  const air=d.profile.can_fly
  const pos=d.position
  const channelNames=air?['M1','M2','M3','M4']:['左前','左后','右前','右后']
  return `<div class="pair"><b>${id}</b>${badge(d)}</div>
   <div class="stats">${['X','Y','Z'].map((n,i)=>stat(n,fmt(pos?.[i]),'m')).join('')}</div>
   <div class="pair"><span>速度　${fmt(d.speed)} m/s</span><span>PX4 电量　${d.battery==null?'无读数':fmt(d.battery,0)+'%'}</span></div>
   <div class="pair"><span>模拟电量　${fmt(d.simulatedBattery,1)}% · ${fmt(d.profile.capacity_wh,0)} Wh</span><span>模拟载重　${fmt(d.payload,1)} kg</span></div>
   <div class="pair"><span>限重　${air?'&lt; 1':'≤ 10'} kg</span><span>速度上限　${fmt(d.profile.max_setpoint_speed_m_s)} m/s</span></div>
   <h3>${air?'四路仿真电机指令':'车轮角速度 · rad/s'}</h3>
   <div class="stats channels">${channelNames.map((n,i)=>stat(n,fmt(d.channels?.[i],air?0:2))).join('')}</div>
   <p class="muted">${mode==='dry-run'?'离线演练不产生真实轮速或电机读数。':d.online?(air?'数据来自 Gazebo。电量仅在任务执行期间读取。':'数据来自 Gazebo。小车没有电量传感器。'):'Gazebo 遥测不可用。'}</p>
   <div class="pair"><span>当前目标</span><b>${layout.names[d.target]||'—'}</b></div>
   <div class="pair"><span>MCP 服务</span><b>${d.connected?'已连接':'连接中'}</b></div>
   <p class="muted">${d.tools.join(' · ')}</p>`
}
function showDevice(id){
  if(!state?.devices[id])return
  details=id
  openDialog(title(id),deviceInfo(id,state.devices[id]))
}
function card([id,d]){
  const air=d.profile.can_fly,p=d.position
  return `<button class="device ${air?'air':'car'}" data-id="${id}" title="查看实时遥测">
  <div class="identity"><img src="/${air?'drone':'rover'}.svg" alt=""><div><strong>${title(id)}</strong><small>${id}</small></div>${badge(d)}</div>
  <div class="stats">${stat('速度',fmt(d.speed),'m/s')+stat(air?'高度':'位置 X',fmt(p?.[air?2:0]),'m')+(air?stat('PX4 电量',d.battery==null?'—':fmt(d.battery,0),'%'):stat('位置 Y',fmt(p?.[1]),'m'))}</div>
  <div class="service"><span>模拟电量 <b>${fmt(d.simulatedBattery,1)}%</b></span><span>模拟载重 <b>${fmt(d.payload,1)} kg</b></span></div>
  </button>`
}
const entry=l=>`<div class="item"><b class="pip ${l.kind}"></b><span>${esc(l.message)}</span><time>${when(l.time)}</time></div>`
function queueRow(j){
  const waiting=j.stage==='queued'
  const canReturn=!j.recall&&j.calls?.length===1&&Object.values(j.states).some(s=>['flying','driving'].includes(s.phase)||(s.phase==='charging'&&s.armed!==false))
  const thinking=j.engine==='lfm3'&&j.stage==='thinking'
  const label=j.stopping?'正在停止':j.recall?'提前返回中':j.waitingFor?'等待让行':thinking?'LFM3 · '+Math.max(0,Math.floor(Date.now()/1000-j.created))+' s':Object.values(j.states).some(s=>s.phase==='handoff')?'已到站':stage[j.stage]
  const devices=[...new Set((j.calls||[]).map(c=>c.agent_id))].join(' + ')
  const actions=j.stopping?'':(canReturn?'<button data-return="'+j.id+'">提前返回</button>':'')
    +'<button data-cancel="'+j.id+'">'+(waiting?'移出队列':'取消任务')+'</button>'
  return '<div class="queueRow"><b class="'+(waiting?'waiting':'')+'">'+label+'</b>'
    +'<span title="'+esc(devices+' · '+j.text)+'">'+esc(j.text)+'</span>'+actions+'</div>'
}
function historyItem(j){
  const info=[modeLabel(j.mode),j.operator==='navigate_base'?'基地直达指令':engines[j.engine],toolLabel[j.tool],j.handoffTo&&'空中接续',j.metrics.elapsed_ms&&j.metrics.elapsed_ms+' ms'].filter(Boolean)
  return `<article class="row"><div class="pair"><strong>${esc(j.text)}</strong><b>${stage[j.stage]}</b></div><div class="pair sub">${when(j.created)} · ${info.join(' · ')} <button data-repeat="${esc(j.text)}">再次编辑</button></div>
  ${(j.receipts||[]).map(e=>'<p class="receipt">'+esc(e.message)+'　('+e.position_m.map(v=>fmt(v)).join(', ')+') m</p>').join('')}
  ${j.modelOutput?.choices?'<details><summary>模型原始输出</summary><pre class="modelOutput">'+esc(JSON.stringify(j.modelOutput.choices,null,2))+'</pre></details>':''}
  ${Object.entries(j.outcomes||{}).map(([id,r])=>'<p class="receipt">'+esc(id)+' · '+esc(stage[r.state]||r.state)+(r.stopped===true?' · 已确认停止':'')+(r.reason?' · '+esc(r.reason):'')+'</p>').join('')}
  ${j.error?esc(j.error):''}
  ${j.tool?'<div>'+(j.steps?'多步任务 · '+j.steps.length+'/'+j.step_count:'调度解析')+'</div><code>'+esc(JSON.stringify(j.steps?j.decision.tasks:j.calls??{tool:j.tool,sites:j.sites}))+'</code>':''}</article>`
}
function render(){
  $('#connection').className='status live';$('#connection').textContent='服务在线'
  $('#online').textContent=Object.values(state.devices).filter(d=>d.online).length+' / '+Object.keys(state.devices).length+' 在线'
  if(state.busy&&state.activeMode!==mode){mode=state.activeMode;return}
  document.querySelectorAll('[data-mode]').forEach(b=>{b.classList.toggle('selected',mode===b.dataset.mode);b.disabled=state.busy&&b.dataset.mode!==mode})
  if(page==='home'){
    const roster=JSON.stringify(state.cargo)+JSON.stringify(Object.entries(state.devices).map(([id,d])=>[id,d.connected,d.online,d.alert,d.profile.kind]))
    if($('#site').roster!==roster){
      $('#site').roster=roster
      $('#site').hidden=true
      samples()
    }
    updateMap(state)
    put($('#cards'),Object.entries(state.devices).map(card).join(''))
    put($('#events'),state.logs.filter(l=>!l.message.includes('MCP 已连接')||l.message.endsWith(mode)).slice(0,20).map(entry).join(''))
    const active=state.activeJobs||[]
    const queued=active.filter(j=>j.stage==='queued').length
    $('#queueCount').hidden=$('#queue').hidden=!active.length
    $('#queueCount').textContent=active.length+' 单'+(queued?' · '+queued+' 单排队':'')
    put($('#queue'),active.map(queueRow).join(''))
    const j=state.job
    $('#summary').hidden=!j
    if(j){
      const progress=active.flatMap(job=>Object.entries(job.states).filter(([,s])=>!s.done&&s.target)
        .map(([id,s])=>id+' → '+layout.names[s.target]))
      const overlap=j.result?.moving_overlap_s
      const parts=active.length?[state.stopping?'正在停止':progress.join(' / ')||stage[active[0].stage],
        queued&&queued+' 单排队']:[stage[j.stage],toolLabel[j.tool],j.metrics.elapsed_ms&&j.metrics.elapsed_ms+' ms',
        Number.isFinite(overlap)&&'同时运动 '+fmt(overlap)+' s',j.error]
      if(j.step_count)parts.push('第 '+j.step+' / '+j.step_count+' 步')
      if(j.stage==='preview')parts.push('未执行，点击执行任务将重新决策')
      $('#summary').textContent=parts.filter(Boolean).join(' · ')
      if(j.error&&lastError!==j.id){lastError=j.id;showNote(j.error)}
    }
  }else{
    const list=page==='logs'?state.logs.map(entry):state.history.map(historyItem)
    put($('#rows'),list.join('')||'<p class="muted">本次服务还没有任务。发送指令后，决策和结果会记录在这里。</p>')
  }
  if(details&&$('#modal').open){
    if(details==='inventory')put($('#body'),inventory())
    else if(!state.devices[details])$('#modal').close()
    else put($('#body'),deviceInfo(details,state.devices[details]))
  }
  $('#send').disabled=state.stopping||submitting||!state.registryReady
  $('#preview').disabled=$('#send').disabled
  $('#send span').textContent=state.stopping?'正在停止':state.registryReady?'执行任务':'等待设备'
}
function navigate(to){
  page=to
  $('#home').hidden=to!=='home'
  $('#records').hidden=to==='home'
  $('#pageTitle').textContent=to==='history'?'任务记录':'系统日志'
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('selected',b.dataset.page===to))
  if(state)render()
}
async function refresh(){
  if(updating||!layout)return
  updating=true
  const requested=mode
  try{
    const data=await api('state?mode='+requested)
    if(requested===mode){state=data;render()}
  }catch(e){
    $('#connection').className='status';$('#connection').textContent='服务断开';$('#preview').disabled=$('#send').disabled=true
  }finally{updating=false}
}
document.addEventListener('click',e=>{
  const b=e.target.closest('button')
  if(!b)return
  const {page:to,text,mode:m,id,repeat}=b.dataset
  if(b.dataset.order){$('#modal').close();input(b.dataset.order)}
  if(to)navigate(to)
  if(text)input(text)
  if(m&&!state?.busy){mode=m;refresh()}
  if(id)showDevice(id)
  if(repeat){navigate('home');input(repeat)}
})
$('#form').onsubmit=async e=>{
  e.preventDefault()
  if(submitting||state?.stopping||!state?.registryReady)return
  const text=$('#input').value
  const preview=e.submitter!==$('#send')
  submitting=true;$('#preview').disabled=$('#send').disabled=true
  try{
    await api(preview?'preview':'jobs',{mode,engine,text})
    if(!preview&&$('#input').value===text)$('#input').value=''
    $('#input').focus()
  }catch(e){showNote(e.message)}
  finally{submitting=false;refresh()}
}
async function control(action,id){
  if(!id&&action!=='stop')return showNote('当前没有控制台正在执行的任务')
  try{
    await api(action,action==='stop'?{}:{id})
    showNote({stop:'已向全部任务发出急停请求',cancel:'已请求取消该任务',return:'已请求提前返回'}[action])
    refresh()
  }catch(e){showNote(e.message);refresh()}
}
$('#queue').onclick=e=>{
  const b=e.target.closest('button')
  if(b?.dataset.cancel)control('cancel',b.dataset.cancel)
  if(b?.dataset.return)control('return',b.dataset.return)
}
$('#stop').onclick=()=>control('stop')
$('#settings').onclick=settings;$('#selectEngine').onclick=settings
$('#close').onclick=()=>$('#modal').close()
$('#modal').onclose=()=>{details=null;$('#body').replaceChildren();$('#body').last=null}
$('#expand').onclick=()=>{
  const big=$('.map').classList.toggle('big')
  $('#expand').title=big?'收起地图':'展开地图'
}
document.addEventListener('keydown',e=>{if(e.key==='Escape'){$('.map').classList.remove('big');$('#expand').title='展开地图';$('#site').hidden=true}})
async function boot(){
  try{
    layout=await api('map')
    updateMap=initMap(layout,glyph,pick)
    await refresh()
    setInterval(refresh,350)
  }catch{showNote('地图加载失败，正在重连');setTimeout(boot,2000)}
}
boot()
