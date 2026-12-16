// Baselines and scope: LFM3-Omni-2B architecture spec v2, §1.2.
// Switching a proposal changes this explanation only, never the loaded ISA trace.
const count = x => x.toLocaleString('en-US')
const pct = (a,b) => ((1-b/a)*100).toFixed(1)+'%'
const url = new URL('../public/data/bench.json',import.meta.url)
const opts = [
  {
    name:'程序常驻', id:'E1', spec:'1', unit:'SEQ', kind:'lmHead', target:'LM Head',
    focus:'程序装载、位置参数与词表输出',
    question:'怎样减少同一请求内的重复 LOAD？',
    variants:[
      ['逐位置','编译验证','pos 固定 → LOAD + RUN → 下一映像','每步装入指令和 WAITC。按位置选择卷积历史长度、注意力范围和词表输出。'],
      ['常驻 Decode','ISA 功能验证','静态 Prefill → LOAD Decode → ARG + RUN','从已有六行历史的 Decode 步开始复用 IMEM，更新 pos，每步输出 logits。原型在位置 6、7、8 的有效状态与 logits 对齐。'],
      ['统一程序','ISA 功能验证','LOAD 一次 → pos / need_logits → RUN → LOOP 控制词表','切换 need_logits 控制词表分支，原型 8 步输入加 2 步 Decode 中有 7 步跳过词表。需要历史清零、掩码和覆盖全参数域的 WAITC。']
    ],
    evidence:'Spec v2 §1.2.1、§2 · 常驻原型依据文档历史记录。LOAD 为协议推算。',
    cost:'常驻路径处理固定 128 位置，短前缀可能多读无效状态。需额外核对 MIN、RMAX 和动态 LOOP 能力，不能沿用本页严格精简子集。'
  },
  {
    name:'混合 FP4', id:'E2', spec:'2', unit:'MXU', kind:'gate', target:'FFN 投影',
    focus:'FFN、Q/K/V/O、短卷积投影',
    question:'码流减半后，尺度占多少？',
    variants:[
      ['全 W8','ISA 功能验证','PS DDR · W8 → MM.WF=0 → MXU','每 128 个权重需要 128 B 码。每行有 FP32 行尺度，每 128 项再取 8 位指数差。'],
      ['混合 W4F','编译验证 · 短样例 ISA 功能验证','PS DDR · W4F + W8 → MM.WF=2 / 0 → MXU','主干投影每 128 项只读 64 B 码，另取行尺度、保留字及每块 32 位记录。注意力门控和 LM Head 保留 W8。激活仍为 INT8。']
    ],
    evidence:'ppa_revision_mm.json · 由 MM 重算有效码与尺度，不计 KV、总线填充、重放。profile_isa_fp4_probe.log · 两步贪心 ID 一致。',
    cost:'权重镜像从 1,752,720,512 B 减到 1,057,232,000 B。需核对码解包、组缩放开销和长文本质量，短样例不证明逐位等价。'
  },
  {
    name:'权重预取',id:'E2', spec:'2', unit:'MXU',kind:'down',target:'下投影',
    focus:'MM 码与尺度供给',
    question:'如何让 MXU 更少等待权重？',
    variants:[
      ['原队列','源码已实现','PS DDR → B 码 / A 尺度 → FIFO → MXU','MXU 已有独立码流和尺度队列。优先计数 FIFO 缺数、读响应停顿和在途峰值。'],
      ['加深预取','架构候选','同一 MM → 预留槽 → A/B 并发 → 配对 → 消费','按命令、输出行、K 块和代次配对。收到两路有效数据且下游接受后释放。先利用现有队列调节提前量，再评估双缓冲。']
    ],
    evidence:'rtl/mxu/otpu_mxu.sv · Spec v2 §4.3 · 架构示意',
    cost:'目标是隐藏等待，理论权重字节数不变。额外缓冲竞争 BRAM，需在 DDR 回压下验证乱序返回和复位清空。'
  },
  {
    name:'多行 Prefill',id:'E3', spec:'3',unit:'MXU',kind:'up',target:'上投影',
    focus:'输入投影和稠密 FFN',
    question:'一份权重流可以服务多少个输入位置？',
    variants:[
      ['R = 1','ISA 功能验证','单行 QACT → MM → 逐位置提交','batch=1，每次装入一个输入位置的激活，下一步重新读取主干矩阵。'],
      ['R = 2','架构候选','两行 QACT → MM(M=2) → 因果顺序提交','优先检查每行仅看到过去及当前 KV，卷积能读取组内已算出的历史。最后一个有效位置单独做词表投影。'],
      ['R = 4','架构候选','四行 QACT → MM(M=4) → 尾组 2+1','MCOLS=4。末组若剩 3 个位置且无三行程序，则拆为 2+1。状态需要按有效行提交，不能让补齐行写入。']
    ],
    evidence:'Spec v2 §1.2.3 · INT8 下 16 个输入位置，仅计算主干加一次词表投影的矩阵码与尺度。',
    cost:'以每组只读一遍主干权重为前提，TMEM 和 ACT 活跃分配会增加。该估算不含 KV、卷积历史及程序切换，不能当作首 token 加速比。'
  },
  {
    name:'历史预读',id:'E3',spec:'3',unit:'DMA',kind:'historyLoad',target:'历史读取',
    focus:'短卷积输入投影、历史 LD',
    question:'DMA 能否在输入投影期间提前读历史？',
    variants:[
      ['原始顺序','ISA 功能验证','MM → B × X → ST → 历史 LD','按需读取历史。第一层先算当前 B × X，再写入历史环，卷积逐项累加。'],
      ['前移两行','ISA 功能验证','MM → LD → LD → B × X → ST','MM 发射后先读最近两行有效历史，保留原累加顺序。pos=7、15、16 的 ISA 对照逐字节一致。']
    ],
    evidence:'arch_isa_exploration.json · hoist_isa、first_layer_issue_sample。下方 PC 为静态程序位置。',
    cost:'相同的指令数和历史读量，额外占用 24 KiB TMEM。要用 RTL 或实板验证 DMA 与 MXU 是否真正重叠。'
  },
  {
    name:'算子融合',id:'F', spec:'4',unit:'VPU',kind:'mul',target:'SwiGLU 乘积',
    focus:'SwiGLU 尾部、RMSNorm、在线 Softmax',
    question:'中间结果必须写回 TMEM 吗？',
    variants:[
      ['分步','ISA 功能验证','VOP.MUL → TMEM → QACT → ACT','SwiGLU 乘积先写后读。RMSNorm 的行列缩放可由 QACT 完成，不能重复计入融合收益。'],
      ['直通','架构候选','VPU → 标签 / 行缓冲 → QUANT → ACT','先保持 TMEM 写可见，避免一次回读。只有无其他读者且定义了新语义后才能再省一次写。量化必须等到整行范围确定。'],
      ['FSUM 配对','编译验证','EXP2SUB.FSUM → P 可先量化 → RSUM.FSUM','pos=63 的编译记录有 44 组生产与取回。RSUM.FSUM 确认行和，无需重新扫描 P。该路径属于已有 VPU 选件，基线未启用。']
    ],
    evidence:'Spec v2 §1.2.4、§4.7 · 优化分析 §5 · arch_isa_exploration.json',
    cost:'VPU 与 QUANT 之间必须传递行、块和任务标签，核对反压、原行重放与异常取消。SWIGLU_Q、NORM_Q、SMX_UPDATE 均为候选。'
  },
  {
    name:'DSP 打包',id:'D',spec:'5',unit:'MXU',kind:'gate',target:'门控投影',
    focus:'矩阵乘的解码、分组乘加和缩放',
    question:'同一激活能否并行处理两行权重？',
    variants:[
      ['WG = 1','源码已实现','MM → 解码 → 独立乘加 → 缩放','当前每个权重组只含一行。MM.PAIR 在 4 位权重下复用计算列，处理相邻 K 块。'],
      ['WG > 1','架构候选','两行码 → 保护位打包 → DSP48E2 → 解包 → 分行缩放','两路解码后的有符号权重共享一份激活。需要为组累加保留符号和进位空间，解包后独立应用每行尺度。']
    ],
    evidence:'Spec v2 §1.2.5、§4.6 · otpu_tech_dsp.sv · 架构示意',
    cost:'当前 D=128、CB=64 不满足分组路径要求的 D=CB。先适配分组供数，再对比单位 DSP 吞吐、布线后频率和 DDR 断流。'
  },
  {
    name:'状态优化',id:'S',spec:'6',unit:'QUANT',kind:'kv',target:'KV 追加',
    focus:'K 行、V 转置写入与七抽头短卷积',
    question:'哪些状态适合放到片上？',
    variants:[
      ['DDR 状态','ISA 功能验证','QST → DDR → MM　/　LD → VOP → ST','K 按位置追加，V 按转置步距写。卷积环存 B × X，以当前项和之前至多六行计算。'],
      ['片上窗口','架构候选','QST → 写合并 → KV 窗口 → MM','优先评估 V 零散写合并。记录物理槽、逻辑位置和代次，MM 须读到刚提交的 K/V；不命中仍访问 DDR。'],
      ['SCSTEP','待验证 · 架构候选','B × X → 片上历史 → 七抽头累加 → 提交环槽','候选指令需定义状态读写范围、提交和回退。环内保存 B × X，乘 C 后的输出不得充当历史。']
    ],
    evidence:'Spec v2 §1.2.6、§4.8 · 热窗口与 SCSTEP 为架构示意',
    cost:'首期仅 128 位置，小于 256 的滑窗长度。先量化跨层复用距离与 BRAM 竞争，再决定是否驻留。复位或会话切换必须失效旧状态。'
  }
]

