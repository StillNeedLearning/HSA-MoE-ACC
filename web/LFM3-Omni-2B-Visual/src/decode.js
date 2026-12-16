// FeSens/openTPU d84db55 • opentpu/isa.py::Instr and docs/isa.md, AW=32.
// Decode the raw words independently of the compiler's display labels.
const names = {1:'HALT',2:'LI',3:'ADDI',4:'LOOP',16:'LD',17:'ST',32:'MM',33:'QACT',34:'QST',48:'VOP'}
const vops = 'ADD SUB RSUB MUL MAX MIN OUTER — COPY EXP2 RECIP RSQRT ABS FILL EXP2SUB LOG2 RSUM RMAX RSSQ RDOT ARGMAX SIGMOID SILU MAC'.split(' ')
const effects = ['A + B','A − B','B − A','A × B','max(A, B)','min(A, B)','外积更新','保留','A','2^A','1 / A','1 / √A','|A|','B','2^(A − B)','log₂(A)','行和 ΣA','行最大值','行平方和 ΣA²','行点积','行最大值及首个索引','1 / (1 + 2^(A × B))','A / (1 + 2^(A × B))','原值 + A × B']
const flags = {
  MM:['UNIT','ACC','RMAX','ASCALE','','','PAIR','RSC'],
  QACT:['ROW','CSCALE','RSCALE','DUP','QLO','QHL','QST'],
  QST:['ROW','HALF','QGRP','QCOL','','','','SLO'],
  VOP:['DSCALAR','DONE','FSUM'], HALT:['CHAIN']
}
const lo = w => w & 65535
const hi = w => w >>> 16
const hex = (w,n=8) => '0x'+w.toString(16).padStart(n,'0').toUpperCase()
const format = x => Number(x).toLocaleString('en-US')
const escape = s => String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')

