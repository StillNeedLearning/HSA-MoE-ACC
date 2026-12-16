import {strip,readTrace,detach} from './timeline.js'

import {operators as O,lab} from './lab.js'
import {decode,fieldsOf} from './decode.js'
import {bench} from './bench.js'
import {units,hardware,color,pathFor,graph} from './hardware.js'
import {host,kinds,layerName,lid,lcolor,label,modelGraph} from './model.js'
const $=id=>document.getElementById(id), all=s=>[...document.querySelectorAll(s)], on=(id,fn)=>$(id).onclick=fn
const icon=name=>`<i data-lucide="${name}"></i>`,icons=()=>lucide.createIcons()
const uniq=a=>[...new Set(a)], num=n=>Number(n).toLocaleString('en-US'),hex=n=>'0x'+n.toString(16).toUpperCase()
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const rows=a=>'<div class="kv">'+a.map(([l,v])=>`<span>${l}</span><span>${v}</span>`).join('')+'</div>'
const chip=(u,n=u)=>`<b class="chip" style="--c:${color(u)}">${n}</b>`
const opname=x=>x.op+(x.sub?'.'+x.sub:'')
const fmt=f=>f==null?'—':Number(f.toPrecision(7)).toString()
const fmtAccess=([s,a,n])=>`${s} ${hex(a)} · ${num(n)} B`
const collect=(a,fn)=>a.reduce((d,x)=>{let k=fn(x);d[k]=(d[k]||0)+1;return d},{})
const show=(id,b)=>$(id).hidden=!b, toggle=(id,b)=>$(id).classList.toggle('on',b)
let timer,notice,man,P,S,A=[],idx=0,layer=2,kind='ropeQ',unit='',sys=false,fold=false,tab=0,phase=-1,focus=false
let L=0,R=0,B=0,scale=1,tx=0,ty=0,seqNo=0,center={},sticky=true,activeRows=[],origin=[],succ=[],look={},expanded=new Set([2]),lastKey=''
const inst=()=>kind===A[idx]?.kind&&layer===A[idx].layer?A[idx]:null
const key=(l,k)=>l+'/'+k,group=(l,k)=>look[key(l,k)]||[]
const phaseNames=['发射 / 依赖','读操作数','单元处理','提交结果']
const filters=['fl','fk','fu','fo','fs']
function toast(t){clearTimeout(notice);$('toast').textContent=t;show('toast',true);notice=setTimeout(()=>show('toast',false),3200)}
async function file(n){const r=await fetch('public/data/'+n+'.json');if(!r.ok)throw Error(n+' · '+r.status);return r.json()}
function options(id,obj,title){const old=$(id).value;$(id).innerHTML=(title?`<option value="">${title}</option>`:'')+Object.entries(obj).map(([k,v])=>`<option value="${k}">${v}</option>`).join('');if([...$(id).options].some(o=>o.value===old))$(id).value=old}
async function load(pos,variant){
 stop();const seq=++seqNo
 if(!man.variants[variant].includes(pos)){variant='original';toast('该位置只导出了 W8 原始 ISA，已切换。')}
 const [p,s]=await Promise.all([file('p'+pos+(variant==='original'?'':'-'+variant)),variant==='original'&&pos<18?file('s'+pos):null])
 if(seq!==seqNo)return
 detach();P=p;S=s?.hash===P.stats.program_sha256?s?.values:null
 look={};origin=[];succ=P.dynamic.map(()=>[])
 A=P.dynamic.map((r,i)=>{
  const a=P.static[r.pc],x={...a,...r,i,unit:units[a.op]};x.route=pathFor(x)
  ;(look[key(x.layer,x.kind)]??=[]).push(x)
  for(const j of uniq([...r.deps,...r.raw]))succ[j].push(i)
  origin[r.pc]??=x
  return x
 })
 $('variant').value=variant;$('pos').value=pos
 toggle('pf',pos<16);toggle('dc',pos===16||pos===17)
 $('seek').max=A.length-1
 $('source').textContent=`OpenTPU  ${man.commit.slice(0,8)}　·　Batch 1　·　上下文 128　·　${P.need_logits?'全量 logits':'仅更新状态'}　·　${P.stats.size} / 4096 IMEM`
 $('evidence').textContent=pos===127?'编译边界 · 无数值验证':P.evidence?`ISA 对照通过　${P.need_logits?'输出 token '+man.steps[pos].next_token:'输入 token '+man.tokens[pos]}`:'编译与控制流展开 · 无数值记录'
 for(const op of ['fo','fs','fu']){const a=uniq(A.map(x=>x[{fo:'op',fs:'sub',fu:'unit'}[op]]).filter(Boolean)).sort();options(op,Object.fromEntries(a.map(t=>[t,t])),{fo:'Opcode',fs:'VOP 功能',fu:'执行单元'}[op])}
 const choices=man.variants[variant]
 $('variant').title=variant==='original'?'所有演示位置':'可选位置 '+choices.join('、')
 if(pos===0&&kind==='historyLoad')toast('pos 0 尚无历史，编译器省略历史读取。')
 if(!P.need_logits&&['lmHead','finalNorm'].includes(kind)){layer=23;kind='residual2'}
 pick(layer,kind,true)
}
function pick(l,k,keepSys=false){
 stop();unit='';layer=l;kind=k;phase=-1;sticky=true
 const g=group(l,k)
 if(g.length){idx=g[0].i;if(!keepSys)sys=false}
 if(host[k])sys=true
 if(!keepSys)$('q').value=''
 if(!keepSys&&R===-1){R=0;resize()}
 expanded.add(l)
 clearFilters()
 $('fl').value=String(l);$('fk').value=k
 if(!g.length&&tab!==0)setTab(0)
 paint(true)
}
function jump(i,hold=false){
 if($('q').value&&A[i]&&A[i].kind!==kind)$('q').value=''
 if(i<0||i>=A.length)return stop()
 const prev=layer+'/'+kind
 idx=i;const x=A[i];layer=x.layer;kind=x.kind;unit=''
 if(!hold)phase=$('grain').selectedIndex===3?0:-1
 expanded.add(layer)
 if(sticky){clearFilters();$('fl').value=String(layer);$('fk').value=kind}
 else if(!match(x)){clearFilters()}
 paint(prev!==layer+'/'+kind)
}
function showUnit(u){
 stop();unit=u;sticky=false;clearFilters()
 if(['PC','PS','PLDDR','SHELL','CORE'].includes(u))sys=true
 else if(u!=='DDR')sys=false
 if(u==='CORE')sys=false
 $('q').value=''
 if(R===-1){R=0;resize()}
 setTab(0);paint(true)
}
function filterBy(key,value){
 close();stop();sticky=false;unit='';clearFilters();$(key).value=value;const a=A.find(match);if(a)jump(a.i);setTab(0);paint(true)
}
function goKind(k){close();let x=group(layer,k)[0]||A.find(a=>a.kind===k)
 if(!x&&['lmHead','finalNorm'].includes(k)){layer=24;kind=k;return load(15,P.variant)}
 if(x)pick(x.layer,k);else toast('此位置没有独立指令')}