const pathRow = (path,candidate) => `<div class="be-flow ${candidate?'be-candidate':''}">${path.split(' → ').map(step=>`<b>${step}</b>`).join('<i>→</i>')}</div>`
const metric = (a,b) => `<div><b>${a}</b><small>${b}</small></div>`

function facts(i, j, db, pos) {
  switch(i) {
    case 0:
      return metric([18,17,1][j]+' LOAD','协议推算 · IMEM 冷启动') + metric('18 RUN','16 个输入位置 + 2 步 Decode') +
        metric(count([4079,4080,4081][j]),'全量 logits 指令数 · 上限 4,096')
    case 1: {
      const p=db.weights[pos]?pos:16
      const [codes,scales]=db.weights[p][j]
      return metric(count(codes)+' B','矩阵码 · 样例 pos='+p) + metric(count(scales)+' B','尺度字段') +
        metric(count(codes+scales)+' B','MM 逻辑读取')
    }
    case 2:
      return metric('128 bit','双 HP · 每端口')+metric('1,024 bit','核侧 B 码流')+metric('256 bit','核侧 A 尺度 · WG=1')
    case 3: {
      const body=db.weights[7][0].reduce((a,b)=>a+b)
      const head=db.weights[15][0].reduce((a,b)=>a+b)-body
      return metric(16>>j,'主干权重流遍数 · 假设')+metric(count(head)+' B','末行词表投影')+
        metric((((16>>j)*body+head)/1e9).toFixed(2)+' GB','理论逻辑读取 · 十进制')
    }
    case 4: {
      const rec=db.hoist.find(e=>e.pos===pos)||db.hoist[2]
      const row=j?rec.hoist:rec.native
      return metric(count(row.peak)+' 字','TMEM 峰值 · pos='+rec.pos)+metric(count(rec.count),'动态指令')+
        metric(row.ops.join(' · '),'第 1 层片段 · PC 与操作码')
    }
    case 5:
      if (j===2) return metric('44','生产者 · pos=63')+metric('44','取回配对')+metric('CAPS2[16]','FSUM 能力位')
      return metric('768 × 4 B','每块乘积')+metric('240 块','24 层 × 10 块')+metric(j?'720 KiB':'0 B','理论可省回读 / token')
    case 6:
      return metric('D = 128','当前名义块长')+metric('CB = 64','当前存储接口参数')+metric(j?'WG > 1':'WG = 1',j?'需重构供数接口':'基线')
    case 7:
      return metric('11 层','6 全注意力 + 5 滑窗')+metric('4 × 128','KV 头数 × 头维')+metric('13 层','门控短卷积')
  }
}

