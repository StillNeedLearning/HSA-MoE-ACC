import {color} from './hardware.js'
// Records are local, optional and keyed by program, WAITC, position AND dynamic step.
const eventTypes=['start','ready','release','done','stall','replay','TMEM replay']
let attached=null
export async function readTrace(file,p,steps){
 if(file.size>8388608)throw Error('单个事件文件不能超过 8 MiB')
 const a=JSON.parse(await file.text())
 if(a.program_sha256!==p.stats.program_sha256||a.wait_sha256!==p.stats.wait_sha256||a.pos!==p.pos||a.variant!==p.variant)throw Error('程序、等待表或场景不一致')
 if(!Array.isArray(a.events)||!a.events.length||a.events.length>100000)throw Error('需要 1 至 100000 条事件')
 const map=new Map()
 for(const {step,pc,cycle,event} of a.events){
  if(!Number.isSafeInteger(step)||!steps[step]||steps[step].pc!==pc||!Number.isSafeInteger(cycle)||cycle<0||!eventTypes.includes(event))throw Error('无效的 step、PC、周期或事件类型')
  if(!map.has(step))map.set(step,[])
  map.get(step).push({cycle,event})
 }
 attached={map,p}
 return a.events.length
}
export function detach(){attached=null}
export function strip(x,a,p){
 const lo=Math.max(0,x.i-5),sub=a.slice(lo,x.i+6)
 const us=['SEQ','DMA','QUANT','MXU','VPU']
 const matrix=us.map(u=>`<div class="lane" style="--c:${color(u)}"><b>${u}</b>${sub.map(r=>{
 const state=x.i===r.i?'current':x.raw.includes(r.i)?'producer':x.deps.includes(r.i)?'dependency':''
 return r.unit===u?`<button data-i="${r.i}" class="${state}" title="#${r.i+1} · PC ${r.pc}">${r.sub||r.op}</button>`:`<i class="${r.i===x.i?'marker':''}"></i>`
 }).join('')}</div>`).join('')
 const events=attached?.p===p?attached.map.get(x.i):null
 return `<div class="order"><div class="legend"><span>逻辑顺序 →</span>${sub.map(r=>`<code>${r.i+1}</code>`).join('')}</div>${matrix}</div>
 <p class="sub">列为动态序号，各行是执行单元。实色为当前，实线框为数据来源，虚线框为其余直接等待项。无方块的格子不代表硬件空闲。</p>
 <div class="wrap"><button data-rtl="add">导入 RTL 事件</button>${attached?.p===p?'<button data-rtl="remove">卸载</button>':''}
 <span class="sub">${events?'用户导入 · 单时钟域 · 未核实来源':attached?.p===p?'此步骤无事件':'未载入实际周期'}</span>${(events||[]).slice().sort((a,b)=>a.cycle-b.cycle).map(e=>`<code>${e.cycle} · ${e.event}</code>`).join('　')}</div>`
}
