// Operator descriptions are mathematical identities. Generated traces own PCs, counts and addresses.
const attn='isa_text.py · attention', conv='isa_text.py · convolution', step='isa_text.py · text_step',
  mlp='opentpu/kernels/mlp.py · _swiglu_down_loop', head='opentpu/llm/qwen3.py · _lm_head',
  ring='opentpu/llm/lfm2.py · _ring_rows', soft='opentpu/kernels/attention.py · _finish'
const tex=String.raw
const md='A8 × W8/W4F → FP32'
function op(cn,en,formula,shape,detail,tip,source,lab,state='无持久状态',precision='FP32'){
  return {cn,en,formula,shape,detail,tip,source,lab,state,precision}
}
function norm(cn,en,detail,source=step,h=2048,n=1){
  return op(cn,en,tex`y_i=x_i\,\gamma_i\,(\tfrac{1}{H}\sum_j x_j^2+\epsilon)^{-1/2}`,
    `[${n}, ${h}] → [${n}, ${h}]`,detail+' ε = 10⁻⁵。',
    '检查归一化结果的其他读者。只送入 QACT 时，优先折入行、列乘法。',
    source+' · opentpu/kernels/lib.py · rmsnorm','norm',`γ [${h}]`,'FP32 · 折入 QACT 时输出 A8 + 尺度')
}
function rope(side,n){
  return op(side+' 旋转位置编码',side+' · RoPE',
    tex`\binom{y_i}{y_{i+64}}=\begin{pmatrix}c&-s\\s&c\end{pmatrix}\binom{x_i}{x_{i+64}}`,
    `[${n}, 128] + 2 × [64] → [${n}, 128]`,
    'VPU 将头的前后半段配对，广播 cos 和 sin。两路乘积相减得前半，相加得后半。'+
      (side==='K'?'旋转后写入 K 缓存。':'旋转后量化，参加 QK 点积。'),
    '复用同一位置的相位表。若尝试跳过未旋转的通道，须复核分支与搬运成本。',
    'opentpu/llm/qwen3.py · _rope_padded → opentpu/kernels/lib.py · rope','rope','cos、sin · 各 64 个 FP32')
}
export const operators={
  input:op('输入向量装载','Input Load',tex`x\leftarrow \mathrm{DDR}[a_x]`,'[1, 2048] → [1, 2048]',
    '主机查嵌入表或提供已投影的媒体向量。DDR 中的当前向量由 LD 搬进 TMEM，作为首层残差起点。',
    '保留一次性权重装载，单步只替换输入和位置参数。','isa_text.py · TextImage.inputs → text_step','norm','输入区 8192 B'),
  opNorm:norm('算子前归一化','Operator RMSNorm','按当前 token 的 2048 个通道算均方根倒数，再乘逐列权重，供卷积或注意力投影。'),
  inProj:op('卷积输入投影','Input Projection','[B,C,X]=xW_{in}^{T}','[1, 2048] → [1, 6144]',
    'MXU 一次投影生成连续排布的 B、C 和 X，三个分支共享量化后的输入。',
    '利用投影执行窗口尝试提前取历史行。',conv,'mm','W [6144, 2048] + 尺度',md),
  split:op('三路切片','B / C / X Split','[B,C,X]=Y_{0:6144}','[1, 6144] → 3 × [1, 2048]',
    '编译期视图以列偏移 0、2048 和 4096 访问同一块投影结果，无独立切片指令。',
    '延长 C 分支的活跃期，避免过早覆盖。',conv,'conv','共享投影结果'),
  bx:op('历史特征乘积','B × X',tex`z_p=B_p\odot X_p`,'2 × [1, 2048] → [1, 2048]',
    'VPU 逐通道相乘，产物同时进入当前抽头和持久状态，历史槽不保存 C。',
    '比较当前抽头计算与状态写入是否可重叠。',conv,'conv','生成当前环行'),
  historyLoad:op('卷积历史读取','History Load',tex`r_j=1+((p-j)\bmod 7)`,'[14, 2048] → [min(p, 6), 2048]',
    '静态位置按滞后 1 至 6 读取有效主槽。缺少的早期历史项直接省略。',
    '前移 1～2 个 LD，记录额外 TMEM 峰值和实际等待。',ring,'conv','环状态 · 每行 8192 B'),
  historyStore:op('卷积状态写入','History Store',tex`r=1+(p\bmod7)`,'[1, 2048] → 1 或 2 行',
    '静态步写主行 r，r 小于 7 时另写镜像 r+7。行 0 保留给运行时位置寻址。',
    '仅在连续窗口读法也兼容时调整镜像。',ring,'conv','14 × 2048 个 FP32 / 层'),
  conv:op('七抽头短卷积','Short Convolution',tex`d_p=\sum_{j=0}^{\min(6,p)}z_{p-j}\odot h_{6-j}`,
    '≤7 × [1, 2048] → [1, 2048]','当前项先乘 h₆，历史项由近至远乘 h₅ 至 h₀，VPU 逐项加到同一个通道。',
    '比较历史预读和片上热窗口。SCSTEP 仍是扩展候选。',conv,'conv','h [7, 2048] + B×X 环'),
  convGate:op('短卷积输出门控','Convolution Gate',tex`u_p=d_p\odot C_p`,'2 × [1, 2048] → [1, 2048]',
    'C 直接乘延迟和，再送输出投影。这里没有额外的 Sigmoid。',
    '检查结果能否直送 QUANT，保留写回路径作对照。',conv,'conv','复用输入投影的 C'),
  outProj:op('输出投影','Output Projection','y=uW_o^T','[1, 2048] → [1, 2048]',
    '卷积门控结果或 16 个注意力头拼接后的向量经量化和矩阵乘，回到残差宽度。',
    '按层比较混合 FP4 的误差与供数停顿。','isa_text.py · convolution / attention','mm','W [2048, 2048] + 尺度',md),
  qProj:op('查询投影','Query Projection','Q=xW_Q^T','[1, 2048] → 4 × [4, 128]',
    'Q 权重按共享 KV 的查询组切片。每次 MXU 产生 512 个值，再按 4 个头解释。',
    '让下一组读取与当前头的归一化重叠。',attn,'mm','W [2048, 2048] + 尺度',md),
  kProj:op('键投影','Key Projection','K=xW_K^T','[1, 2048] → [4, 128]',
    '一次矩阵乘得到 4 个 KV 头的键，各头再独立归一化与旋转。',
    '检查 K 与 V 共享 ACT 输入的槽位寿命。',attn,'mm','W [512, 2048] + 尺度',md),
  vProj:op('值投影','Value Projection','V=xW_V^T','[1, 2048] → [4, 128]',
    'V 直接交给缓存追加路径。每头宽度与 D 相同，跳过额外补零。',
    '按实际突发效率评估转置 V 的写合并。',attn,'mm','W [512, 2048] + 尺度',md),
  gateProj:op('逐头门控投影','Head Gate',tex`g=\sigma(xW_g^T)`,'[1, 2048] → [16]',
    'MXU 用 INT8 权重为每个 Q 头产生一个标量。VPU 取 Sigmoid 后留给注意力输出。',
    '单独对照 VSIG 开关下的指令量和数值。',attn,'mm','W [16, 2048] + 尺度','A8 × W8 → FP32'),
  qNorm:norm('查询头归一化','Q Norm','每组有 4 个查询头，按每头的 128 个通道独立归约，交给 RoPE。',attn,128,4),
  kNorm:norm('键头归一化','K Norm','4 个键头独立归约，使用 K 自己的 γ，交给 RoPE。',attn,128,4),
  ropeTable:op('相位表装载','RoPE Tables',tex`(c_i,s_i)=(\cos\theta_i,\sin\theta_i)`,'2 × [64] → 2 × [64]',
    '主机按位置生成全注意力和滑窗两套 FP32 表。当前层加载对应的表，在 Q 与 K 各头间广播。',
    '比较跨层保留与重读 512 B 的代价。','isa_text.py · TextImage.phases / inputs','rope','两套相位表'),
  ropeQ:rope('Q',16),ropeK:rope('K',4),
  kv:op('键值缓存追加','KV Cache Append',tex`K[p,:]\leftarrow k,\quad V^T[:,p]\leftarrow v`,
    '每 KV 头 · 2 × [128] → 行 / 列','QST 将 K 按位置连续存放，V 沿位置轴转置存放。每头每个位置各保留一个 K 和 V 尺度。',
    '合并 V 零散写入，验证同一步 QST→MM 的可见性。','isa_text.py · attention → ol.kv_append','softmax','K、Vᵀ + KS、VS · 容量 128','FP32 → INT8 + FP32 尺度'),
  qk:op('查询与键点积','QK Scores',tex`S=QK^T\,\log_2(e)/\sqrt{128}`,'[4, 128] × [128, L] → [4, L]',
    '每组 4 个 Q 头读取同一 KV 头，L = pos + 1。缩放使后续 VPU 能用以 2 为底的指数。',
    '无显式掩码时复用 MM 的行最大值。','opentpu/kernels/attention.py · _scores','softmax','旋转后的 K 缓存 + 行尺度','A8 × K8 → FP32'),
  mask:op('注意力掩码','Attention Mask',tex`0\le j\le p,\quad j>p-W`,'当前有效长度 L = pos + 1',
    '静态步仅读有效前缀。滑窗 W=256 大于本配置容量 128，两种层均无需截去旧 token；全注意力不设 W。',
    '若改为固定宽度运行时块，先屏蔽无效列再取最大值。','opentpu/kernels/attention.py · _scores','softmax','静态前缀长度 · 无额外掩码张量'),
  softmax:op('在线归一化','Online Softmax',tex`P=2^{S-m'},\quad \ell'=2^{m-m'}\ell+\sum P`,'[4, L] → [4, L] + 行统计',
    '先更新行最大值 m′，再算未归一化权重 P 与分母。L ≤ 128，单头未跨越 256 列分块边界。',
    '先验证 FSUM 的生产与取回配对，再考虑专用块更新。',soft,'softmax','行最大值 m、分母 ℓ 和输出分子'),
  pv:op('注意力加权累加','PV Accumulation',tex`U'=2^{m-m'}U+PV`,'[4, L] × [L, 128] → [4, 128]',
    'P 先乘 V 的逐位置尺度，尾块补零到 128 后量化。MXU 读取转置 V 码，合并旧分子。分母使用未乘 V 尺度的 P。',
    '比较完整块折入 QACT 和尾块显式补零的流量。',soft,'softmax','Vᵀ + VS、分子 U','A8 × V8 → FP32'),
  attnGate:op('逐头输出门控','Attention Gate',tex`y_h=(U_h/\ell_h)\,g_h`,'4 × [4, 128] → [1, 2048]',
    '用行分母归一化分子，每头广播对应的 Sigmoid 门值，写入输出向量的对应片段。',
    '比较广播乘法与后续量化之间的中间量读写。',attn,'softmax','16 个门值与行分母'),
  postOpNorm:norm('算子后归一化','Post-Operator RMSNorm','卷积或注意力输出在回到残差支路前归一化，保留可加的 FP32 值。'),
  residual1:op('算子残差相加','Operator Residual',"x'=x+r",'2 × [1, 2048] → [1, 2048]',
    '输入残差加归一化后的算子输出，更新主干向量。','确认旧输入最后一次读完后再复用其位置。',step,'norm','原输入 x 与归一化结果'),
  ffnNorm:norm('前馈层前归一化','FFN RMSNorm','更新后的残差经归一化和量化，作为 Gate、Up 的共同输入。'),
  gate:op('前馈门投影','Gate Projection','G=xW_g^T','[1, 2048] → 10 × [1, 768]','按块读门投影权重，每块 768 个输出等待 SiLU。','交替使用 A/B 缓冲，与上一块激活重叠。',mlp,'swiglu','W [7680, 2048] + 尺度',md),
  up:op('前馈升维投影','Up Projection','U=xW_u^T','[1, 2048] → 10 × [1, 768]','与门投影共享激活输入，保存对应块用于逐元素乘法。','检查两个投影共享 ACT 时的释放顺序。',mlp,'swiglu','W [7680, 2048] + 尺度',md),
  silu:op('门激活','SiLU',tex`a=g\,\sigma(g)=g/(1+2^{-g\log_2 e})`,'每块 [1, 768] → [1, 768]',
    'VPU 用基础运算形成 Sigmoid 并乘回 g。目标具备 VSIG 时可使用复合子功能。','对照复合函数的精度和延迟。','opentpu/kernels/lib.py · silu','swiglu','Gate 当前块'),
  mul:op('逐元素门控','SwiGLU Product',tex`a=\mathrm{SiLU}(G)\odot U`,'每块 2 × [1, 768] → [1, 768]',
    'VPU 的门控乘积先到 TMEM，接着由 QUANT 按当前块量化，生成下投影输入。','评估 VPU→QUANT 直通，保留行最大值和回压。',mlp,'swiglu','SiLU、Up 当前块'),
  down:op('分块下投影','Down Projection',tex`y=\sum_{k=0}^9 a_k W_{d,k}^T`,'10 × [1, 768] → [1, 2048]',
    '第一块写初值，其余块用 MM.ACC 叠加到 FP32 输出。各块分别量化，改变块宽可能改变结果。','保持量化边界与累加顺序，比较权重供数等待。',mlp,'swiglu','W [2048, 7680] + 尺度',md),
  postFfnNorm:norm('前馈层后归一化','Post-FFN RMSNorm','对完整下投影输出归一化后再执行第二次残差加法。'),
  residual2:op('前馈残差相加','FFN Residual','x_{out}=x_{mid}+r_{ffn}','2 × [1, 2048] → [1, 2048]',
    '将归一化后的 FFN 输出并入中间残差，交给下一层或最终归一化。','确认残差寿命再尝试原址写回。',step,'norm','中间残差与归一化结果'),
  finalNorm:norm('最终归一化','Final RMSNorm','只在需要词表输出时执行。量化结果由词表各块共享。',head),
  lmHead:op('词表投影','LM Head',tex`\mathrm{logits}=xW_{\mathrm{emb}}^T`,'[1, 2048] → [1, 128000]',
    '词表使用与嵌入共享的模型权重，设备端按 INT8 打包，按词表行分块写回。前缀中间步可跳过。',
    '仅贪心输出时比较设备归约与 512000 B 全量回传。',head,'mm','W [128000, 2048] + 尺度','A8 × W8 → FP32'),
  control:op('控制与循环','Control Flow',tex`PC\to PC'`,'PC、寄存器 → 下一条指令',
    'SEQ 维护循环与地址推进。指令轨迹给出逻辑顺序，真实发射停顿要看 RTL。','核对 WAITC 覆盖范围及 LOOP 展开后的访存。','opentpu/compiler.py · trace_fit','mm','指令、寄存器与等待表','控制字')
}