function proposal(db, state, ctx) {
  const {index:i,variant:j}=state
  const item=opts[i]
  const [,status,flow,explanation]=item.variants[j]
  const candidate=status.includes('候选')
  const target=item.id==='F'&&j===2 ? ['softmax','在线 Softmax','VPU']:
    item.id==='S'&&j===2 ? ['conv','短卷积','VPU']:[item.kind,item.target,item.unit]
  return `<div class="be-grid">
    <nav aria-label="切换优化方向">${opts.map((v,n)=>`<button type="button" data-index="${n}" aria-pressed="${i===n}"><code>${v.id}</code>${v.name}</button>`).join('')}</nav>
    <article>
      <div class="be-caption">架构 Spec v2　§1.2.${item.spec}　/　${item.focus}</div>
      <h3>${item.question}</h3>
      <div class="be-variants">${item.variants.map(([name],n)=>`<button type="button" data-choice="${n}" aria-pressed="${n===j}">${n===0?'基线 · ':''}${name}</button>`).join('')}</div>
      ${pathRow(flow,candidate)}
      <p><b class="be-badge ${candidate?'be-dash':''}">${status}</b>${explanation}</p>
      <div class="be-metrics">${facts(i,j,db,Number(ctx.pos))}</div>
      <p><strong>取舍　</strong>${item.cost}</p>
      <div class="be-caption">${item.evidence}</div>
      <div class="be-foot">${ctx.selectKind?`<button type="button" data-op="${target[0]}">定位${target[1]} ↗</button>`:''}
        ${ctx.selectUnit?`<button type="button" data-unit="${target[2]}">查看 ${target[2]} ↗</button>`:''}</div>
    </article>
  </div>
  <div class="be-caption">切换仅更新本页方案说明。虚线为候选数据路径。所有统计均未采用 LFM3 实板耗时。</div>`
}