function layerKeys(l){
 if(l===-1)return ['tokenizer','embedding','vision','audio','projector','input','control']
 if(l===24)return ['finalNorm','lmHead','sampling','audioOut','control']
 return [...kinds(man.layers[l]),'control']
}
function tree(auto=false){
 const q=$('q').value.toLowerCase().trim()
 let h=''
 for(let l=-1;l<=24;l++){
  const name=l<0?'输入与媒体':l===24?'输出与采样':layerName(man.layers[l])
  const rows=layerKeys(l).filter(k=>!q||[name,lid(l),k,label(k),O[k]?.cn,O[k]?.en].join(' ').toLowerCase().includes(q))
  if(!rows.length)continue
  const open=expanded.has(l)||q
  const uses=k=>group(l,k).some(x=>x.route.includes(unit))
  h+=`<button class="layer ${l===layer?'curr':''} ${unit&&rows.some(uses)?'rel':''}" data-l="${l}" style="--c:var(--${lcolor(man.layers[l])})">${icon(open?'chevron-down':'chevron-right')}<b>${lid(l)}</b>${name}<em>${l<0||l===24?'PC + PL':man.layers[l]==='conv'?'Conv':man.layers[l]==='full_attention'?'Full':'SWA'}</em></button>`
  if(open)h+=rows.map(k=>{
   const groupRows=group(l,k),c=groupRows.find(x=>x.op==='MM')?.unit||groupRows.find(x=>x.op==='VOP')?.unit||groupRows[0]?.unit
   return `<button data-l="${l}" data-k="${k}" title="${O[k]?.cn} · ${O[k]?.en}" class="child ${l===layer&&k===kind?'on':''} ${unit&&uses(k)?'rel':''}"><i class="dot" style="--c:${color(c)}"></i><span>${label(k)}</span><em>${groupRows.length|| (host[k]?'PC':k==='split'||k==='mask'?'映射':'—')}</em></button>`
  }).join('')
 }
 $('tree').innerHTML=h||'<p class="muted">未找到匹配的算子</p>';icons()
 $('left').querySelector('.cap small').textContent=lid(layer)+' · '+(layerName(man.layers[layer])||'主机与 PL')
 const el=$('tree').querySelector('.child.on')
 if(el&&auto&&!q){const t=$('tree'),y=el.getBoundingClientRect().top-t.getBoundingClientRect().top;if(y<30||y>t.clientHeight-52)t.scrollTop+=y-Math.floor(t.clientHeight*.46/el.offsetHeight)*el.offsetHeight-2}
}
function evidencePath(x){return x.src?.map(esc).join('<br>')||'—'}

