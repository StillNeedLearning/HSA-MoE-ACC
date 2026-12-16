
export const units={VOP:'VPU',MM:'MXU',QACT:'QUANT',QST:'QUANT',LD:'DMA',ST:'DMA',LOOP:'SEQ',LI:'SEQ',ADDI:'SEQ',HALT:'SEQ'}
export const paint={SEQ:'blue',WAITC:'blue',DMA:'gold',MXU:'orange',VPU:'violet',QUANT:'teal',TMEM:'indigo',ACT:'indigo',ARB:'indigo',DDR:'cyan',MEM:'cyan',FIFO:'orange',SHELL:'blue',PS:'teal',PC:'violet',PLDDR:'muted',CORE:'indigo'}
export const color=u=>'var(--'+(paint[u]||'accent')+')'
export const hardware={
 SEQ:['SEQ / IMEM','指令控制','seq/otpu_seq','从 IMEM 取 256 位指令，检查等待表及寄存器依赖，处理 LOOP、地址更新及停止。','cmd · start · rdy · go · done','rdy 时接收。MXU 可提前准备，go 后才消费激活。HALTED 后还要等外部写空。'],
 WAITC:['WAITC','依赖表','seq/otpu_seq','LOAD 同步装入指令与 64 位等待项，编译器按访问范围生成，WC_WIN = 16。','opentpu/waits.py · wait_counts','读取对应 PC 的等待项。寄存器依赖、单元就绪及队列容量仍单独检查。'],
 DMA:['DMA','数据搬运','dma/otpu_dma','在 DDR 和 TMEM 之间搬运 32 位字。LD 读入激活、归一化参数及历史，ST 写状态或 logits。','b_req · b_rdy · b_rvalid · b_rtag','运行时 B 口优先于 MXU。读响应按标签返回，TMEM 获准后提交，末笔写需排空。'],
 VPU:['VPU','向量计算','vpu/otpu_vpu','读取 TMEM 操作数，选择逐元素、广播或归约路径，写缓冲保存未提交结果。','cmd · start · rdy · done · gnt · rhold','FP32 操作数与标量。接单后按有效 lane 读写，遇重放保留数据，最后有效写完成后退休。'],
 QUANT:['QUANT','量化单元','vpu/otpu_quant','行缓存 → 乘行列尺度 → 求量化尺度 → A8。QACT 发布 ACT，QST 经 SW 写 K/V。','cmd · start · rdy · done · sw_req · sw_rdy · sw_be','QACT 码与尺度同时有效才能消费。QST 以 32 位字和 4 位掩码写入，等待确认。'],
 ACT:['ACT RAM','激活存储','mem/otpu_actram','保存 INT8 激活码及每块尺度记录。索引为行组与块，供 MM 读取。','act_blk · act_blk2 · act_ren · act_data · act_scale','参考配置 4 × 128 × 8 位码与 4 × 64 位尺度。按读流水消费，最后一个使用者完成前不复用。'],
 MXU:['MXU','矩阵计算','mxu/otpu_mxu','ACT 读与权重解码 → 整数乘加 → 块缩放与 48 位累加 → FP32 epilogue → drain。','cmd · start · rdy · go · act_ren · t_wen · t_gnt · done','W8 或 W4F 与 A8。读码与尺度配对，go 按最早未释放命令放行，写回获准后按序退休。'],
 TMEM:['TMEM','片上临时存储','mem/otpu_tmem','FP32 临时数据，逻辑地址为 32 位字。支持切片、按行步长访问与掩码写。','r_req · r_en · r_data · w_req · w_gnt','常用 8 lane 向量口。每个有效字按组授权提交一次。读重放期间相关消费者保持。'],
 ARB:['Arbiter','端口仲裁','top/otpu_slice','为 DMA、VPU、MXU、QUANT 的 TMEM 读写分组。','grp_rports · grp_wports · gnt_m · lost · frz','同组请求整组授予。冲突时等待或补读，未授权写不得提交。'],
 MEM:['Memory Frontend','访存前端','mem/otpu_native_dram','A 口提供尺度，B 口复用装载、搬运和矩阵码流，SW 提交 KV 局部写。','a_req · b_tag · b_rtag · sw_be · wr_idle · rd_idle','字索引。B 数据 1024 位，WG=1 时 A 有效尺度 32 B。req 与 rdy 同时有效才接收，返回无反压的端口须提前留位。'],
 FIFO:['A / B 队列','尺度与码','mxu/otpu_mxu','MXU 内部供数队列，按块对应权重与尺度。UNIT 路径省略尺度读取。','a_rvalid · b_rvalid · b_rtag','两口独立响应。仅展示原有供数关系，E2 扩展预取槽为候选。'],
 DDR:['PS DDR','权重与状态','mem/otpu_native_dram','由 native 口与板桥访问。权重码与尺度、卷积历史、K/V、输入输出和 LOAD 源映像。','A / B / SW · HP0 / HP1','ISA 以字节寻址。双 HP 访问同一 PS DDR，64 B 条带参考历史板壳。读回需等待排空和缓存同步。'],
 SHELL:['PL Shell','AXI 桥','shell/otpu_board','PS 写参数经 AXI-Lite 控制板核。双 HP 访问 PS DDR。','n_caddr · n_rvalid · n_wdone · WR_IDLE','历史桥 512 位 native 行，128 位 HP 数据口。检查 HALTED、写排空和错误，再同步缓存。板级参考见 Spec §4.1。'],
 PC:['PC Host','上位机','—','浏览器、分词、Embedding、媒体投影、编译、加载和采样。','Ethernet · 输入行 2048 × FP32','首期系统分工。当前页面从离线 JSON 回放，无实板收发。'],
 PS:['ZCU102 PS','Cortex-A53','—','分配缓冲，接收映像，维护缓存与寄存器，启动及读回。','AXI-Lite · HP0 / HP1','启动前清理缓存。完成、排空、无错误后使 CPU 读到最新结果。'],
 CORE:['OpenTPU Core','PL 内核','top/otpu_slice','展开 PL 内核查看逐指令映射。','SEQ → DMA / VPU / MXU / QUANT','ISA 逻辑执行，未接入 RTL 周期。'],
 PLDDR:['PL DDR','可选','—','独立控制器与分流布局尚待设计。','未接入','方案候选，无当前指令。']
}
export function pathFor(x){
 if(!x)return []
 const spaces=[...x.read,...x.write].map(m=>m[0])
 return [...new Set(['SEQ','WAITC','CORE',x.unit,...spaces,...spaces.includes('TMEM')?['ARB']:[],...spaces.includes('DDR')?['MEM','SHELL']:[],...x.op==='MM'?['FIFO']:[]])]
}
const pl=[
 ['SEQ',38,20,582,62,'取指     →     译码     →     依赖检查     →     发射'],
 ['WAITC',659,20,183,62,'64 bit'],
 ['DMA',38,136,141,116,'LD ST'],['VPU',216,136,146,116,'+ × Σ ƒ'],['QUANT',399,136,132,116,'A8 S'],
 ['ACT',567,136,96,116,'#'],['MXU',699,136,143,116,'*'],
 ['TMEM',132,304,387,62,'#'],['ARB',519,304,143,62,''],
 ['DDR',38,412,168,62,''],['MEM',256,412,298,62,'A   B   SW'],['FIFO',610,412,232,62,'']
]
const system=[
 ['PC',37,23,806,72,'Browser   /   Runtime   /   Compiler   /   Tokenizer   /   Embedding'],
 ['PS',37,185,312,112,'ARM A53'],['DDR',496,185,347,112,'W KV History'],
 ['SHELL',37,390,214,72,''],['CORE',347,390,286,72,''],['PLDDR',700,390,143,72,'']
]
const conn=[
 ['wait','M659 51 H620','SEQ','WAITC 等待项'],
 ...[['DMA',107],['VPU',289],['QUANT',460],['MXU',764]].map(([u,x])=>[u,'M331 82 V107 H'+x+' V136','SEQ','SEQ 发射 → '+u]),
 ['LD','M152 252 V304','DMA','激活 / 卷积历史'],['ST','M175 304 V252','DMA','状态 / logits'],
 ['LD','M288 412 V386 H61 V252','DMA','B 口 · DDR 读'],['ST','M82 252 V378 H306 V412','DMA','B 口 · DDR 写'],
 ['VR','M260 304 V252','VPU','TMEM 读取 FP32'],['VW','M317 252 V304','VPU','FP32 结果'],
 ['QR','M458 304 V252','QUANT','量化输入 FP32'],['QACT','M531 195 H567','QUANT','INT8 + scale'],
 ['QST','M510 252 V269 H677 V390 H530 V412','QUANT','SW · KV 状态写'],
 ['MM','M663 195 H699','ACT','ACT · A8 + scale'],
 ['MR','M574 304 V288 H727 V252','MXU','累加源'],['MW','M763 252 V293 H625 V304','MXU','Drain · FP32'],
 ['A','M554 427 H610','QUANT','A · 量化尺度'],['B','M554 456 H610','MXU','B · 权重码 / KV'],
 ['A','M790 412 V252','QUANT','scale'],['B','M823 412 V252','MXU','code'],
 ['R','M206 428 H256','DDR','DDR 读'],['W','M256 455 H206','DDR','DDR 写']
]
const sysEdges=[
 ['','M96 95 V185','PC','初始化 · 模型权重及程序与 WAITC / 每步 · 输入激活与运行参数'],['','M284 185 V95','PC','logits / token ID'],
 ['','M349 234 H496','PS','缓冲区与缓存可见性'],['','M136 297 V390','SEQ','控制命令'],
 ['R','M550 297 V337 H211 V390','DDR','HP0/1 · DDR 读'],['W','M230 390 V356 H726 V297','DDR','HP0/1 · DDR 写'],
 ['R','M251 421 H347','SEQ','载入 / 权重 / 激活'],['W','M347 444 H251','DDR','状态 / 输出'],['','M633 426 H700','PLDDR','候选']
]
export function graph(x,sys,selected,phase=-1){
 const all=pathFor(x), u=x?.unit, op=x?.op, reads=x?.read.map(a=>a[0])||[], writes=x?.write.map(a=>a[0])||[]
 const flows=[['wait',u],[...(reads.includes('DDR')?['R']:[]),...({VOP:reads.length?['VR']:[],QACT:['QR'],QST:['QR'],LD:['LD'],MM:['B','MM',...(x?.read.filter(a=>a[0]==='DDR').length>1?['A']:[]),...(reads.includes('TMEM')?['MR']:[])]}[op]||[])],[],[...(writes.includes('DDR')?['W']:[]),...({VOP:['VW'],ST:['ST'],MM:['MW'],QACT:['QACT'],QST:['QST']}[op]||[])]]
 const f=phase<0?flows.flat():flows[phase]
 const ports=phase===1?reads:writes
 const active=phase<0?all:phase===0?['SEQ','WAITC']:phase===2?[u,'CORE']:[u,'CORE',...ports,...ports.includes('TMEM')?['ARB']:[],...ports.includes('DDR')?['MEM','SHELL']:[],...op==='MM'&&phase===1?['FIFO']:[]]
 const centers={}
 const edges=(sys?sysEdges:conn).map(([key,d,c,title])=>{
  const on=!!x&&f.includes(key)&&!!key
  if(on && (x.kind==='kv'||x.kind==='qk'||x.kind==='pv') && (c==='DDR'||key==='QST')){title='K/V · '+title;c='QUANT'}
  if(on && x.kind.startsWith('history') && ['LD','ST','W','R'].includes(key)){title='卷积环 · '+title;c='DMA'}
  return {on,s:`<g style="--c:${color(c)}"><title>${title}</title><path d="${d}" class="wire ${on?'active':''}" marker-end="url(#a${on?c:'off'})" ${c==='PLDDR'?'stroke-dasharray="5 4"':''}/>${on?`<circle r="4" fill="currentColor" style="color:${color(c)}"><animateMotion dur="1.5s" path="${d}" repeatCount="indefinite"/></circle>`:''}</g>`}
 }).sort((a,b)=>a.on-b.on).map(s=>s.s).join('')
 const nodes=(sys?system:pl).map(([id,l,t,w,h,tiles])=>{
  const [title,sub]=hardware[id], on=active.includes(id), small=h<100
  centers[id]=[l+w/2,t+h/2]
  const tile=(x,y,ww,hh,a)=>`<rect x="${x}" y="${y}" width="${ww}" height="${hh}" fill="var(--c)" fill-opacity="${on?.21:.11}" rx="3"/><text text-anchor="middle" class="tile" x="${x+ww/2}" y="${y+hh/2+5}">${a}</text>`
  let extra=''
  if(tiles==='#')extra=Array.from({length:small?13:6},(_,i)=>tile((small?160:14)+i*(small?16:12),small?16:75,small?12:9,small?30:25,'')).join('')
  else if(tiles==='*')extra=Array.from({length:24},(_,i)=>tile(18+(i%8)*14,72+Math.floor(i/8)*11,10,8,'')).join('')
  else if(small&&tiles)extra=`<text x="${w-16}" y="${h/2+5}" text-anchor="end" class="small">${tiles}</text>`
  else if(tiles){const a=tiles.split(' '),ww=(w-24)/a.length; extra=a.map((k,i)=>tile(15+i*ww,73,ww-6,27,k)).join('')}
  return `<g class="node ${on?'active':''} ${id===selected?'selected':''}" data-unit="${id}" transform="translate(${l} ${t})" style="--c:${color(id)}"><title>${title} · ${sub}&#10;${hardware[id][3]}&#10;${on?accessText(x):'点击查看接口与关联算子'}</title><rect class="glow" width="${w}" height="${h}" fill="none" rx="10"/><rect class="box" width="${w}" height="${h}" rx="9" ${id==='PLDDR'?'stroke-dasharray="6 4"':''}/><rect class="head" width="${w-2}" height="${small?h-2:39}" x="1" y="1" rx="8"/><text class="title" x="${small?17:w/2}" y="${small?h/2-3:27}" text-anchor="${small?'start':'middle'}" style="font-size:${id==='ACT'?15:17}px">${title}</text><text class="small" x="${small?17:w/2}" y="${small?h/2+16:59}" text-anchor="${small?'start':'middle'}">${sub}</text>${extra}${on?`<circle cx="${w-9}" cy="10" r="3" fill="var(--c)"/>`:''}</g>`
 }).join('')
 const tags=sys?[[227,123,'Ethernet · 权重 / 程序 + WAITC / 输入'],[391,155,'↑ logits 或 token ID'],[422,217,'内存映射'],[92,346,'AXI-Lite'],[435,326,'HP0 / HP1 · 权重和状态'],[320,382,'控制及数据']]:[[185,99,'指令 / 控制'],[288,284,'FP32'],[424,286,'FP32'],[767,363,'A'],[841,363,'B'],[461,403,'SW · KV']]
 return {centers,svg:`<svg viewBox="0 0 880 508" role="img" aria-label="可交互的 ${sys?'PC PS PL 系统':'PL 微架构'}"><defs>${['off',...Object.keys(paint)].map(c=>`<marker id="a${c}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="4" markerHeight="4" orient="auto"><path d="M0 0L10 5L0 10Z" fill="${c==='off'?'var(--grid)':color(c)}"/></marker>`).join('')}</defs><g id="scene">${edges}${nodes}${tags.map(([x,y,label])=>`<text x="${x}" y="${y}" font-size="12" text-anchor="middle" fill="var(--muted)">${label}</text>`).join('')}</g></svg>`}
}
function accessText(x){return x?[...x.read,...x.write].map(([s,a,n])=>s+' @'+a+' · '+n+' B').join(' / '):''}