function comparison(db,pos) {
  const s=db.steps[pos], a=s.original,b=s.reduced
  const values=[
    ['Opcode / VOP 范围',`${db.registered_opcodes} / ${db.registered_vops} 已登记`,`${db.strict_opcodes.length} / ${db.strict_vops.length} 白名单`],
    ['PAIR · DSTEP · OUTER','开启','关闭'],
    ['静态指令 / 动态发射',count(s.size)+' / '+count(s.count)],
    ['程序与 WAITC 载荷',count(s.load)+' B'],
    ['TMEM 分配峰值',count(s.tmem)+' 字'],
    ['QACT.DUP 动态次数',count(a.qact_dup),count(b.qact_dup)],
    ['ACT 码写入',count(a.codes_bytes)+' B',count(b.codes_bytes)+' B'],
    ['ACT 尺度记录写入',count(a.scale_record_bytes)+' B',count(b.scale_record_bytes)+' B'],
    ['DDR 逻辑读写合计',count(s.ddr)+' B']
  ]
  const bytes=x=>x.codes_bytes+x.scale_record_bytes
  const stages=idx=>idx<15?'Prefill':idx===15?'首 token':'Decode'
  return `<article>
    <div class="be-pick"><h3>原始 ISA 与精简 ISA</h3>
    <select aria-label="选择 ISA 实验位置" data-pos>${db.steps.map(e=>`<option value="${e.pos}" ${e.pos===pos?'selected':''}>pos=${e.pos} · ${stages(e.pos)}</option>`).join('')}</select></div>
    <div class="be-caption">INT8 · 24 层 · batch=1 · 16 个输入位置 · 3 个输出 token · ${s.logits?'全量 logits 逐位一致':'当前步无 logits'}，KV 与卷积状态逐字节一致</div>
    <div class="be-metrics">${metric('18 / 18','ISA 状态一致')+metric('3 / 3','完整 logits 比对通过')+metric('−'+pct(bytes(a),bytes(b)),'该步 ACT 逻辑写入量')}</div>
    <div class="be-overflow"><table><thead><tr><th>比较项 · pos=${pos}</th><th>原始配置</th><th>精简配置</th></tr></thead>
    <tbody>${values.map(([label,x,y=x])=>`<tr><td>${label}</td><td>${x}</td><td class="${x!==y?'be-em':''}">${y}</td></tr>`).join('')}</tbody></table></div>
    <p>两个配置实际都用 10 种指令和 12 种 VOP。关闭 PAIR 后移除多余的 QACT.DUP 行副本，节省 ACT 写入。静态指令条数、动态发射数和外存逻辑载荷相同。RTL 资源与功耗仍待测。</p>
    <details><summary>指令类型、发射次数及实验摘要</summary>
      <p>${Object.entries(s.issued).map(([name,n])=>`${name} × ${n}`).join('　')}</p>
      <p>${Object.entries(s.vop).map(([name,n])=>`${name.toUpperCase()} × ${n}`).join('　')}</p>
      <p>生成 ID　${db.generated.join(' · ')}　/　禁止指令负例通过 ${db.negative_checks_passed} 项</p>
      <div class="be-hash">状态 SHA-256　${s.state}<br>WAITC SHA-256　${s.wait}${s.logits?'<br>logits SHA-256　'+s.logits:''}</div>
    </details>
    <div class="be-caption">来源　reduced_isa_comparison.json · 18 步真实权重 ISA 对照。另有 reduced_isa_position_sweep.json 各 256 组程序编译验证，覆盖 pos=0～127 的两种词表模式。pos=127 无真实权重 ISA 对照。</div>
  </article>`
}