function positionHint(x){
 if(!x)return ''
 if(['ropeQ','ropeK'].includes(x.kind)){
   const i=group(x.layer,x.kind).indexOf(x)
   const steps=['t₁ = x₁ × cos','t₂ = x₂ × sin','y₁ = t₁ − t₂','t₃ = x₂ × cos','t₄ = x₁ × sin','y₂ = t₃ + t₄']
   return `第 ${Math.floor(i/6)+1} 组　${i%6+1} / 6　·　${steps[i%6]}`
 }
 if(x.kind.startsWith('history')){
  const i=group(x.layer,x.kind).indexOf(x),p=P.pos
  return x.op==='ST'?`t${p} → ${i?'镜像':'主'}行 ${1+(p%7)+7*i}`:`读 t${p-1-i} · 主行 ${1+(p-1-i)%7}`
 }
 if(x.kind==='kv')return (x.words[7]===1?'K 连续行':'V 转置列')+' · pos '+P.pos
 if(x.op==='MM')return `M ${x.words[6]>>>16&255}　N ${x.words[4]&65535}　K 块 ${x.words[4]>>>16&255} · ${(x.words[0]>>>28&3)===2?'W4F':'W8'}`
 if(x.kind==='softmax')return '单块 · 有效前缀 '+(P.pos+1)+' · FSUM 关闭'
 return fieldsOf(x).result
}
function related(x) {
 const ids=uniq([...x.raw,...succ[x.i].filter(i=>A[i].raw.includes(x.i))])
 return ids.filter(i=>A[i].kind!==x.kind).map(i=>A[i])
}
function detailStep(x) {
 if(!x)return ''
 const a=related(x)
 return `<div class="stepHint" title="${esc(x.comment)}"><b>${opname(x)}</b>　${esc(positionHint(x))}</div>${a.length?`<div class="wrap">${a.slice(0,4).map(v=>`<button data-i="${v.i}" title="PC ${v.pc}">${v.i<x.i?'来自':'送往'} ${lid(v.layer)} · ${label(v.kind)}</button>`).join('')}</div>`:''}`
}
function details(){
 const box=$('details'),x=inst(),m=O[kind],g=group(layer,kind),u=uniq(g.map(a=>a.unit))
 $('detailTitle').textContent=unit?'硬件模块':'算子详情';show('back',!!unit)
 if(unit){
  const [n,d,r,desc,signals,io]=hardware[unit],a=A.filter(x=>x.route.includes(unit)),related=uniq(a.map(x=>x.kind))
  box.innerHTML=`<div class="hrow"><h2>${n}</h2>${chip(unit,d)}</div><p>${desc}</p>${rows([['RTL 入口',r==='—'?r:'rtl/'+r+'.sv'+(unit==='SHELL'?' 及历史桥 otpu_zcu_native_axi.v':'')],['接口信号',signals],['当前指令',x?.route.includes(unit)?opname(x)+' · PC '+x.pc:'未参与本条'],['关联步骤',num(a.length)+' / '+num(A.length)]])}<h4>握手与完成</h4><p>${io}</p><div class="wrap">${uniq(a.map(x=>x.op)).map(k=>chip(unit,k)).join('')}</div><h4>关联算子 · ${related.length} 类</h4><div class="wrap">${related.map(k=>`<button data-go="${k}">${label(k)}</button>`).join('')||'没有独立 PL 指令'}</div><p class="muted">左侧浅蓝标记关联层。表格已筛选涉及该模块的逻辑步骤。</p>`
  box.scrollTop=0;return
 }
 const explain=host[kind]?'主机流程，无 PL 指令':kind==='split'?'切片共享投影输出地址，无独立搬运':kind==='mask'?'有效长度折入 QK / Softmax，无独立遮罩指令':!g.length?'当前步跳过此算子':''
 const chain=g.slice(0,kind.startsWith('rope')?6:10)
 const mm=g.find(x=>x.op==='MM')
 const precision=mm?m.precision.replace('W8/W4F',((mm.words[0]>>>28)&3)===2?'W4F':'W8'):m.precision
 const incoming=uniq(g.flatMap(a=>a.raw.map(j=>A[j].kind))).filter(k=>k!==kind)
 const outgoing=uniq(g.flatMap(a=>succ[a.i].filter(j=>A[j].raw.includes(a.i)).map(j=>A[j].kind))).filter(k=>k!==kind)
 const relations=(arr)=>arr.map(k=>'<button data-go="'+k+'">'+label(k)+'</button>').join('')
 const linked=kind==='split'?['inProj','bx','convGate']:kind==='mask'?['qk','softmax']:[]
 const special=kind==='ropeQ'||kind==='ropeK'
 const source=uniq(g.flatMap(a=>a.src||[]))
 box.innerHTML=`<div class="hrow"><h2>${label(kind)}</h2><div class="grow"></div>${chip(u[0]||'PC',lid(layer))}</div><span class="sub">${m.cn} · ${layerName(man.layers[layer])||'系统'} </span>
 ${m.formula?'<div class="equation" id="eq"></div>':''}<div id="stepHint">${detailStep(x)}</div><p>${m.detail}</p>
 ${explain?`<p class="chip">${explain}</p>`:''}
 ${m.lab&&kind!=='control'?`<button class="wide action" id="lab">${icon('flask-conical')}交互实验 · ${labNames[m.lab]||'算子'} ${icon('arrow-up-right')}</button>`:''}
 ${rows([['输入输出',m.shape],['数据格式',precision],['权重 / 状态',m.state],...(special?[['旋转参数',man.layers[layer]==='full_attention'?'θ = 10⁶ · 旋转 64 维':'θ = 10⁴ · 旋转 128 维']]:[]),['执行单元',host[kind]?'PC':u.map(v=>`<button class="chip" data-hw="${v}" style="--c:${color(v)}">${v}</button>`).join(' ')||'—']])}
 <h4>指令映射 · ${g.length} 条${kind==='ropeQ'?' / 4 组':''}</h4><div class="wrap">${chain.map(a=>`<button data-i="${a.i}" class="${a===x?'on':''} mono">${a.sub||a.op}</button>`).join('')}${g.length>chain.length?'…':''}</div>
 <p class="muted">${Object.entries(collect(g,opname)).map(([k,v])=>k+' × '+v).join('　')}</p>
 <p>${uniq(g.flatMap(a=>a.read.map(m=>m[0]))).join(' + ')} ${g.length?'→':''} ${uniq(g.flatMap(a=>a.write.map(m=>m[0]))).join(' / ')}</p>
 ${linked.length?`<div class="wrap">关联实现 ${relations(linked)}</div>`:''}
 ${incoming.length?`<h4>数据来源 · 本步 RAW</h4><div class="wrap">${relations(incoming)}</div>`:''}
 ${outgoing.length?`<h4>后续使用</h4><div class="wrap">${relations(outgoing)}</div>`:''}
 <h4>优化方向</h4><p>${m.tip}</p><h4>源码定位</h4><code>${m.source}<br>${source.slice(0,9).join('<br>')}<br>${u.map(v=>'rtl/'+hardware[v][2]+'.sv').join('<br>')}</code>`
 if($('eq'))katex.render(m.formula,$('eq'),{throwOnError:false,strict:'ignore'})
 if($('lab'))on('lab',()=>openLab(m.lab))
 icons()
}
function svg(){
 const x=inst(),v=graph(x,sys,unit,phase)
 center=v.centers;$('svg').innerHTML=v.svg
 toggle('sys',sys);toggle('pl',!sys);toggle('focus',focus)
 const src=uniq(x?.read.map(a=>a[0])||[]),dst=uniq(x?.write.map(a=>a[0])||[])
 const tip=x?[...x.read,...x.write].map(fmtAccess).join('  /  ')+' · '+O[kind].shape+' · '+O[kind].precision:''
 if(x)all('#scene .node.active title, #scene .wire.active').forEach(el=>{
   const title=el.tagName==='title'?el:el.parentNode.querySelector('title')
   if(title)title.textContent+='\n'+tip
 })
 const vals=S?.[x?.i],digits=x?.op==='VOP'&&['MUL','SUB','ADD'].includes(x.sub)&&vals&&vals[1]!=null
 const readout=digits?[vals[0],vals[1],vals[2]].map(n=>Number(n.toPrecision(4))):null
 const si=x?x.op==='MM'?(((x.words[0]>>>28)&3)===2?'W4F':'W8')+' × A8':x.op==='QST'?'KV · A8':x.op==='QACT'?'激活 · A8':kind.startsWith('history')?'历史 · FP32':x.unit==='SEQ'?'控制':'FP32':''
 $('route').innerHTML=x?`${chip(x.unit,opname(x))}<span title="${tip}">${[src.join(' + ')||'SEQ',x.unit,dst.join(' + ')||'控制状态'].join('　→　')}</span><span class="sub">${si}</span><div class="grow"></div>${readout?`<span class="smallnum" title="实权重 ISA 的首元素，显示取 4 位有效数字">${readout[0]} ${{MUL:'×',ADD:'+',SUB:'−'}[x.sub]} (${readout[1]}) → ${readout[2]}</span>`:''}<span class="mono">${phase>=0?phaseNames[phase]:'PC '+x.pc+' · '+num(x.read.reduce((s,a)=>s+a[2],0))+' B 读'}</span>`:`<span>${host[kind]?'PC 主机处理，无独立 PL 轨迹':'当前算子没有独立指令'}</span>`
 if(focus){const [cx,cy]=center[unit]||center[x?.unit]||[440,254];scale=1.65;tx=(440-cx)*scale;ty=(254-cy)*scale}
 transform()
}
function transform(){$('scene')?.setAttribute('transform',`translate(${440+tx} ${254+ty}) scale(${scale}) translate(-440 -254)`);$('fit').textContent=Math.round(scale*100)+'%'}
function fit(){focus=false;scale=1;tx=ty=0;toggle('focus',false);transform()}
function zoom(a){focus=false;toggle('focus',false);scale=Math.min(4,Math.max(.5,scale*a));transform()}
function paint(auto=false){
 const k=key(layer,kind)+'/'+P.variant+'/'+P.pos+'/'+unit
 if(k!==lastKey||auto){tree(auto);details();$('details').scrollTop=0;lastKey=k}
 else all('#details [data-i]').forEach(b=>b.classList.toggle('on',+b.dataset.i===idx))
 if($('stepHint'))$('stepHint').innerHTML=detailStep(inst())
 svg();$('seek').value=idx;$('step').textContent=inst()?num(idx+1)+' / '+num(A.length):'无独立指令'
 refreshTable()
 if(tab)inspect()
}