// Separate synthetic lessons: no fake PC, elapsed time, or trace data.
const n=(x,d=4)=>Number.isFinite(x)?String(+x.toFixed(d)):x<0?'−∞':'∞'
const list=(m,fn)=>Array.from({length:m},(_,i)=>fn(i))
const sum=v=>v.reduce((a,b)=>a+b,0)
const vec=v=>v.map(x=>n(x)).join('　')
const even=x=>Math.abs(x%1)===.5 ? Math.round(x/2)*2 : Math.round(x)
const range=(id,label,v,min,max,step=1)=>`<label>${label}<output for="lab-${id}">${v}</output><input aria-label="${label}" id="lab-${id}" name="${id}" type="range" min="${min}" max="${max}" step="${step}" value="${v}"></label>`
const toggle=(id,label,on=false)=>`<label class="lab-check"><input name="${id}" type="checkbox" ${on?'checked':''}>${label}</label>`
const buttons=(id,pairs,val)=>`<div class="lab-options">${pairs.map(([k,v])=>`<button type="button" data-key="${id}" data-val="${k}" aria-pressed="${val==k}">${v}</button>`).join('')}</div>`
const stat=rows=>`<div class="lab-stats">${rows.map(([a,b])=>`<div><small>${a}</small><strong>${b}</strong></div>`).join('')}</div>`
const paths=rows=>`<ol>${rows.map(([a,b])=>`<li><b>${a}</b><span>${b}</span></li>`).join('')}</ol>`
const table=(head,rows)=>`<div class="lab-table"><table><thead><tr>${head.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(cell=>`<td>${cell}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`

function ropeLab(ctx,s){
  const slide=String(ctx.type).includes('sliding'),pos=Number(ctx.pos)||0
  s.theta=slide?10000:1000000
  return ['RoPE · 旋转一对通道',
    range('x','前半 x₁',1,-3,3,.05)+range('y','后半 x₂',.5,-3,3,.05)+
    range('pair','配对编号 i',6,0,63)+range('angle','手动角度 °',60,-180,180)+
    toggle('manual','使用手动角度',!pos),
    ()=>{
      const dim=s.theta===10000?64:32,t=s.pair<dim?pos*s.theta**(-s.pair/64):0
      const a=s.manual?s.angle*Math.PI/180:t,c=Math.cos(a),sn=Math.sin(a)
      const X=s.x*c-s.y*sn,Y=s.y*c+s.x*sn
      const l=Math.hypot(s.x,s.y),r=92/Math.max(.1,l)
      const ray=(x,y,id)=>`<g stroke="${id}" fill="${id}"><path d="M 130 117 L ${130+x*r} ${117-y*r}" stroke-width="3"/><circle cx="${130+x*r}" cy="${117-y*r}" r="4"/></g>`
      return buttons('theta',[[1e6,'全注意力 · θ₀ 10⁶'],[1e4,'滑窗 · θ₀ 10⁴']],s.theta)+
      `<div class="lab-pair"><div><svg viewBox="0 0 260 234" role="img" aria-label="旋转前后向量">
        <g fill="none" stroke="var(--line)"><circle cx="130" cy="117" r="92"/><circle cx="130" cy="117" r="46"/><path d="M14 117H246 M130 8V226"/></g>
        ${ray(s.x,s.y,'var(--lab-gold)')}${ray(X,Y,'var(--accent)')}</svg>
        <div class="lab-legend"><span>● 输入</span>　● 旋转后</div></div>
        <div><b>通道 ${s.pair} 和 ${s.pair+64}　·　pos ${pos}</b>
        <p>模型角度 ${n(t)} rad。${s.pair>=dim?'这对通道的频率置零，模型保持原值。':'位置乘以 θ₀ 的 −i/64 次幂。'}</p>
        <p>${s.manual?'手动':'当前模型'}角度 ${n(a)} rad<br>cos = ${n(c)}　sin = ${n(sn)}</p>
        <p>y₁ = ${n(s.x*c)} − (${n(s.y*sn)})<br>y₂ = ${n(s.y*c)} + (${n(s.x*sn)})</p>
        </div></div>`+
      stat([['输出 y₁',n(X)],['输出 y₂',n(Y)],['长度保持',n(l)]])+
      '<p>主机生成相位表，LD 搬入 TMEM。VPU 广播两张表，乘积在片上相减或相加，结果分送 QK 和 K 缓存。上图按长度缩放，仅表示数学关系。真实顺序及临时地址见指令面板。</p>'
    }]
}

function normLab(ctx,s){
  return ['RMSNorm · 行尺度与列权重',
    range('x','首个元素',2,-4,4,.1)+range('g','首列权重 γ₀',1.25,-2,2,.05)+toggle('fold','折入 QACT',true),
    ()=>{
      const a=[s.x,-1,.5,1.5],g=[s.g,1,.75,1.5],ss=sum(a.map(x=>x*x)),r=1/Math.sqrt(ss/4+1e-5)
      const y=a.map((x,i)=>x*r*g[i]),sa=Math.max(...y.map(Math.abs))/127,q=y.map(v=>even(v/sa))
      return stat([['RSSQ · 平方和',n(ss)],['均值 + ε',n(ss/4+1e-5,6)],['RSQRT · 行尺度',n(r)]])+
      table(['列','x','γ','x × r × γ','INT8 码','还原值'],a.map((x,i)=>[i,x,g[i],n(y[i]),q[i],n(q[i]*sa)]))+
      paths([['VPU','RSSQ → MUL(1/H) → ADD(10⁻⁵) → RSQRT。示例 H=4，实际主干 H=2048，每个 Q/K 头 H=128。'],
        [s.fold?'QACT 缩放':'独立结果',s.fold?'QUANT 读取原行、共享 r 与各列 γ，按 (x × r) × γ 缩放。可省完整归一化行的写回和重读。':'VPU 乘行、列尺度，生成 FP32 结果写回 TMEM，随后才量化。Q/K 还要旋转，残差要相加，不能一律折叠。'],
        ['ACT RAM',`按同一子块补零。Sₐ = max |y| / 127 ≈ ${n(sa,7)}，dₐ = 0。码和尺度供 MM 读取。`]])+
       '<p>这里只示范最近偶数舍入。完整 ISA 还依赖 FP32 逐步舍入、近似倒数与归约次序。</p>'
    }]
}

function swigluLab(ctx,s){
  return ['SwiGLU · 一块如何进入下投影',
    range('gate','门投影 G',1.5,-5,5,.05)+range('up','升维投影 U',1.2,-3,3,.05)+
    range('chunk','当前块 k',1,0,9)+toggle('fuse','候选直通量化'),
    ()=>{
      const g=s.gate,u=s.up,a=g/(1+Math.exp(-g)),z=a*u,sa=Math.max(1,Math.abs(z))/127
      const code=even(z/sa),old=s.chunk*.125,part=code*sa*.5
      return stat([['SiLU(G)',n(a)],['门控乘积',n(z)],['量化码',code],['累计值',n(old+part)]])+
        paths([['MXU',`2048 → 7680，按 10 块取对应的 G、U。当前列 ${s.chunk*768}～${(s.chunk+1)*768-1}，两次 MM 复用同一组 ACT 输入。`],
          ['VPU',`G × sigmoid(G) = ${n(a)}，再乘 U。基础链用负指数和倒数，开启 VSIG 可用 SILU 子功能。`],
          [s.fuse?'候选旁路':'TMEM',s.fuse?'乘积带行、块标签交给 QUANT。保留行缓冲，等 amax 确定后发布。下游不就绪必须暂停上游，原始轨迹不含该路径。':'乘积写回 TMEM 后由 QACT 重读。每块各 768 × 4 B，若无其他读者，直通最多省 6144 B 逻辑流量。'],
          ['QUANT',`假设同组另有元素绝对值 1，其余不大于 1，dₐ=0。Sₐ = ${n(sa,6)}，当前码还原为 ${n(code*sa)}。`],
          ['MXU',`单独看一个贡献，设对应权重为 0.5，其他贡献为零。${s.chunk?'MM.ACC 加旧值 '+n(old):'首块 MM 写初值'}，本块增量 ${n(part)}。`]])+
          '<p>可在处理第 k 块门控时准备下一块 Gate 和 Up。实际重叠取决于缓冲和等待条件。此处旧值按 k × 0.125 构造。</p>'
    }]
}

function softmaxLab(ctx,s){
  return ['在线 Softmax · 分母与分子同步更新',
    range('last','第 4 列得分',3,-3,6,.25)+range('valid','有效前缀',4,3,4)+
    toggle('multi','拆成两个教学块')+toggle('fsum','查看 FSUM 条件'),
    ()=>{
      const scores=[1,-1,0,s.last].map((x,i)=>i<s.valid?x:-Infinity),v=[.25,1,-.5,.75]
      let m=-Infinity,l=0,u=0
      const rows=(s.multi?[[0,1],[2,3]]:[[0,1,2,3]]).map((indices,k)=>{
        const mx=Math.max(...indices.map(i=>scores[i])),next=Math.max(m,mx),alpha=2**(m-next)
        const p=indices.map(i=>2**(scores[i]-next))
        m=next;l=alpha*l+sum(p);u=alpha*u+sum(p.map((a,j)=>a*v[indices[j]]))
        return [k,n(mx),m,n(alpha),vec(p),n(l),n(u)]
      })
      const p=scores.map(a=>2**(a-m)/l)
      return `<p>输入为已乘 log₂(e)/√128 的 QK 分数。下方按实数算一列 PV，便于看清归一化。此处不模拟 INT8 量化误差。</p>
        <div class="lab-bars">${p.map((x,i)=>`<div><small>K${i} · ${n(scores[i])}</small><i style="--size:${100*x}%"></i><b>${n(x*100,1)}%</b></div>`).join('')}</div>`+
        table(['块','块最大','新 m','旧块 α','P = 2ˢ⁻ᵐ','分母 ℓ','分子 U'],rows)+
        paths([['QK',s.valid===4?'未屏蔽的有效前缀可由 MM.RMAX 同时写行最大值。':'第 4 列已屏蔽。若显式 VOP.MIN 截断分数，须再用 VOP.RMAX 求最大值；静态步直接限长。'],
          ['VPU','α = 2^(旧 m − 新 m)。EXP2SUB 生成 P。ℓ ← αℓ + ΣP，初值 m=−∞、ℓ=0。'],
          [s.fsum?'可选 FSUM':'RSUM',s.fsum?'启用 FSUM（CAPS2 位 16）且二维块至少 64 列、至多 256 行并满足寻址条件时，EXP2SUB.FSUM 同时产行和，配对 RSUM.FSUM 按序取回，无二次归约。取回前不可读写该行和，HALT 前须取完。4 列教学向量不触发实际融合。':'基础序列由 RSUM 重读 P，生成分母增量。'],
          ['PV',`V = [${vec(v)}]。实际路径先乘 V 尺度，尾部补零再 QACT。MM 将量化结果乘转置 V 的码，U ← αU + PV。当前 U/ℓ = ${n(u/l)}，再乘头门值。`]])+
        '<p>当前轨迹最多 128 个位置，每个头只需一块，旧块校正没有非零历史。双块模式仅演示跨块公式。</p>'
    }]
}

function convLab(ctx,s){
  const slots=[0,1,6,7,8]
  s.pos=Number(ctx.pos)||0
  return ['短卷积 · 沿时间查看七个槽位',
    range('pos','位置 pos',s.pos,0,127)+range('gate','当前门 C',.75,-1,1,.05),
    ()=>{
      const p=s.pos,slot=p%7,cur=slot+1,write=slot===6?[cur]:[cur,cur+7]
      const z=t=>(t%5+1)*.5
      const recent=list(7,i=>p-(slot-i+7)%7)
      const row=mirror=>recent.map((t,i)=>{
        const key=i+1+7*mirror
        if(key===14)return '<div class="lab-cell empty">无镜像</div>'
        return `<div class="lab-cell ${t<0?'empty':t===p?'now':mirror?'':'past'}"><small>行 ${key}</small>${t<0?'—':'t'+t}</div>`
      }).join('')
      let acc=0
      const rows=list(7,j=>{
        const t=p-j,h=(7-j)/8
        if(t<0)return [6-j,'缺历史','—','—','跳过','—']
        const prod=z(t)*h;acc+=prod
        return [6-j,'t'+t,j?'LD 行 '+(t%7+1):'当前值',z(t)+' × '+h,n(prod),n(acc)]
      })
      return buttons('pos',slots.map(k=>[k,'pos '+k]),p)+
        `<p>投影输出 B、C、X。取一个通道，设 Bₜ = (t mod 5) + 1，Xₜ = 0.5。写入 zₜ = Bₜ × Xₜ，当前值 ${z(p)}。</p>
        <div class="lab-ring"><b>主行</b>${row(0)}<b>镜像</b>${row(1)}</div>
        <p>亮色表示本次写入行 ${write.join('、')}。${p>=7?'覆盖 t'+(p-7)+'，不再需要该历史。':'尚未发生覆盖。'}行 0 为暂存，行 7 无镜像。静态位置从主行读历史，当前值留在 TMEM。</p>`+
        table(['tap','位置','来源','z × h','MUL','累积值'],rows)+
        stat([['有效历史',Math.min(p,6)+' / 6'],['门控 d × C',n(acc*s.gate)],['输出投影','2048 → 2048']])+
        '<p>当前抽头为 h₆，依次加上有效历史直至 h₀。门控结果量化后送 MXU。运行时寻址模式另用 w=(p+1) mod 7 和镜像连续访问，不能直接照搬静态行地址。</p>'
    }]
}

// Two D=128 blocks. Each 32-lane group contains only one nonzero input.
// Power-of-two magnitudes make every generated activation code exact.
function mmLab(ctx,s){
  s.cell=0;s.block=0;s.group=0
  const init=/fp4|w4f/i.test(String(ctx.format))&&!['lmHead','gateProj'].includes(ctx.kind)
  return ['矩阵乘 · 从输出元素追到每个子块',toggle('fp','使用 W4F / E2M1',init)+toggle('tiny','降低第 2 块的权重尺度'),
    ()=>{
      const W=s.fp?11:16,f=Math.fround
      function calc(index){
        const j=Math.floor(index/3),col=index%3,sa=f((j?2:1)*f(1/127)),sw=s.fp?1/128:1/32
        let acc=0
        const blocks=list(2,k=>{
          const dw=k&&s.tiny?W-1:k+col
          const parts=list(4,g=>{
            const da=(g+2*k+j)%4,sign=(g+j)%2?-1:1
            const x=sign*(j?2:1)*2**-da,qa=sign*127
            const q=((3+col+k+g)%7+1)|((col+k+g)%3===1?8:0)
            const w=s.fp?[0,1,2,3,4,6,8,12][q&7]*(q&8?-1:1):((q&8)?-1:1)*(q&7)*11
            const m=s.fp?6+col+2*g:1,c=qa*w,sh=W-dw-da,term=sh<0?0:c*m*2**sh
            acc+=term
            return {x,qa,q,w,m,c,da,sh,term,acc}
          })
          return {parts,dw}
        })
        return {j,col,sa,sw,acc,blocks,y:f(f(f(acc)*sw)*f(sa*2**-W))}
      }
      const vals=list(6,calc),a=vals[s.cell],b=a.blocks[s.block],part=b.parts[s.group]
      return `<p>例取 M=2、N=3、K=256。点选输出 y[j,n]，再选 K 块与子块。每 32 项只有首项激活非零，便于手算。</p>
        <div class="lab-grid">${buttons('cell',vals.map((e,i)=>[i,`<small>y[${e.j}, ${e.col}]</small> ${n(e.y,6)}`]),s.cell)}</div>`+
        buttons('block',[[0,'K₀ · 0–127'],[1,'K₁ · 128–255']],s.block)+
        table(['子块','x','A8','w','c','m','dₐ','sh','贡献','48 位累计'],b.parts.map((e,i)=>[
          `<button type="button" data-key="group" data-val="${i}" aria-pressed="${i===s.group}">g${i}</button>`,
          e.x,e.qa,e.w,e.c,e.m,e.da,e.sh,e.term,e.acc
        ]))+
        paths([['QACT',`激活第 ${a.j} 行，Sₐ ≈ ${n(a.sa,8)}，dₐ = ${part.da}。x = ${part.x}，按子块尺度 Sₐ × 2⁻ᵈᵃ 量化为 ${part.qa}。最近偶数舍入、饱和到 ±127。码和尺度在 ACT RAM。`],
          ['DDR',`A 口读 S𝓌 = ${a.sw}、d𝓌 = ${b.dw}${s.fp?' 和 6 位 m':'；m 固定为 1'}。B 口读权重码。`+
            (s.fp?`E2M1 按偶低奇高取半字节。0x${part.q.toString(16).toUpperCase()} 以高位定符号，低三位查 [0,1,2,3,4,6,8,12] 得 ${part.w}。解码值是原值的两倍，行尺度已折半。`:`INT8 有符号整数 w = ${part.w}。`)],
          ['整数 MAC',`c = ${part.qa} × ${part.w} = ${part.c}。sh = ${W} − ${b.dw} − ${part.da} = ${part.sh}。${part.sh<0?'超出移位窗口，此项为零。':'贡献 c × m × 2^sh = '+part.term+'。'}`],
          ['Epilogue',`两块全部子块累加后，acc = ${a.acc}。计算 (FP32(acc) × S𝓌) × (Sₐ × 2^−${W}) = ${n(a.y,7)}。逐次 FP32 舍入，非正规值归零。`],
          ['Drain','本例无旧值累加。若启用 ACC，则加 TMEM 旧值；ASCALE 先乘旧值尺度。最终 FP32 结果写回 TMEM。']])
    }]
}
const lesson={rope:ropeLab,norm:normLab,mm:mmLab,conv:convLab,swiglu:swigluLab,softmax:softmaxLab}
export function lab(root,kind,ctx={}){
  const which=operators[kind]?.lab || kind
  const s={}
  const [title,controls,draw]=(lesson[which]||mmLab)({...ctx,kind},s)
  root.innerHTML=`<section class="lab"><small class="lab-tag">教学示例 · 合成数据，独立于真实执行轨迹</small><h3>${title}</h3>
    <div class="lab-controls">${controls}</div><div class="lab-body"></div></section>`
  const panel=root.querySelector('.lab'),body=panel.querySelector('.lab-body')
  const update=()=>{
    for(const el of panel.querySelectorAll('input')){
      if(el.type==='checkbox')s[el.name]=el.checked
      else{
        s[el.name]=+el.value
        el.previousElementSibling.textContent=el.value
      }
    }
    if(which==='rope')panel.querySelector('[name=angle]').disabled=!s.manual
    body.innerHTML=draw()
  }
  panel.addEventListener('input',e=>{
    if(e.target.name==='pair')panel.querySelector('[name=manual]').checked=false
    update()
  })
  panel.addEventListener('click',e=>{
    const b=e.target.closest('button[data-key]')
    if(!b)return
    const {key,val}=b.dataset
    s[key]=+val
    if(key==='pos')panel.querySelector('[name=pos]').value=val
    if(key==='theta')panel.querySelector('[name=manual]').checked=false
    update()
    body.querySelector(`[data-key="${key}"][data-val="${val}"]`)?.focus({preventScroll:true})
  })
  update()
}