let cache
export async function bench(root,ctx={}) {
  const state = {tab:ctx.tab==='isa'?'isa':'opt',index:0,variant:1,
    pos:Number(ctx.pos)>=0 && Number(ctx.pos)<18?Number(ctx.pos):16}
  const pane = document.createElement('section')
  pane.className='bench'
  pane.textContent='正在读取实验记录…'
  root.replaceChildren(pane)
  try {
    if (!cache) {
      const response=await fetch(url)
      if (!response.ok) throw Error(response.status)
      cache=await response.json()
    }
  } catch {
    pane.textContent='无法载入 public/data/bench.json。请检查本地 HTTP 服务和实验导出文件。'
    return
  }
  function draw() {
    pane.innerHTML=`<div class="be-tabs">${[['opt','优化方案 · 8'],['isa','原始 / 精简 ISA']].map(([t,title])=>`<button type="button" data-tab="${t}" aria-pressed="${state.tab===t}">${title}</button>`).join('')}</div>
      ${state.tab==='isa'?comparison(cache,state.pos):proposal(cache,state,ctx)}`
  }
  pane.onclick=e=>{
    const btn=e.target.closest('button')
    if (!btn) return
    const {tab,index,choice,op,unit}=btn.dataset
    if(tab) state.tab=tab
    else if(index!=null) {state.index=Number(index); state.variant=1}
    else if(choice!=null) state.variant=Number(choice)
    else if(op) return ctx.selectKind(op)
    else if(unit) return ctx.selectUnit(unit)
    else return
    const id=Object.keys(btn.dataset)[0]
    draw()
    pane.querySelector(`[data-${id}="${btn.dataset[id]}"]`)?.focus({preventScroll:true})
  }
  pane.onchange=e=>{
    if(!e.target.matches('[data-pos]')) return
    state.pos=Number(e.target.value)
    draw()
    pane.querySelector('[data-pos]').focus({preventScroll:true})
  }
  draw()
}