export function fieldsOf(inst) {
  const w = Array.from(inst.words,x=>x>>>0), [ctrl,x,y,z,q,s,t,u] = w
  const [a,b,c,d] = [8,12,16,20].map(n=>(ctrl>>>n)&15)
  const opcode = ctrl&255, f = ctrl>>>24, op = names[opcode]
  const func = hi(t)&255, mode = (t>>>24)&3
  const name = op==='VOP' ? 'VOP.'+vops[func] : op
  const reg = r => r===0 ? 0 : inst.regs?.[r]
  const add = (r,v) => reg(r)==null ? null : (Number(reg(r))+v)>>>0
  const calc = (r,v) => `R${r} + ${v}${r&&reg(r)==null?'（寄存器未采集）':` = ${add(r,v)}`}`
  const tm = (r,v) => `T[${calc(r,v)}]`
  const mem = (r,v) => `DDR[${calc(r,v)}]${add(r,v)==null?'':' · '+hex(add(r,v))}`
  const tag = (flags[op]||[]).filter((n,i)=>n && (f&(1<<i)))
  if (op==='MM') tag.unshift('WF='+['W8','W4I','W4F','WNV'][(f>>>4)&3])
  const p = [`${name}  ·  flags ${hex(f,2)}${tag.length?'  ·  '+tag.join(' + '):'  ·  无附加标志'}`]
  let result
  switch (op) {
    case 'VOP': {
      const take = func===16 && !!(f&4)
      const useB = func<=6 || [13,14,19,21,22,23].includes(func)
      const immediate = add(d,u)
      const floatValue = immediate==null?'未知':new Float32Array(Uint32Array.of(immediate).buffer)[0]
      const modeLabel = ['逐元素 B[r,c]','每行一个 B[r]','每列一个 B[c]','标量立即数'][mode]
      const useI = mode===3 && useB
      result = take ? '取回 FSUM 暂存的行和' : 'D ← '+effects[func]
      p.push('目标 D  '+tm(a,x),func===13 || take?'未读 A':'源 A  '+tm(b,y),
        useB&&mode!==3?'源 B  '+tm(c,z):useI?'B 取 w7 标量，不读取 TMEM':'未读 B',
        `[15:0] rows = ${lo(q)}  ·  [31:16] cols = ${hi(q)}`,
        `[15:0] D 行步长 ${lo(s)}  ·  [31:16] A 行步长 ${hi(s)} 字`,
        `[15:0] B 步长 ${lo(t)} 字  ·  [23:16] ${func} ${vops[func]}  ·  [25:24] ${mode} ${useB?modeLabel:'未用'}`,
        func===20?'索引基址 '+calc(d,u):func===6?'列向量 '+tm(d,u):func===14&&f&4?'行和目的 '+tm(d,u):useI?`imm = ${calc(d,u)}  ·  FP32 = ${floatValue}`:'无立即数参与计算')
      break
    }
    case 'LD': case 'ST': {
      const read = op==='LD'
      result = read?'T[基址 + i] ← DDR[基址 + 4i]':'DDR[基址 + 4i] ← T[基址 + i]'
      p.push((read?'读 ':'写 ')+mem(a,x),(read?'写 ':'读 ')+tm(b,y),`n = ${z} 字  ·  ${format(4*z)} B  ·  0 ≤ i < n`)
      break
    }
    case 'MM':
      result = `ACT × 权重矩阵ᵀ${f&2?' + 原输出':''} → TMEM${f&4?'，另写行最大值':''}`
      p.push('码流 '+mem(a,x),f&8?'原结果缩放 '+tm(b,y):f&1?'单位尺度，跳过尺度读取':'尺度 '+mem(b,y),
        '输出 '+tm(c,z),`[15:0] N = ${lo(q)}  ·  [23:16] KB = ${hi(q)&255}  ·  [31:24] k0 = ${q>>>24}`,
        `码行步长 ${s} B  ·  分组行数 2^rd = ${2**d}`,
        `[15:0] 输出步长 ${lo(t)} 字  ·  [23:16] M = ${hi(t)&255}  ·  [31:24] ACT 起块 ${t>>>24}`,
        f&1?'不读常规尺度行':`尺度行步长 ${u} B`)
      break
    case 'QACT':
      result = `TMEM → 量化 → ACT 激活码与尺度${f&8?'，复制一份激活行':''}`
      p.push('源 '+tm(a,x),`[7:0] 行数 ${y&255}  ·  [15:8] ACT 起块 ${(y>>>8)&255}  ·  [31:16] KB = ${hi(y)}`,
        `源行步长 ${z} 字`,f&2?`列因子 T[${q} + c]`:'未启用列因子',f&4?`行因子 T[${s} + r]`:'未启用行因子')
      break
    case 'QST':
      result = 'DDR[dst + r × drs + c × es] ← 量化码，另写尺度'
      p.push('源 '+tm(a,x),'码 dst '+mem(b,y),'尺度 sdst '+mem(c,z),
        `[15:0] 行数 ${lo(q)}  ·  [31:16] KB = ${hi(q)}`,
        `源行步长 ${s} 字`,`目标行步长 drs = ${t} B`,`元素步长 es = ${u} B${u>1?' · 跨地址写入':''}`)
      break
    case 'LOOP':
      result='重复执行紧随其后的指令体，次数为 0 时跳过'
      p.push(`循环体 ${x} 条指令`,'重复次数 '+calc(a,y)); break
    case 'LI': case 'ADDI':
      result=`R${d} ← ${op==='LI'?x:calc(a,x)}`
      p.push(`立即数低 32 位 ${x}（有符号解释 ${x|0}）`,'AW=32，忽略高位'); break
    case 'HALT': result='停止当前 slice。读回 DDR 数据仍需检查板壳写回完成。'; break
    default: result='本示例未覆盖该编码'
  }
  return {name, result, words:w, meanings:p, ctrl:[['flags',31,24,f],['rd',23,20,d],['rc',19,16,c],['rb',15,12,b],['ra',11,8,a],['opcode',7,0,opcode]]}
}