const colNames=['序号','PC','层','算子','Opcode','子功能','操作数','源地址','目的地址','执行单元','等待项']
const address=a=>a.map(([s,p])=>s[0]+'@'+hex(p)).join(' / ')||'—'
function clearFilters(){filters.forEach(id=>$(id).value='');$('addr').value=''}
function match(x){
 const needle=$('addr').value.trim().toLowerCase()
 return (!unit||x.route.includes(unit))&&(!$('fl').value||x.layer===+$('fl').value)&&
  (!$('fk').value||x.kind===$('fk').value)&&(!$('fu').value||x.unit===$('fu').value)&&
  (!$('fo').value||x.op===$('fo').value)&&(!$('fs').value||x.sub===$('fs').value)&&
  (!needle||[...x.read,...x.write].some(([s,a])=>String(a).includes(needle)||hex(a).toLowerCase().includes(needle)))
}
let rowHeight=30
function refreshTable(){
 const deck=fold?origin:A
 activeRows=deck.filter(match)
 $('count').textContent=`${fold?'静态 PC':'动态步骤'}　${num(activeRows.length)} / ${num(deck.length)}`
 if(tab)return
 rowHeight=parseInt(getComputedStyle(document.documentElement).getPropertyValue('--row'))
 const scroll=$('scroll'),at=activeRows.findIndex(x=>fold?x.pc===A[idx].pc:x.i===idx)
 $('spacer').style.height=(activeRows.length*rowHeight)+'px'
 if(at<0)scroll.scrollTop=0
 else if(at*rowHeight<scroll.scrollTop||(at+1)*rowHeight>scroll.scrollTop+scroll.clientHeight)scroll.scrollTop=Math.max(0,(at-1)*rowHeight)
 drawRows()
}
function drawRows(){
 if(tab)return
 const y=$('scroll').scrollTop,h=$('scroll').clientHeight
 const a=Math.max(0,Math.floor(y/rowHeight)-4),end=Math.ceil((y+h)/rowHeight)+5
 $('spacer').innerHTML=activeRows.length?activeRows.slice(a,end).map((x,j)=>{
 const active=inst()&&(fold?x.pc===inst().pc:x.i===idx),r=x.regs
 const args=x.op==='MM'?`${x.words[6]>>>16&255} × ${x.words[4]&65535} · K${x.words[4]>>>16&255}块`:x.op==='VOP'?`${x.words[4]&65535} × ${x.words[4]>>>16}`:x.comment
 const data=[fold?'·':x.i+1,x.pc,lid(x.layer),label(x.kind),x.op,x.sub||'—',args,address(x.read),address(x.write),x.unit,x.deps.length?x.deps.map(v=>'#'+(v+1)).join(' '):'—']
 const titles=[x.loop?'LOOP PC '+x.loop[0]+' · 第 '+x.loop[1]+' 轮':'',x.comment,'',O[x.kind].cn,'','','',x.read.map(fmtAccess).join('\n'),x.write.map(fmtAccess).join('\n'),'','WAITC '+x.wait+' · '+data[10]]
 return `<div class="columns tr ${active?'on':''}" data-i="${x.i}" style="top:${(a+j)*rowHeight}px">${data.map((t,j)=>`<span class="${j===3?'opname':''}" title="${esc(titles[j]||t)}">${j===9?chip(x.unit):j===5?`<b style="color:${color(x.unit)}">${esc(t)}</b>`:esc(t)}</span>`).join('')}</div>`
 }).join(''):`<p class="muted" style="padding:10px 18px">${['mask','split'].includes(kind)?'此处只改变有效范围或视图，没有独立 PC。':'当前条件下无指令。可清除筛选，或查看右侧说明。'}</p>`
}
function links(items){return items.map(i=>`<button class="mono" data-i="${i}">#${i+1} · ${opname(A[i])}</button>`).join('')||'无'}
function sample(x){
 const a=S?.[x.i]
 return a?`<p><b>实权重 ISA · 首元素</b>　<code>${x.op==='VOP'?['A','B'].map((k,i)=>a[i]==null?'':k+' = '+fmt(a[i])).join('　'):''}　→ Y = ${fmt(a[2])}</code>　<span class="sub">${x.op==='MM'?'只保留首个输出值':'归约结果依赖整行，B 可来自立即数'} · FP32 显示取 7 位有效数</span></p>`:''
}
function dep(x){
 const preceding=A.slice(Math.max(x.i-5,0),x.i)
 const possible=preceding.filter(a=>!x.raw.includes(a.i)&&!x.deps.includes(a.i)&&a.unit!==x.unit&&!['SEQ'].includes(a.unit)&&x.unit!=='SEQ')
 return `<h4>依赖与顺序 · 逻辑步骤</h4>${strip(x,A,P)}<div class="wrap">${[...preceding,x,...A.slice(x.i+1,x.i+5)].map(a=>`<button data-i="${a.i}" class="${a===x?'on':''}">${chip(a.unit)} #${a.i+1} · ${opname(a)}</button>`).join('')}</div>
 <div class="wrap"><b>WAITC / 寄存器约束</b>${links(x.deps)}</div>
 <div class="wrap"><b>本步数据写入者 RAW</b>${links(x.raw)}</div>
 <div class="wrap"><b>后继引用</b>${links(succ[x.i])}</div>
 <div class="wrap"><b>邻近异单元且无直接边</b>${links(possible.map(a=>a.i))}</div>
 <p class="muted">仅供排查重叠机会。仍须检查间接依赖、WAR / WAW、单元队列、TMEM 端口、访存可见性与回压。跨 token 输入无本步生产者。</p>`
}
function memory(x){
 return `<div class="charts">${['read','write'].map((v,j)=>`<div class="block"><h3>${j?'写入目的':'读取来源'} · ${num(x[v].reduce((s,r)=>s+r[2],0))} B</h3>${x[v].map(([s,a,n],i)=>`<div class="hrow"><button data-hw="${s}">${chip(s)}</button><code>${hex(a)} (${a})</code> · ${num(n)} B　${s==='ACT'?'A8 码与尺度':s==='TMEM'?'FP32':x.op==='MM'||x.op==='QST'?i===0?'码':'尺度':x.kind.startsWith('history')?'卷积环':'数据'}</div>`).join('')||'无外显存储访问'}</div>`).join('')}</div>
 <p>DDR 是字节地址，TMEM 是 32 位字索引，ACT 是块号。首地址与逻辑载荷不能推导连续范围，步长、广播、分块和转置见指令解析。</p>${sample(x)}`
}
function topLine(x){return `<div class="hrow"><b>${lid(x.layer)} · ${label(x.kind)}</b>${chip(x.unit,opname(x))}<code>PC ${x.pc}　步骤 ${x.i+1}　${x.loop?'LOOP '+x.loop[0]+' 第 '+x.loop[1]+' 轮':''}</code><div class="grow"></div><button class="minor" data-open="fields">完整 256 位解析 ↗</button></div>`}
function inspect(){
 const el=$('inspect'),x=inst()
 if(!x){el.textContent='该节点没有独立指令。';return}
 el.innerHTML=topLine(x)+(tab===1?sample(x)+'<div id="code"></div>':tab===2?dep(x):memory(x))
 if(tab===1)decode($('code'),x)
 el.scrollTop=0
}
function setTab(t){
 tab=t;all('#tabs button').forEach((b,i)=>b.classList.toggle('on',i===tab))
 for(const a of ['filters','table'])show(a,!tab)
 show('inspect',!!tab);if(B===-1){B=0;resize()}
 if(tab)inspect();else refreshTable()
}
function modal(title,html){
 stop();$('pt').textContent=title;$('body').innerHTML=html;$('body').scrollTop=0
 if(!$('pop').open)$('pop').showModal()
 icons()
}
function close(){$('pop').close()}
function fields(){
 const x=inst();if(!x)return
 modal(`${lid(x.layer)}　/　${label(kind)}　/　PC ${x.pc}　·　动态 #${x.i+1}`,
 `<div class="wrap"><button data-open="op">↖ 高级算子</button><button data-open="list">汇编列表</button><button class="on">机器码</button><button data-i="${idx-1}" ${idx===0?'disabled':''}>← 上一条</button><button data-i="${idx+1}" ${idx===A.length-1?'disabled':''}>下一条 →</button></div><p class="stepHint">${esc(positionHint(x))}</p>${sample(x)}<div id="bigCode"></div><p class="sub">${evidencePath(x)}</p>${memory(x).split('<p>DDR')[0]}${dep(x)}`)
 decode($('bigCode'),x)
}
const labNames={rope:'RoPE',norm:'RMSNorm',swiglu:'SwiGLU',softmax:'Online Softmax',conv:'七抽头卷积',mm:'矩阵乘法'}
function openLab(name){
 const dest={rope:'ropeQ',norm:'opNorm',swiglu:'silu',softmax:'softmax',conv:'conv',mm:'inProj'}
 modal('算子实验室 · 教学数据',`<div class="wrap">${Object.entries(labNames).map(([k,t])=>`<button data-lab="${k}" class="${k===name?'on':''}">${t}</button>`).join('')}<div class="grow"></div><button data-go="${O[kind].lab===name?kind:dest[name]}">定位到真实指令 ↗</button></div><div id="demo"></div>`)
 lab($('demo'),O[kind].lab===name?kind:name,{kind,pos:P.pos,layer,type:man.layers[layer],format:P.variant,rope:man.rope,renderMath:(el,t)=>katex.render(t,el,{throwOnError:false})})
}
function network(l=layer){
 l=Math.max(0,Math.min(23,l));const type=man.layers[l]
 const link=(k,l)=>`<button data-net="${l}" data-k="${k}">${label(k)}</button>`
 modal('模型结构　/　24 层稠密语言主干',`<div class="sub">Hidden 2,048　·　FFN 7,680　·　16 Q / 4 KV × 128　·　词表 128,000　·　卷积核 7　·　演示上下文 128</div>
 <div class="io">PC　${link('tokenizer',-1)} → ${link('embedding',-1)}　或　${link('vision',-1)} / ${link('audio',-1)} → ${link('projector',-1)} → ${link('input',-1)}</div>
 <div class="layergrid">${man.layers.map((t,i)=>`<button style="--c:var(--${lcolor(t)})" data-block="${i}" class="${i===l?'on':''}">${lid(i)}　${layerName(t)}</button>`).join('')}</div>
 <div class="io">PL　${link('finalNorm',24)} → ${link('lmHead',24)}　→　PC　${link('sampling',24)} → ${link('audioOut',24)}</div>
 <div class="hrow"><h3>${lid(l)} · ${layerName(type)} Block</h3><span class="sub">选择节点定位指令。蓝色为残差，紫色为门控，绿色为相位或状态。图表示数据依赖。</span></div><div class="diagram" data-net="${l}">${modelGraph(type,l===layer?kind:'')}</div>`)
}
function stats(){
 const by=f=>Object.entries(collect(A,f)), t=P.stats
 function bars(title,pairs,id){
 const max=Math.max(...pairs.map(pair=>pair[1]))
 return `<div class="block"><h3>${title}</h3>${pairs.map(([k,n])=>`<button class="bar" data-stat="${id}" data-val="${k}" style="--c:${color(units[k]||k)}"><span>${id==='fl'?lid(+k)+' '+layerName(man.layers[k]):k}</span><i style="width:${100*n/max}%"></i><b>${num(n)}</b></button>`).join('')}</div>`
 }
 const io=(dir,name)=>A.reduce((s,x)=>s+x[dir].filter(r=>r[0]===name).reduce((n,r)=>n+r[2],0),0)
 const size=(names,idx)=>A.filter(x=>x.op==='MM'&&names.includes(x.kind)).reduce((n,x)=>n+(x.read.filter(a=>a[0]==='DDR')[idx]?.[2]||0),0)
 const mat=uniq(A.map(x=>x.kind)).filter(k=>!['pv','qk'].includes(k))
 const memoryRows=['DDR','TMEM','ACT'].map(s=>[s,num(io('read',s))+' / '+num(io('write',s))+' B'])
 const state=(...k)=>A.filter(x=>k.includes(x.kind)).flatMap(x=>[...x.read,...x.write]).reduce((n,a)=>n+(a[0]==='DDR'?a[2]:0),0)
 const peak=Math.max(...A.filter(a=>a.op==='QACT').map(a=>(a.words[2]>>>8&255)+(a.words[2]>>>16)))
 modal('场景统计 · pos '+P.pos+' / '+$('variant').selectedOptions[0].text,`<div class="wrap">${chip('SEQ',t.size+' 静态指令')}${chip('VPU',t.instructions+' 动态步骤')}${chip('DDR',num(t.ddr_bytes)+' B DDR')}<span class="sub">点击任意柱形筛选轨迹，各图独立归一。</span></div>
 <div class="charts"><div>${bars('执行单元 · 动态指令',by(x=>x.unit),'fu')}${bars('Opcode',by(x=>x.op),'fo')}${bars('VOP 子功能',Object.entries(collect(A.filter(x=>x.sub),x=>x.sub)),'fs')}</div>
 <div><div class="block"><h3>读 / 写 · 逻辑载荷</h3>${rows([...memoryRows,['权重 / 尺度',num(size(mat,0))+' / '+num(size(mat,1))+' B'],['KV 读写',num(state('kv','qk','pv'))+' B'],['历史读写',num(state('historyLoad','historyStore'))+' B'],['IMEM',t.size+' / 4096 条'],['TMEM',num(t.tmem_peak_words)+' / 65,536 字'],['ACT',peak+' / 128 块 · QACT 写址上界']])}<p class="sub">ACT 上界按块索引求值，不计 PAIR 的复制行。逻辑载荷不含 AXI 对齐、重放或等待。无 RTL 周期与实板吞吐。</p></div>${bars('按层分布',by(x=>x.layer).sort((a,b)=>+a[0]-b[0]),'fl')}</div></div>`)
}
function about(){
 modal('数据来源与回放边界',`<h3>LiquidAI / LFM3-Omni-2B　·　ZCU102 设计映射</h3>
 ${rows([['固定版本',man.commit],['当前程序',P.stats.program_sha256],['WAITC',P.stats.wait_sha256],['适配',man.adapter_sha256],['工作负载','16 个输入 token · 3 个输出 token · batch = 1'],['历史输出',man.generated.join(' → ')],['本步证据',$('evidence').textContent]])}
 <div class="block"><p>TextImage.compile / text_step 生成机器码。Slice.step 驱动寄存器和 LOOP 展开，数值运算由独立的 W8 实权重模拟核对。点击指令可查看首元素与依赖。</p><p>原始 W8 的位置 0–17 具备数值样本，精简版对照见优化分析。混合 W4F 和位置 127 仅展示编译与控制轨迹。位置 127 独立于前 18 步。</p>
 <p>高亮表示指令触及的模块。信息来自 Spec v2 与固定版 RTL，系统图描述部署分工。没有接入 FPGA。播放、读写阶段与依赖展示均无物理时间标尺。</p><p>地址前缀 D / T / A 对应 DDR 字节、TMEM 字、ACT 块。层号、PC、位置起于 0，界面动态序号起于 1。</p></div>`)
}

function stop(){if(timer){clearInterval(timer);timer=null;$('play').innerHTML=icon('play');icons()}}
function advance(sign=1,grain=$('grain').selectedIndex){
 const x=A[idx]
 if(!x)return
 if(grain===3){
   phase+=sign
   if(phase>=0&&phase<4){svg();return}
   phase=sign===1?0:3
   return jump(idx+sign,true)
 }
 let i=idx+sign
 while(A[i]&&grain&&A[i].layer===x.layer&&(grain===2||A[i].kind===x.kind))i+=sign
 if(sign===-1&&grain&&A[i])while(A[i-1]?.layer===A[i].layer&&(grain===2||A[i-1].kind===A[i].kind))i--
 jump(i)
}
function play(){if(timer)return stop();if(idx===A.length-1)jump(0)
 $('play').innerHTML=icon('pause');icons();timer=setInterval(()=>advance(),850/+$('speed').value)}
function resize(){
 const s=$('layout').style
 for(const [id,key,v,open]of [['left','--left',L,'showLeft'],['right','--right',R,'showRight']]){
  s.setProperty(key,v===-1?'0px':v?v+'px':'');$(id).style.visibility=v===-1?'hidden':'';show(open,v===-1)
 }
 s.setProperty('--bottom',B===-1?'calc(var(--cap) + 2px)':B?B+'px':'')
 requestAnimationFrame(()=>{if(P)refreshTable()})
}
function events(){
 on('tree',e=>{
  const b=e.target.closest('button[data-l]');if(!b)return
  const l=+b.dataset.l
  if(b.dataset.k){pick(l,b.dataset.k);return}
  if(expanded.has(l))expanded.delete(l);else expanded.add(l)
  tree()
 })
 $('q').oninput=()=>tree();on('clear',()=>{$('q').value='';tree(true)})
 on('cases',()=>openLab(O[kind].lab||'rope'))
 on('about',about);on('stats',stats);on('network',()=>network());on('work',()=>{L=R=B=0;resize();fit();setTab(0);pick(layer,kind)})
 function comparison(t){modal('架构优化分析 · 证据对照','');bench($('body'),{pos:P.pos,layer,tab:t,selectKind:goKind,selectUnit:u=>{close();showUnit(u)}})}
 on('bench',()=>comparison('opt'));on('compare',()=>comparison('isa'))
 on('close',close);on('pop',e=>{if(e.target===$('pop'))close()})
 on('back',()=>pick(layer,kind))
 for(const id of ['details','body','inspect'])$(id).addEventListener('click',e=>{
  const io=e.target.closest('[data-rtl]')
  if(io){
   const draw=()=>{if($('pop').open)fields();else inspect()}
   if(io.dataset.rtl==='remove'){detach();draw();return}
   const choose=document.createElement('input')
   choose.type='file';choose.accept='.json'
   choose.onchange=async()=>{if(!choose.files.length)return
     try{await readTrace(choose.files[0],P,A);draw()}
     catch(e){io.parentNode.querySelector('.sub').textContent='导入失败 · '+e.message}}
   choose.click();return
  }
  const el=e.target.closest('[data-i],[data-hw],[data-go],[data-open],[data-lab],[data-block],[data-net],[data-kind]')
  if(!el||el.closest('.bench,.lab'))return
  const d=el.dataset
  if(d.i!=null){stop();jump(+d.i);if($('pop').open)fields()}
  if(d.hw){close();showUnit(d.hw)}
  if(d.go)goKind(d.go)
  if(d.open==='fields')fields()
  if(d.open==='op'||d.open==='list'){const pos=idx;close();unit='';pick(layer,kind);jump(pos);setTab(0);if(d.open==='op'){$('details').scrollTop=0;R=0;resize()}}
  if(d.lab)openLab(d.lab)
  if(d.block!=null)network(+d.block)
  if(d.kind||d.k){const l=+el.closest('[data-net]').dataset.net;close();pick(l,d.kind||d.k)}
 })
 $('body').addEventListener('click',e=>{const b=e.target.closest('[data-stat]');if(b)filterBy(b.dataset.stat,b.dataset.val)})
 on('scroll',e=>{const b=e.target.closest('[data-i]');if(!b)return;stop();jump(+b.dataset.i);fields()})
 $('scroll').onscroll=drawRows
 all('#tabs button').forEach((b,i)=>b.onclick=()=>setTab(i))
 const foldBy=b=>{fold=b;toggle('static',b);toggle('dynamic',!b);refreshTable();if(b)toast('按 PC 折叠 LOOP，地址与寄存器取第一次执行。')}
 on('static',()=>foldBy(true));on('dynamic',()=>foldBy(false))
 function filtered(){
  stop();unit='';sticky=false;setTab(0);let a=A.find(match)
  if(a)jump(a.i);else paint(true)
  tree(true)
 }
 for(const id of filters)$(id).onchange=filtered
 $('addr').oninput=filtered;on('unfilter',()=>{stop();unit='';sticky=false;clearFilters();paint(true)})
 $('jump').onkeydown=e=>{if(e.key!=='Enter')return
  const t=e.target.value.trim(),n=Number(t.replace(/^pc:?\s*/i,''))
  const i=/^pc/i.test(t)?origin[n]?.i:n-1
  if(!A[i])return toast('未找到该步骤或 PC')
  stop();jump(i);e.target.value=''}
 const mode=p=>load(p,P.variant)
 on('pf',()=>mode(15));on('dc',()=>mode(16))
 $('pos').onchange=e=>mode(+e.target.value)
 $('variant').onchange=e=>{const v=e.target.value;let p=P.pos
 if(!man.variants[v].includes(p)){p=15;toast('当前配置仅有 0、15、16，已切到 pos 15。')}load(p,v)}
 on('play',play);on('next',()=>{stop();advance()});on('prev',()=>{stop();advance(-1)})
 on('reset',()=>{stop();$('q').value='';sticky=true;clearFilters();expanded.clear();jump(0);fit();setTab(0)})
 on('nextop',()=>{stop();advance(1,1)});on('nextlayer',()=>{stop();advance(1,2)})
 $('grain').onchange=()=>{phase=$('grain').selectedIndex===3?0:-1;svg()}
 $('speed').onchange=()=>{if(timer){stop();play()}}
 $('seek').oninput=e=>{stop();jump(+e.target.value)}
 on('theme',()=>{const dark=document.documentElement.classList.toggle('dark');$('theme').innerHTML=icon(dark?'sun':'moon');icons()})
 on('full',async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}catch{toast('浏览器未允许全屏，可使用 F11。')}})
 on('sys',()=>{sys=true;fit();svg()});on('pl',()=>{sys=false;fit();svg()})
 on('focus',()=>{if(focus)fit();else{focus=true;svg()}})
 on('fit',fit);on('out',()=>zoom(.85));on('in',()=>zoom(1.18))
 on('closeLeft',()=>{L=-1;resize()});on('closeRight',()=>{R=-1;resize()})
 on('showLeft',()=>{L=0;resize();tree(true)});on('showRight',()=>{R=0;resize()})
 on('closeDock',()=>{B=B===-1?0:-1;resize()})
 on('maxDock',()=>{B=B>0?0:Math.floor($('layout').clientHeight*.69);resize()})
 on('expand',()=>{const v=L===-1&&R===-1?0:-1;L=R=B=v;resize();fit()})
 let drag
 const cv=$('svg')
 cv.onpointerdown=e=>{if(e.button!==0)return;drag={x:e.clientX,y:e.clientY,tx,ty,u:e.target.closest('[data-unit]')?.dataset.unit};cv.setPointerCapture(e.pointerId)}
 cv.onpointermove=e=>{if(!drag)return;let dx=e.clientX-drag.x,dy=e.clientY-drag.y
 if(Math.hypot(dx,dy)<4&&!drag.moved)return;drag.moved=true;focus=false;toggle('focus',false)
 const ratio=Math.min(cv.clientWidth/880,cv.clientHeight/508);tx=drag.tx+dx/ratio;ty=drag.ty+dy/ratio;transform()}
 cv.onpointerup=()=>{if(drag&&!drag.moved&&drag.u)showUnit(drag.u);drag=null};cv.onpointercancel=()=>drag=null
 cv.onwheel=e=>{e.preventDefault();zoom(e.deltaY>0?.9:1.1)}
 for(const g of all('.grip'))g.onpointerdown=e=>{
  g.setPointerCapture(e.pointerId);const side=g.dataset.drag
  g.onpointermove=m=>{
   const max=window.innerWidth*.33
   if(side==='l')L=Math.min(max,Math.max(212,m.clientX-10))
   if(side==='r')R=Math.min(max,Math.max(240,innerWidth-m.clientX-10))
   if(side==='b')B=Math.min($('layout').clientHeight*.72,Math.max(150,$('layout').getBoundingClientRect().bottom-m.clientY))
   resize()}
  g.onpointerup=g.onpointercancel=()=>g.onpointermove=null
 }
 window.onresize=resize
 window.onkeydown=e=>{if($('pop').open||['SELECT','INPUT','TEXTAREA'].includes(e.target.tagName))return
  if([' ','ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();if(e.key===' ')play();else{stop();advance(e.key==='ArrowLeft'?-1:1)}}}
}
async function init(){
 icons()
 man=await file('manifest')
 const p=man.variants.original
 options('pos',Object.fromEntries(p.map(i=>[i,i===127?'127 · 边界':'pos '+i])))
 options('fl',Object.fromEntries(Array.from({length:26},(_,i)=>[i-1,lid(i-1)+' '+layerName(man.layers[i-1])])),'全部层')
 options('fk',Object.fromEntries(Object.keys(O).map(k=>[k,label(k)])),'全部算子')
 $('th').innerHTML=colNames.map(t=>'<span>'+t+'</span>').join('')
 events();await load(15,'original')
 document.body.dataset.ready='true'
}
init().catch(e=>{console.error(e);$('source').textContent='加载出错 · '+e.message;toast('请检查本地数据 · '+e.message)})