// WAITC is an independent 64-bit program-order table, indexed by the static PC.
export function waitOf(raw) {
  if (raw==null || raw==='') return null
  const entry = BigInt('0x'+String(raw).replace(/^0x/i,''))
  const k = Array.from({length:7},(_,j)=>Number(entry >> BigInt(j*4) & 15n))
  const mask = Number(entry >> 32n & 0x7fffffffn)
  const vops = Array.from({length:31},(_,i)=>i+1).filter(r=>mask&(1<<(r-1)))
  return {entry,k,mask,vops,follow:Boolean(entry & (1n<<28n))}
}

function waits(inst, name) {
  const data = waitOf(inst.wait)
  if (!data) return '<p>该配置未提供 WAITC 表项。</p>'
  const {entry,k,mask,vops,follow} = data
  const labels=['DMA','MXU','QUANT','保留 0','COLL','权重等 DMA','权重等 QUANT']
  const requirements=k.flatMap((n,j)=>n?[`${j>=5?'权重读等':'等'} ${labels[j].replace('权重等 ','')} 倒数第 ${n} 条${follow&&j===4?'启动（需支持 FOLLOW）':'完成'}`]:[])
  if(vops.length) requirements.push('等 VOP 倒数第 '+vops.join('、')+' 条分别完成')
  const hint=['HALT','LOOP','ADDI','LI'].includes(name)?'控制指令不使用此表项。':requirements.length?requirements.join('。')+'。':'无显式等待项。执行仍受本单元顺序和接口回压约束。'
  return `<div class="dc-bar"><strong>WAITC · 独立 64 位表项</strong><code>${hex(entry,16)}</code></div>
    <div class="dc-counts">${labels.map((label,i)=>`<div class="${k[i]?'dc-lit':''}"><small>k${i} · ${label}</small><b>${k[i]}</b></div>`).join('')}</div>
    <p><code>vmask ${hex(mask)}　FOLLOW ${Number(follow)}</code>　${hint}</p>
    <div class="dc-note">低 28 位按每 4 位存 k0～k6。k0、1、2、4 对应顺序单元，k5、6 单独约束 MM 的权重读取。高字掩码第 r−1 位指定向前第 r 条 VOP。${name==='MM'?'常规依赖限制 release，权重准备可先行。':''}等待距离按同单元的动态指令计数，不能换算成周期。</div>`
}

export function decode(root, inst) {
  if (!inst.words || inst.words.length!==8) {
    root.textContent='此记录缺少完整的 8 个指令字。'
    return
  }
  const {name,result,words,meanings,ctrl}=fieldsOf(inst)
  root.innerHTML=`<section class="decode">
    <div class="dc-bar"><strong>${name}　·　${result}</strong><button type="button" data-radix aria-pressed="false">切换二进制</button></div>
    <div class="dc-bits">${ctrl.map(([field,hi,lo,value])=>`<div><small>${field} [${hi}:${lo}]</small><b>${hex(value,(hi-lo+1)/4)}</b></div>`).join('')}</div>
    <div class="dc-note">w0 控制字 · 高位在左。指令按 w0 至 w7 小端存放。DDR 按字节寻址，T 表示按 32 位字寻址的 TMEM，R0 恒为 0。</div>
    <div class="dc-overflow"><table><thead><tr><th>字</th><th>原始机器码 · 256 bit</th><th>字段与操作数</th></tr></thead>
    <tbody>${words.map((w,i)=>`<tr><td>w${i}</td><td><code data-word>${hex(w)}</code></td><td>${escape(meanings[i]||'未使用')}</td></tr>`).join('')}</tbody></table></div>
    ${waits(inst,name)}
    <div class="dc-note">依据　opentpu/isa.py · Instr.encode　/　opentpu/waits.py · vmask　/　docs/isa.md　·　d84db55</div>
  </section>`
  const btn=root.querySelector('[data-radix]')
  btn.onclick=()=>{
    const binary=btn.getAttribute('aria-pressed')!=='true'
    btn.setAttribute('aria-pressed',String(binary))
    btn.textContent=binary?'切换十六进制':'切换二进制'
    root.querySelectorAll('[data-word]').forEach((el,i)=>{
      el.textContent=binary?words[i].toString(2).padStart(32,'0').match(/.{8}/g).join(' '):hex(words[i])
    })
  }
}

