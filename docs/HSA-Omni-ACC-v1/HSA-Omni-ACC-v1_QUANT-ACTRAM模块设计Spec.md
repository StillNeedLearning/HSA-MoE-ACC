# HSA-Omni-ACC-v1｜QUANT 与 ACT RAM 模块设计 Spec

**设计评审稿 · 2026-12-17 · ZCU102 / LFM3-Omni-2B 语言主干**

**首版先跑通两条链路**：① TMEM → QACT → ACT RAM → MM，核对每个激活字节与尺度；② TMEM → QST ROW → DDR → MM，核对 K 连续写、V 转置写及读回。先复用上游硬件，不改指令。前者是共同需求，后者是现有 INT8 KV 映像的要求。

| 先做什么 | 首次实验 | 决策依据 |
|---|---|---|
| 核对量化 | 回放 p16 的 PC 12、52、63、302，覆盖普通、双缩放、短块和四行 | 独立参考、ISA、RTL 的码、尺度、地址完全一致 |
| 缩小缓冲 | 先试 XD 1024→256，再单独试 ACT 16×128→4×128 | 当前单行最长 2048 项，最多触及四行。块地址已用到 127，不能直接改成 64 块 |
| 测量并行收益 | 同时记录量化首末写、MXU 放行、首个消费和权重就绪 | 只对未被权重读取隐藏的等待做优化 |

[1 范围](#scope) · [2 指令](#isa) · [3 QUANT](#quant) · [4 ACT RAM](#ram) · [5 接口](#ports) · [6 复用](#reuse) · [7 优化](#research) · [8 验证](#test) · [9 交付](#plan) · [10 宏与参数](#config)

<a id="scope"></a>
## 1. 模块定位与功能边界

### 1.1 设计依据与配置选择

项目检出 `docs/v1-top-level-spec`，HEAD `c0913da3de8ecd28e11970b1d1a7ac526f120d6f`。本目录设计资料按工作区读取，不能仅凭 HEAD 还原。导入版与 [OpenTPU d84db55712aba0d40811d7762cb052f05d55b7e5](https://github.com/FeSens/openTPU/tree/d84db55712aba0d40811d7762cb052f05d55b7e5) 本地检出的 QUANT、ACT RAM、slice、isa.md、compiler.py、isasim.py、waits.py 七文件忽略 CRLF 后文本一致。文末代码链接指向项目内副本。

| 配置 | 用途 | 必须分开的条件 |
|---|---|---|
| A · [架构 v2 §4.5](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md) | 首先复现已有短序列 ISA 映像 | D=128、MCOLS=4、WG=1、ACT 16×128、TMEM 65536 字、INT8 KV＋FP32 尺度、FP32 卷积历史 |
| B · [顶层设计](HSA-Omni-ACC-v1_顶层设计Spec.md) | 目标 1024 位置，TMEM 初配 32768 字，M≤8 | BF16 状态待定义转换与舍入。FP32 回退走 LD/ST。两者均不能直接套用 QST INT8 布局。缩小 TMEM 必须重排、重编，仅模式 2 重建等待表 |
| 物理参考 | 本机 `_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_shell.v` | 历史 Qwen 板壳用于核对参数。未证明 LFM3 已通过时序或板测 |

下文“必须”默认针对 A。B 选定状态格式后重新裁定 QST。单用户 batch=1 不限制头并行或同一请求的多行 Prefill。图中实线传数据，虚线传控制。

```mermaid
flowchart LR
 S[SEQ / IMEM] -. start .-> Q[QUANT]
 Q -. done .-> S
 S -. release .-> M[MXU]
 V[VPU] -->|FP32| T[(TMEM)]
 T -->|行与缩放因子| Q
 Q -->|QACT 码与尺度| A[(ACT RAM)]
 A -->|激活块| M
 M -->|FP32| T
 Q -->|QST| W[SW 写暂存]
 W --> D[(DDR)]
 D -->|权重或 KV| M
 D <--> B[DMA]
 B <--> T
 B -->|可选 LDA 写入| A
```

离线工具生成 W8/W4F 权重。QUANT 在运行时生成 A8 激活或状态码，不解码 FP4。MXU 消费两侧尺度。QST 与 DMA 共享内存系统，QST 不经过 DMA 的 LD/ST 数据通路。LDA 是可选数据支路。

### 1.2 需求与责任

| 编号 | 首版功能 | 状态 | 验收用例 |
|---|---|---|---|
| QNT-01 | 按命令取行、列因子，逐行统计、生成 A8 与四个偏移 | 必须，直接复用 | T1、T2 |
| QNT-02 | ROW 模式独立写 K/V 码和尺度，保留掩码外字节 | A 必须，B 条件保留 | T4 |
| QNT-03 | TMEM 整组授予，处理 SW 背压、末写与复位 | 必须 | T3、T5 |
| ACT-01 | 分列存储、DUP 同写、读码与尺度对齐 | 必须 | T2、T3 |
| ACT-02 | 支持普通 MM，混合映像支持 PAIR 奇偶块 | 按映像必须 | T3、T6 |
| SYS-01 | 编译器分配、SEQ 保护、MXU 放行、末消费者后回收 | 必须联调 | T5、T6 |
| OPT-01 | QONCE/LDA、分裂量化、分组状态写、ASK | 上游可选，本轮关闭 | 启用前另测能力和退路 |
| EXT-01 | VPU 旁路、逐块发布、A4/A6 | 研究候选，当前二进制不得依赖 | §7 |

### 1.3 真实负载与约束

[轨迹清单][man]、[p0][p0]、[p15][p15]、[p16][p16]、[混合 p16][mix]、[精简 p16][red]、[p127][end]。逐条遍历 dynamic，用 pc 索引 static.words，包含 LOOP 重复。短文本 batch=1，位置 0 为中间输入示例，15 产首词，16 为 Decode。p127 独立边界样本。PC 为程序索引，不是上位机。

| 映像 | QACT / QST 动态条数 | DUP 条数 | MM.PAIR 条数 | 最高块号 |
|---|---:|---:|---:|---:|
| p0 W8，无 logits | 400 / 88 | 312 | 0 | 127 |
| p15、p16、p127 W8，全量 logits | 各 401 / 88 | 各 313 | 0 | 127 |
| p16 混合 W4F | 401 / 88 | 313 | 823 | 127 |
| p16 精简 | 401 / 88 | 0 | 0 | 127 |

下表按 p16 与混合 p16 的 kind 汇总。形状为每条指令实际处理的行数 × 补齐后行长，KB 表示每行块数，不是千字节。

| 场景 | 形状 | KB | 次/步 | 输出及用途 |
|---|---:|---:|---:|---|
| inProj 短卷积输入 | 1×2048 | 16 | 13 | ACT，卷积相关投影 |
| opNorm 注意力归一化 | 1×2048 | 16 | 11 | ACT，Q/K/V 等投影共享 |
| outProj | 1×2048 | 16 | 24 | ACT，注意力或卷积输出投影 |
| ffnNorm | 1×2048 | 16 | 24 | ACT，Gate/Up 共享 |
| down | 1×768 | 6 | 240 | ACT，每层 7680 拆为十段 |
| qk、pv | 4×128 | 1 | 各 44 | ACT，四行头计算，pv 的有效上下文与填充区分 |
| finalNorm | 1×2048 | 16 | 1 | ACT，LM Head；p0 省去 |
| K、V 追加 | 1×128 | 1 | 各 44 | DDR，es 分别为 1、128 |

**复算**：73×2048＋240×768＋88×4×128＝378880 个 QACT 输入元素，单遍仅读源为 1515520 B，不计因子、重读与仲裁。按行数和 DUP 统计，含副本的码为 712704 B，另有 5568×8 B 尺度，共 757248 B，与 p16.stats.act_bytes 一致。精简 p16 去掉 DUP 后为 402560 B，少 354688 B，副本原本同拍写入，不能据此换算周期。统计写入总量和同时占用要分开。QST 另写 88×132 B 有效载荷。

**地址活跃性**：对上述六个样本逆扫指令。MM 将 [ab,ab+KB) 加入集合，QACT 先统计集合与写区并集大小，再移除写区，峰值均为 22 个不同块号。算法按整列组同生共死近似，忽略在途命令、行差异、跨迭代布局限制，不能直接据此定深度。p16 PC 1263 的 ab=112、KB=16，旧映像必须保留至 127。完整判定见 §7.2。

<a id="isa"></a>
## 2. 指令和数值合同

### 2.1 QACT · 0x21

按[固定 ISA][isa]读取 8 个 32 位字。w0 从低到高为 opcode[7:0]、ra/rb/rc/rd 各 4 位、flags[31:24]。以下位号均相对于 flags。TMEM 地址按 32 位字，DDR 地址按字节，ACT 按行和块。

| 字段 | 普通路径 |
|---|---|
| w1 | src=R[ra]+w1，元素 (r,c) 在 src+r×w3+c |
| w2 | [7:0] rows，[15:8] ab，[31:16] KB；目标行从 0 起，块从 ab 起 |
| w3、w4、w5 | 源行距、列因子基址、行因子基址。因子直接用 T[w4+c]、T[w5+r] |
| bit0～3 | ROW 关闭组偏移；CSCALE、RSCALE 启用列、行因子；DUP 同写行 r+rows，要求 2×rows≤MCOLS |
| bit4～6 | LO 低分量；HL 同时写两份，需要 SPLITQ、QHL、等待表和双倍块空间，禁配 LO/DUP；ST 另存 DDR，需 QONCE，禁配 HL，此时 w3 为 R[rc] 的 DDR 偏移、w6 为源行距、w7 为 DDR 行距 |

**实指令**：[p16][p16] PC 12 → PC 13。w0=0x08000021，其余七字十进制为 [22532,1048577,2048,0,0,0,0]。R0=0，读 TMEM 22532～24579。量化一行 16 块，写 ACT 行 0、1 的块 0～15，共 4352 B。后接 W8 MM 仅需行 0，故 DUP 不能用来推断 PAIR。PC 52 的 flags=0x0E，读行因子 53261、列因子首字 49162，可直接验证 (x×row)×col。

### 2.2 QST · 0x22

| 字段 | WG=1 的线性布局 |
|---|---|
| w1～w3 | src=R[ra]+w1，dst=R[rb]+w2，sdst=R[rc]+w3 |
| w4～w7 | w4 低16位 rows、高16位 KB；w5 源行距（字），w6 目的行距 drs、w7 元素步长 es（字节） |
| 码及尺度 | dst+r×drs+c×es。bit0 ROW 写 FP32 S 到 sdst+4r。非 ROW 每行 4+4×ceil(KB/4) B，先 S 后每块一个偏移字节，补零到字边界 |
| 选配 | bit1 HALF 只在 ROW 下写前半列，尺度仍按整行。bit2 GRP 用 WG>1 分组布局，不能套线性地址；bit7 LO 需 SPLITQ。GRP 下 bit3 COL 选转置，bits6:4 为 log2(WG)，R[rd]+w6 给首行，w5[31] HL 需 QSTHL。A 装载器拒绝这些分组组合 |

PC 254 写 K，源 53531、srs=129，码地址 188743168～188743295，尺度 188757568。PC 255 写 V，源 55587、srs=128，码地址 188758032+128c，c=0…127，尺度 188774464。两者都是 128 B 码＋4 B 尺度。V 跨度大不代表有效写量大。多位置 V 追加先逐位置拆写，跨 tile 另起命令。

**发射前拒绝**：首版只生成正行数、正 KB，检查源与因子范围、步长、对齐、目的码与尺度不重叠、ab+KB≤BLOCKS、行及副本合法、能力位与目标一致。无有效长度字段的尾块由编译器显式填零，注意力 mask 在上游处理。无效时返回编译或装载错误，不假设 QUANT 有异常端口。

### 2.3 格式与数值

```text
ACT[r,b]  128 × signed INT8  | g0:0..31 | g1:32..63 | g2:64..95 | g3:96..127 |
scale      64 bit            |63:56 da3 |55:48 da2  |47:40 da1  |39:32 da0 |31:0 Sa FP32|
```

偏移按字节承载，数值 0…31。行尺度在同一命令的每个块重复。普通 QST 非 ROW 每 D 项一组，不套用 QACT 的四子块。W8/W4F 切换改变权重码、权重尺度与可能的 PAIR 读法，不自动改变 A8。

```mermaid
flowchart LR
 A[FP32] --> B[先行后列乘]
 B --> C[行峰值 A 和组峰值 G]
 C --> D[Sa 与 inv]
 C --> E[偏移 d]
 D --> F[两次乘法后 q8]
 E --> F
 B -->|缓存或重读| F
 F --> H[码和尺度分开写]
```

1. x=f32(f32(T×row)×col)，缺省因子 1。按 [FP32 规则][fp] 处理非规格化数，取行和组内绝对最大值 A、G。
2. A=0 时 Sa、inv、码均为 0。否则 Sa=f32(A×f32(1/127))，inv=f32(127×recip(A))。不要改写成 1/Sa。
3. G=0 或 ROW 令 d=0。其他有限正规数取 d=min(31,e(A)−e(G)−[f(G)>f(A)])，e、f 为指数域和尾数字段。这是原 RTL 已用的比较逻辑。
4. q=q8(f32(x×f32(inv×2^d)))，半整数取偶，饱和到 [−127,127]。q8(NaN)=0。NaN、Inf、带符号零、下溢用 [ISA 浮点章节][isa] 的逐步规则做异常向量，不以宿主浮点直接替代。
5. 近似还原 x≈q×Sa×2^(−d)。MXU 先做子组整数点积，再结合激活偏移、解码后权重的整数因子与偏移，最后按 MM 顺序应用两侧尺度。W4F 不可按有符号 INT4 直接相乘。

**手算示意**：一行四组峰值为 127、31、0、8，Sa=1，数学上 inv=1。偏移依次为 0、2、0、3（8×16=128 已越界）。第二组 x=−3.125 时乘 4 得 −12.5，取偶为 −12，恢复为 −3。位级裁决用 [ISA 模拟器][sim] 的 _quant_rows、_qact、_qst。

<a id="quant"></a>
## 3. QUANT 微架构

### 3.1 数据通路

下图是 [otpu_quant.sv][q] 的逻辑分区，仅 `otpu_qscale` 等实际模块按源码命名。首版不要求拆成独立文件。

```mermaid
flowchart LR
 C[命令与行计数] --> R[TMEM 读组]
 R --> P[FP32 预缩放]
 P --> X[行 FIFO]
 P --> G[chunk 最大值与行归约]
 G --> S[otpu_qscale]
 G --> B[组峰值 RAM]
 X --> L[第二遍选源]
 P -->|无缓冲重读| L
 S --> F[偏移及逆尺度]
 B --> F
 L --> Q[乘法与舍入饱和]
 F --> Q
 Q --> W[码与尺度打包]
 W --> A[ACT 写口]
 W --> D[SW 写口]
```

### 3.2 子功能与实现责任

令 L=ULANES、P=QUANT_PW、U=L×P，chunk 为 L 个 FP32 元素。下表按 A 的 L=8、P=1 举例。控制和数据均在 slice 主时钟域。

| 逻辑分区及源码锚点 | 输入 → 输出 | 状态、推进和首版处理 |
|---|---|---|
| 控制 busy / riss | cmd_t → 行号、地址、读使能 | 空闲接收一次，锁存模式。受 rd_wait、FIFO 信用、写口和授予约束，不重复发读 |
| 预缩放 t_rdata* | 8×32 数据、8×32 列因子、32 行因子 → 8×32 | 保留乘法次序及标签延迟，关闭的因子等价 1 |
| 第一遍 fold | 8 个绝对值 → 行峰值、组峰值 | chunk 比较树两级后合并，四路组 RAM 按 g%4、g/4 定位。新行清累计，末组必须计入 |
| 行 FIFO / xs_n | L×32 位写 → U×32 位读 | 发读时扣信用，行内顺序弹出；NB=4 套在途行上下文，后行不能覆盖仍在读的同号槽 |
| otpu_qscale | amax、itag、iv → sc、inv、otag、ov | en 控制推进。倒数种子、两次 Newton 迭代、修正、尺度乘法。结果按 tag 归属，不用固定超时猜测有效 |
| 第二遍 dval、q8 | 组峰值、行参数与输入 → U 路 INT8 | 指数差与尾数比较、调整指数、舍入饱和。旁路和乘法保持同一行块标识 |
| 写端 wqd / ackw | 码、记录 → ACT 或 a_* | QACT 在块首 chunk 发尺度，后续补齐码；QST 先发尺度再发码，最后转等待确认。复位清有效位 |

### 3.3 两条执行流程

```mermaid
flowchart TD
 I[空闲] -->|start| R[锁存命令并取行]
 R --> F[统计峰值并按条件存行]
 F --> S[计算行参数]
 S -->|QACT| Q[按序取 FIFO 或重读]
 Q --> A[写激活及尺度]
 A -->|末行末写| Z[done 流水]
 S -->|QST| B[提交尺度]
 B --> W[取源并写状态码]
 W -->|末行末写| E[等待写确认]
 E --> Z
 A -->|还有行| R
 W -->|还有行| R
 Z --> I
```

图表示单行依赖，不是串行 FSM。没有行峰值就无法计算最终量化码。无缓冲模式重读源及所需因子；有缓冲模式第一遍保存预缩放结果，后续行的统计可与前行量化重叠，信用不足时停发。QST 默认不使用行 FIFO。A 中 V 转置按单字节掩码写，不自动获得连续宽写吞吐。

### 3.4 参数冻结表

上游默认取 [slice][slice] 的实例参数，不把叶模块的独立缺省值当作目标。A 按架构记录和历史壳推导，综合前以实际 elaboration 清单为准。

| 参数 | 上游默认 → A 建议 | 约束与调整依据 |
|---|---|---|
| D / MCOLS / ACT_ROWS / ACT_BLOCKS | 32/8/MCOLS/64 → 128/4/16/128 | D 是每块元素数，BLOCKS 是每行块数。影响编译布局 |
| LANES / ULANES | 8/LANES → 8/8 | L 是 2 的幂，≥4，整除 D 且≤TMEM 路数 |
| QUANT_XD / R1 | 1024/0 → 1024/0 | XD 以 chunk 计，0 关闭，否则为≥2 的 2 次幂且≥2P。R1 只在行首读行因子 |
| QUANT_PW | 1 → 1 | P 为 2 的幂，U≤D 且整除 D。只加宽有缓冲的第二遍，ACT 写口同步变宽 |
| QUANT_SWW / QSTB | 1/0 → 1/0 | SWW 是 32 位字数。大于 1 时为 2 的幂，4SWW≤min(2L,U) 且小于 D。QSTB 需 XD>0、SWW>1、4SWW=U、ROW 及连续对齐等条件 |
| QUANT_SPLIT / HL / QSTHL | 均 0 → 0 | HL 要求 SPLIT、等待表及 XD×L≥8192。QSTHL 还需分组 ROW、QSTB、WG>1 等 |
| QONCE / ACT_UCOLS | 0/0 → 0/0 | 前者开 QACT.ST 和 LDA，要求 SWW>1、4SWW=U；后者为 URAM 列数 |
| Q_GR / ACT_ASK | 派生 → 512/0 | 组深度取 max(8,4×BLOCKS,TMEM_WORDS/D) 向上取 2 次幂。WG=1 不启用链级错拍读 |

<a id="ram"></a>
## 4. ACT RAM 微架构

### 4.1 容量及端口

每行每块 D 字节码＋8 字节尺度。A 的码为 16×128×128=262144 B，尺度 16384 B，合计 **272 KiB**。不含 QUANT 行 FIFO、组峰值 RAM 和控制。满读一次 4×128=512 B 码和 32 B 尺度；100 MHz 假设下码峰值 51.2 GB/s，未扣空列和停顿，不是 DDR 带宽。

### 4.2 列、行组、块及片段

```mermaid
flowchart TB
 I[行 r / 块 b / 元素 i] --> C[列 j = r mod 4]
 I --> G[行组 g = floor r/4]
 G --> X[深度地址 g × 128 + b]
 C --> B[列 0 至 3 独立]
 X --> B
 B --> P0[片段 0 字节 0..31]
 B --> P1[片段 1 字节 32..63]
 B --> P2[片段 2 字节 64..95]
 B --> P3[片段 3 字节 96..127]
 B --> S[本列尺度 64 bit]
```

[ACT RTL][a] 的 PB=min(D,32)，NP=D/PB。A 的每列 4 个 piece，共用块地址。行 6、块 9、元素 45 → 列 2、组 1、深度 137、piece 1、片内偏移 13。行内字节索引 1197；8 路对齐写用 w_idx=1192，we[5] 写该字节。读列 j 的码位于 r_data[j×1024 +: 1024]，尺度位于 r_scale[j×64 +: 64]。

### 4.3 持有和回收

1. 编译器为所有行预留相同块区间，DUP 同周期复制码及尺度至 r+rows。副本是独立可寻址数据。尾行组仅使能有效列。
2. 码按字节使能写，尺度按记录写。收到尺度不表示全块可用。首版靠写流水与调度间隔保证可见性，无逐块 ready。
3. 普通 MM 按 r_grp、r_blk 读；PAIR 时 r_hi[j] 选择 r_blk2 供奇块，激活副本与原行一一对应，按有效块处理最后半对。ASK 模式禁止依赖 PAIR 选址。未使能列不提交。
4. 读地址可早准备，真正消费看 mxu_pop。若多个 MM 共用输入，最后读者完成前保留全区。仅在证明旧读已经结束且等待覆盖后允许更早复用。
5. LDA 可选第二写源与 QUANT 共享入口，QUANT 优先。复位丢弃有效性，重发完整 QACT 或 LDA，禁止依赖 RAM 内容清零。

### 4.4 ZCU102 物理映射

按 [AMD UG573 简单双口 RAM](https://docs.amd.com/r/en-US/ug573-ultrascale-memory-resources/Simple-Dual-Port-Block-RAM) 估算，XCZU9EG 采用 BRAM，UCOLS=0。纯容量下界 ceil(272×8192/36864)=61 个 RAMB36 等效块。按 512 深、64 数据位加字节使能，码存储 4 列×4 片×4 个 RAMB36=64，尺度再加 4，**估计 68 个 RAMB36**。不含 FIFO，非综合结果。

缩小深度仍可能保留同样数量的并行 RAM。比较 RAMB18/36 拼接和浅尺度表 LUTRAM，逐层查推断报告。优先在列内寄存写选择、把读寄存器放在 MXU 入口附近。新增读级必须同步移动数据、尺度、有效、控制和消费检查。按 [器件手册 DS891](https://docs.amd.com/v/u/en-US/ds891-zynq-ultrascale-plus-overview) 核对器件资源，不能把其他器件的 URAM 结果迁入。

<a id="ports"></a>
## 5. 接口和时序协议

### 5.1 端口合同

均相对生产者输出、消费者输入。除候选支路外均对应 [slice][slice] 的 clk 域；rst_q、rst_mem 同步清控制。AXI CDC 在板壳侧，不把跨域响应直接送给量化流水。

| 接口 | 生产者 → 消费者 | 位宽与单位 | 接受、背压及完成 |
|---|---|---|---|
| rdy、start、cmd、done | QUANT → SEQ 返回 rdy/done，SEQ → QUANT 发 start/cmd | 控制各 1，命令为 [cmd_t][pkg]，固定版 256 位（8+8+4+3×4+7×32），按 $bits(cmd_t) 校验 | rdy=!busy；预约后寄存脉冲 ustart[U_Q]，一次命令一次 done，勿重复采样 |
| t_ren、t_raddr、t_rdata，后缀 2 同形 | QUANT → TMEM 请求，反向数据 | 各 L 使能、L×32 地址和数据，字地址 | P_Q 读源、P_Q2 读列因子或宽写第二组数据。gnt[G_Q] 整组推进，未授予保持本次读上下文 |
| t_ren3、t_raddr3、t_rdata3；t_rben / t_rbad 及后缀 2 | QUANT ↔ TMEM | 行因子 1/32/32；按物理 bank 另给 TLANES 使能及 TLANES×32 地址 | P_Q3 标量口与向量组联合仲裁。读返回跟随原流水，不增加独立 ready |
| act_we/row/idx/data、act_dup/off | QUANT → ACT 的 we、w_row/idx/data、w_dup/off | U、8、32、8U、1、8 位；idx 行内字节 | 使能位逐字节写入，idx 按 U 对齐，无反压口 |
| asc_we/row/blk/data | QUANT → ACT 的 swe、s_row/blk/data | 1、8、16、64 位 | 同一行块，DUP 同步复制。必须覆盖末码在途时间 |
| ren、r_use、r_blk/blk2、r_hi、r_grp | MXU → ACT | MCOLS、1、16/16、MCOLS、8 位 | ren 按列发起寄存读；r_use 接 mxu_pop，消费断言用 |
| r_data、r_scale | ACT → MXU | 4096、256 位 | 按列返回，禁止添加未协商的变延迟 |
| a_want、a_req、a_we、a_addr、a_wdata、a_be | QUANT → slice → sw_req、sw_addr、sw_wdata、sw_be | 控制 1，地址 WA=max(32,AW−2) 位字地址，数据 32×SWW，掩码 4×SWW | 预告参与阻塞，a_req 与 a_we 产生写。sw_rdy_i=!sw_v 或 sw_rdy。外部接受为 sw_req 且 sw_rdy |
| a_rdy、wr_idle；a_hold、act_wv | slice → QUANT；后两者反向 | 各 1 位 | wr_idle_i=wr_idle 且无 sw_v 且无 B 口待发写。QONCE 的保留拍及写占用另外仲裁 |
| d_we、d_row、d_idx、d_data、d_swe、d_srow、d_sblk、d_sdata | DMA → ACT，选配 | 与 QUANT 两组写同宽，无 DUP | DPORT=1 才接入，act_busy 抑制 DMA 冲突，严禁双写 |
| 拟新增直通 | VPU → QUANT，ready 反向 | 建议 L×32 数据、L 位掩码、valid/ready、行尾、任务与块标签待定 | 双方同时握手才推进，停顿持稳，见 §7.4 |

### 5.2 典型时序

```mermaid
sequenceDiagram
 participant S as SEQ
 participant Q as QUANT
 participant T as TMEM
 participant A as ACT
 participant M as MXU
 S->>Q: start + cmd
 Q->>T: 请求源和因子
 T-->>Q: gnt=0 保持请求
 T-->>Q: 授予后按读流水返回
 Q->>A: 首份码与尺度，DUP 时同写副本
 Q->>A: t 末次写输入
 Q-->>S: t+2 done
 Note over A: t+3 末写落 RAM
 S->>M: 依赖满足后 urel / go
 M->>A: ren 与块号，r_use 标记实际消费
 A-->>M: 寄存返回码与尺度
 M-->>S: 最后消费者完成后可回收
```

t 以末写呈交边沿为基准。上游 [ACT 文件头][a] 说明原路径 done 后两拍释放依赖 MM，即 t+4；这是源码关系，未做本次波形实测。独立 SEQ 实现必须重新证明消费晚于提交，不能把 done 直接连到 pop。BRAM 同沿碰撞即使返回旧值也不能消费。

```mermaid
sequenceDiagram
 participant Q as QUANT
 participant F as slice SW
 participant D as 内存前端
 participant S as SEQ
 Q->>F: 尺度字与掩码
 F->>D: sw_req 等待 sw_rdy
 Note over Q,F: 暂存满且下游停顿时禁止重复推进
 Q->>F: 状态码直至末字节
 F->>D: 最后写被接受
 D-->>F: 后端排空
 F-->>Q: wr_idle_i
 Q-->>S: ackw 且本地队列清空后完成
 S->>D: 依赖 MM 经 MXU 发起读
```

LDA 选配时序：DMA 读回记录 → 检查 QUANT 写占用 → 冲突则保持、不发 d_we/d_swe → 空闲拍写码或尺度 → 经过同一 ACT 写流水 → 依赖消费者放行。中止 QST 时已接收的写可能继续，先阻止新消费、排空并废弃受影响状态，再由 PS 从可信前缀恢复，不能假定半写自动撤销。

### 5.3 谁保证依赖

| 冲突 | 编译器与 SEQ | 模块检查 |
|---|---|---|
| TMEM RAW / WAR | 前驱 VPU 或 DMA 写完再读；读完才能覆盖源、行列因子。无缓冲要覆盖第二遍 | 检查有效授予及返回标签，行 FIFO 信用不可透支 |
| ACT RAW / WAR / WAW | 等码和尺度发布后再消费，DUP、PAIR、旧读者和 LDA 必须计入；相交写串行 | 禁止消费在途块，禁双写；不相交块允许并行 |
| DDR RAW / WAW | QST 码、尺度、跨度和部分写合并粒度均要保护，主机不得并写同一读改写区域 | 检查掩码、确认及后继读取值。实际粒度按内存前端确定 |

[原始等待分析][wait] 用 footprint 和配置生成依赖。启用 WAITC 时随映像配套装载；普通 scoreboard 路径核对覆盖范围。[SEQ 模块首版][seqspec] 的单在途方案无等待 RAM，按提交边界串行，不能沿用提前启动的假设。HALTED 不能单独作为外存可读凭据，PS 另核写排空和缓存可见性。

<a id="reuse"></a>
## 6. 复用与替换

| 功能 | 原设计与入口 | v1 处理 |
|---|---|---|
| 量化算术、行缓存 | [otpu_quant、otpu_qscale][q]、[FP32][fp] | 原样做对照。仅参数试验，不先改舍入或重排乘法 |
| 码及记录存储 | [otpu_actram][a]、[MXU][m] | 保留窄写、宽读、读延迟与仿真检查。先裁行，再评估改布局 |
| 发射与内存 | [slice][slice]、[SEQ][seq]、[TMEM][tm] | 沿用 P_Q 读组与 SW 暂存。对接串行版时补提交保护，不自行旁路 release |
| 编译与参考 | [compiler.py][c] 的 act_alloc、quantize、quantize_into、store_quantized；[isasim.py][sim]；[waits.py][wait] | 改容量时重新分配、生成程序并核对等待。离线 [quant.py][w] 只作权重侧参考 |
| 可选路径 | [DMA][dma] 的 LDA、[ISA][isa] 的 SPLITQ、QHL、QSTHL | 当前样本不依赖这些能力，先关闭参数，禁止删除其他映像需要的实现 |
| 后续重构 | [上游探索目录][exp] 的 tmem_nocopy、tmem_pump、mx_mxu | 可对照访存和供数方法，不视为已接入本项目的量化器 |

建议在项目层用同端口 wrapper 加 elaboration 参数独立选择 QUANT、ACT 原版或候选版。仿真与综合共用选择清单，记录参数、文件哈希与工具版本。先只换一端，再换两端。外部采样边沿变化需联改 slice 和检查器，不能仅靠同名端口替换。

<a id="research"></a>
## 7. 后续优化与研究方向

| 优先级 | 假设及证据 | 改动 / ISA | 收益与代价 |
|---|---|---|---|
| P0-1 行 FIFO 与量化并行 | 240/401 次为 768 项，最长 2048 项 | QUANT 参数，兼容 | 减少 BRAM 或缩短第二遍；可能失去跨行重叠 |
| P0-2 激活布局 | 四行负载却分配 16 行，地址跨度 128 | ACT、编译器，语义不变 | 节省容量；宽口可能不省 RAM |
| P0-3 提前消费 | 依赖 MM 是否被量化阻塞待测 | SEQ、QUANT、ACT、MXU，优先内部实现 | 隐藏末段等待；增加标签与冲突检查 |
| P1-1 旁路 | down 前中间结果有重复搬运机会 | VPU、QUANT、调度 | 减少 TMEM 访问，增加背压路径 |
| P1-2 低位激活 | 当前为 A8，精度余量未知 | 算法、ACT、MM，可能扩展格式 | 降低码量，增加解包及误差 |
| P2 状态写 | 44 条 V 以 128 B 为步长 | QUANT、SW、KV 布局 | 减少零散写；写排空更复杂 |

### 7.1 P0-1　先缩 FIFO，再加宽第二遍

**第一轮**：保持 L=8、P=1、R1=0，跑 XD=0/128/256/512/1024。每档回放 1×768、1×2048、4×128 和连续多行。XD=256 的数据区是 256×8×4=8192 B，刚容纳最长行；1024 为 32 KiB。对比 FIFO 占满、TMEM 拒绝、量化周期与 RAM。不能把 4 套行上下文当作 4 份独立 FIFO。

| 单行长度 N | 无缓冲 / 命中缓冲的源读取 B | 缓冲需求 B | 第一遍拍数 | 缓冲第二遍 P=1 / 2 |
|---:|---:|---:|---:|---:|
| 128 | 1024 / 512 | 512 | 16 | 16 / 8 |
| 768 | 6144 / 3072 | 3072 | 96 | 96 / 48 |
| 2048 | 16384 / 8192 | 8192 | 256 | 256 / 128 |

表为理想服务拍，不含因子、尺度延迟、填排、仲裁。单行至少需要 ceil(N/L)＋ceil(N/U) 个数据处理拍；无缓冲第二遍仍为 L。多行稳态下界取两遍服务时间较大者，再查信用及尺度依赖。原有缓冲已覆盖样本，缩 XD 的主要目标是省面积。

**第二轮**：以入选 XD 单独扫 R1=0/1 和 P=1/2。PC 52 查三口冲突，PC 63 查第二遍吞吐。已有指数比较、并行最大值树与多行重叠，只有时序或等待证明其成为瓶颈时才分段或换显式双缓冲。交参数曲线和最坏行波形。无数值偏差、满足同频约束且 RAM 减少或整层周期下降才采用，否则保留上一档。

### 7.2 P0-2　先验证地址，再裁物理存储

| ROWS×BLOCKS | 逻辑容量 | 行组深度 GROUPS×BLOCKS | 首次验证 |
|---|---:|---:|---|
| 16×128 | 272 KiB | 512 | 原始基线 |
| 8×128 | 136 KiB | 256 | 覆盖 M≤8，复核配置与多行试编 |
| 4×128 | 68 KiB | 128 | 隔离行数变化，M>4 必须分片 |
| 8×64 | 68 KiB | 128 | 与等容量 4×128 比较调度 |
| 4×64 | 34 KiB | 64 | 重排整个程序和等待项 |
| 4×32 | 17 KiB | 32 | 只作压力试验，不承诺可装入 |

**实验**：① 从每次 QACT 写到最后一次 MM 读，按行和块构造区间，计 DUP、PAIR 与物理在途写。对 LOOP 的同一静态指令保持一致地址约束。② 比较原分配、紧凑分配及多行 Prefill，输出最大地址、同时活跃图和无法分配样例。③ 同时综合等容量两档，核对 RAMB18/36、LUT、读选择关键路径。

**再优化**：用别名广播替代 DUP 前先验证两列能否同拍读不同块。PAIR 常需奇偶两地址，单口广播不可直接替代。先对无 PAIR 的 W8 试关 DUP。尺度可试压缩四个 5 位偏移；只在相同行尺度生命周期明确时共享 Sa，必须能处理局部覆写和不同命令。外部还原 64 位记录。若只省逻辑位而增加 RAM 或拉低频率，回退原布局。

### 7.3 P0-3　先测 MXU 真正等了多久

```mermaid
flowchart TB
 subgraph A[原路径]
 A1[全行峰值] --> A2[量化所有块] --> A3[done 与 release] --> A4[消费块 0 至末块]
 end
 subgraph B[候选 内部按块发布]
 B1[全行峰值] --> B2[块 0 码和尺度提交]
 B2 --> B3[量化块 1]
 B2 --> B4[MXU 消费块 0]
 B3 --> B5[块 1 提交并可消费]
 B4 --> B5
 end
```

**实验**：选 PC 12→13、连续 down 及混合 PAIR，先对照原 SEQ 的提前备权和单在途提交。按周期交集统计“权重已就绪、无其他阻塞、仅缺激活”的拍数，不能把 MXU 全部空闲算给 QUANT。再试编译器交替分区、行级发布，最后才做块级原型。

**候选合同**：按任务代数、行、块登记码掩码和尺度提交，全部有效且依赖满足后才能 pop，PAIR 两侧都要满足。保持原命令 done 和外部指令顺序，不让后继覆盖活跃区。要求 MXU 可在安全边界暂停并保持权重与累加器。若缺少安全停点，先按现有 MM 边界拆分。复位清代数有效位。若软件要独立等某块，另立 ISA/WAITC 扩展评审。交等待分解与双版本波形。若可隐藏等待少于项目预定整层收益下限，或同频整层未改善，停止细粒度方案。

### 7.4 P1-1　VPU → QUANT 融合

| 对象 | 先做的实验 | 消除条件 |
|---|---|---|
| SwiGLU | 现有 VSIG 或展开式及 MUL → TMEM → QACT，对照末乘直接入 FIFO | 仅该量化器读末乘结果。每段 768×4×2=6144 B，240 段至多 1440 KiB/步的单写单读，不是 DDR 节省 |
| RMSNorm | 先复用 PC 52 已有 RSCALE、CSCALE，再测归约与缓存共享 | 保持先乘行后乘列。gamma 改变峰值，不能拿原输入峰值替代 |
| 短卷积 | 在历史更新分支保留写回，仅将投影输入送 QUANT | 确认无状态读者丢失，按实际源追踪统计 |

先用已有指令和内部检测，匹配生产者、完整读写区、尾块及因子。旁路被阻塞时保持数据和标签，禁止组合 ready 环。首份输出前预留足够信用，冲突则整条退回 TMEM。若省去可观察写回，需要候选 SWIGLU_Q/RMSNORM_Q，编码待分配，显式声明输入、ACT 写区、完成及能力位，同步修改编译、ISA、等待和 RTL。交逐元素对照及访问表。只有结果一致且整层周期或能耗下降才采用。

### 7.5 P1-2　低比特激活

算法组按[调优方案][alg]固定权重和验收集，按算子比较 A8/A6/A4、子块 16/32/64、异常值保留与离线等价缩放。参考 [SmoothQuant](https://proceedings.mlr.press/v202/xiao23c.html) 研究通道尺度迁移，[Microscaling](https://arxiv.org/abs/2310.10537) 比较共享尺度，不能直接把论文格式等同于当前 A8。

硬件组先做独立量化模型及 ISA 格式试验，再比较每 128 项 128/96/64 B 的裸码与真实对齐容量。记录尺度、异常旁表、解包、DSP 和新等待范围。只在任务质量达标且物理面积或整层能耗下降时进入 RTL。改变可见格式需能力协商、配对 MM 解码和 A8 回退。交逐层配置、误差图和格式草案。

### 7.6 P2　KV 量化与写合并

先以 44 K＋44 V 回放比较 SWW=1 与 SWW=2、L=8、P=1、QSTB 开关。宽写优先覆盖连续 K。步长 128 的 V 不满足连续宽写条件。再试按目标字或突发聚合 V、多个输入位置成批提交、滑窗热区。读取旧行前需冲刷或转发最新字节，复位后无效化，维护逻辑位置和环号。不同 K/V 精度单独做质量对照，需改格式时另评 ISA。交地址流、有效字节/总线字节、排空拍数和环回对照；无净收益保留逐位置写。

### 7.7 补充探索与准入

优先做**按轨迹门控**。保留现有 ren 和字节使能，对照增加空列输入隔离、无效 lane 数据保持，禁止门控有效位和复位。对单行 W8、PAIR、四行注意力分别统计切换率。与 [TMEM 探索线][exp] 一样将存储选择和时钟方案隔离评估。只有同约束布线后功耗下降且不损害时序才合入。全部候选遵循“单开 → 组合 → 同负载回退复测”，不得相加重复收益。

<a id="test"></a>
## 8. 功能验证与性能评估

### 8.1 独立 Golden Model

按 §2 用独立 Python 位模式运算实现 f32 舍入、冲零、倒数各步、d、q8 和打包。禁止直接调用 ISA 的 [fp32.quantize_mx][fp] 生成预期值。另用高精度数学式检查数量级，不能替代逐位判定。输入包包含命令八字、寄存器快照、TMEM 源和因子、初始 ACT/DDR、配置与种子。JSON 轨迹提供命令和范围；真实激活须在固定权重回放时另行导出。

比较顺序：源与地址 → 最大值 → Sa、inv、da → 每字节码和记录 → 实际写集合 → 消费后 MM 输出。先对照 ISA，再接 RTL。差异记录任务序号、pc、行、块、lane、期望与实际十六进制值及首个错误周期。

### 8.2 模块与联合仿真

Driver 发合法命令，TMEM 模型控制整组授予，按固定返回延迟供数。SW 模型随机化接受与写确认，按字节合并。先用 ACT 行为模型隔离 QUANT，再换真实 RAM 和 MXU 读者。Monitor 分别记录请求、接受、提交和消费。Scoreboard 按事务和地址检查，超时保存最近进展与未完成队列。

| ID | 激励 | 判定及覆盖 |
|---|---|---|
| T1 算术 | 全零行、局部零、极值、±0.5/1.5、正负饱和、d=0/31、非规格化、Inf/NaN | 比较码及 64 位记录；分别覆盖 q8 原语与整行入口 |
| T2 格式 | PC 12/52/63/302，单独行缩放、列缩放、二者同时，DUP 行数 1/2，ab+KB 达边界及越界 | 仅合法字节改变，副本相同，非法命令发射前拒绝。围绕 XD×L 前后各一块测回退 |
| T3 存储 | 交错行组、同沿读写、末块、PAIR、连续 QACT→MM→MM、随机拒绝授予 | 分列比对码和尺度；旧读未结束不覆盖；非消费探测与真实消费分开检查 |
| T4 写回 | PC 254/255，随机 SW 停顿、延迟确认，QST 后立即读，跨 tile、滑窗回绕 | 校验每一地址及掩码，未选字节哨兵不变；依赖 MM 读最新状态 |
| T5 恢复 | 发读、峰值归约、FIFO 满、末码在途、SW 已接受时分别复位 | 无幽灵 done、陈旧消费或重复写；外存已接受写按 §5.2 恢复，重跑与干净启动相同 |
| T6 系统 | p0、p15、p16、p127；W8、混合与精简映像分组，追加多行与长上下文重编用例 | 同格式对照最终 ACT、KV、逐层输出和 logits；跨步与会话清空正确。能力不符必须拒绝 |

**断言**：start 对应有效预约；每次未取消命令恰有一个完成；拒绝授予不消耗该次读；FIFO 不空读、不溢出；DUP 目标不越界；两写源互斥；r_use 对应的每列均无相关在途写；QST 经 ackw、wr_idle 且本地记录队列空才退出等待。交叉覆盖行长×缩放×缓冲命中、DUP×PAIR×尾组、SW 拒绝×复位阶段。不可达组合单列依据，不计作通过。

### 8.3 原版回归与替换

在 OpenTPU 根目录，具备仓库 Python 依赖、pytest 和 Verilator 时先跑以下现有入口（本次未运行）：

```bash
python -m pytest -q tests/test_quant.py tests/test_waits.py
python -m pytest -q -rs tests/test_quant_rtl.py -k "quantizer_modes or ties or wide_pass1 or rscale_once or qst_sww or qstb or mm_mx_replay"
```

记录 PASS/FAIL/SKIP 及参数。跳过不算通过。两版驱动使用相同事务与可复放的背压种子。内部周期可变，固定读延迟、写接受边沿、完成与可见性合同不可擅改。不可见流水寄存器不逐拍强比。对变精度实验另按[算法质量门槛][alg]验收，不能以 Top-1 相同代替同格式位精确。

### 8.4 PPA 记录表

以下全为待测。使用相同器件、工具版本、约束、实现策略和种子。固定输入、上下文、精度、输出模式及权重路径。先测单模块，再复核整网。

| 版本 | LUT / FF | DSP / BRAM36等效 | 布线后 MHz / WNS | QACT / QST 拍 | MXU 仅等激活拍 | 动态 W / J每token | 首词 ms / Decode token/s |
|---|---|---|---|---|---|---|---|
| 原版 A | — | — | — | — | — | — | — |
| XD/R1/PW | — | — | — | — | — | — | — |
| ACT 裁剪 | — | — | — | — | — | — | — |
| 流水重叠 | — | — | — | — | — | — | — |
| 融合 | — | — | — | — | — | — | — |

- 从 start 到 done 记录每条命令延迟，另记末写提交；按形状报告中位数、P95、最大值和样本数。有效元素/拍不计副本和填充。逻辑字节、AXI 实际拍和板测分列。
- 重点查峰值树、偏移比较、SW 反压到授予、列选择到 RAM、宽读到 MXU。检查 setup、hold、pulse width、未约束路径及 CDC。Fmax 用多档约束布线验证，不能由单次 WNS 直接认定。
- 功耗注明 SAIF/VCD 的活动覆盖、输入窗口、频率、电压和静态假设。板测标明电源轨及是否扣空闲，能量按同一窗口积分除有效输出 token 数。
- 建议准入：先过 T1～T6 和时序；面积型方案至少减少一项实占资源且不损失整层性能，速度型方案要求等质量整层收益超过重复测量波动。先冻结允许的资源增量和最小整网收益，再做选型。

<a id="plan"></a>
## 9. 开发顺序与交接

| 阶段 | 主责与协同 | 交付与退出条件 |
|---|---|---|
| 1 接口 | QUANT/ACT 与 SEQ、TMEM、MXU、板壳 | 签定 A/B、M、数据格式、SW 粒度、消费时序与复位合同 |
| 2 参考 | 模块验证与算法、编译 | 真实输入包、独立模型、ISA 差异表。T1/T2 通过 |
| 3 基线 | QUANT 与 ACT 可分别接行为模型，并行后合并 | 固定版 wrapper、可复放波形，T1～T6 按配置通过 |
| 4 参数 | QUANT 扫 FIFO，ACT 与编译器并行扫布局 | 先单变量再组合，交同频资源与周期曲线 |
| 5 协同 | SEQ、MXU、ACT、访存前端 | 交首块等待分解，确认是否值得提前消费 |
| 6 特化 | VPU、算法、编译、验证 | 联合评估融合及低精度；没有整网收益则保留兼容路径 |

**冻结前必须回答**：首版交付采用哪套状态和 TMEM 配置？是否同时保留原版 WAITC 与单在途入口？是否要求 M=8、PAIR 和精简无 DUP 映像共存？SW 前端怎样证明 DDR 可读？允许新增多少 DSP、BRAM 和最小收益是多少？分别由 T4/T6、T3/T5、布局试编、写确认波形及 §8.4 基线给出依据。

<a id="config"></a>
## 10. 宏定义与参数设计

**三个容量分开选。** XD 缓存量化第一遍数据，ACT_ROWS×ACT_BLOCKS 保存可被 MM 读取的记录，Q_GR 跟踪分组。缩小其中一个不会自动缩小另外两个。

**配置入口**　见[架构 §8](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#config)。拟用 `HSA_QUANT_VARIANT` 静态选择 0 原核、1 裁剪核、2 试验核。宏只按 §8.2 隔离环境和观测逻辑。下列“拟”项均为待实现设计，扫描值不代表已经通过验证。

### 10.1 参数传递与派生约束

| [slice][slice] → [QUANT][q] / [ACT RAM][a] | 类型及起点 | 推导和约束 |
|---|---|---|
| `ULANES/LANES/D` → `LANES/TLANES/D` | 上游 8/8/128 | L=ULANES，4≤L≤LANES，L 为 2 的幂且整除 D。第一遍 L 路，第二遍 U=L×PW 路，U≤D 且整除 D |
| `QUANT_XD/QUANT_PW/QUANT_R1` | 上游 1024/1/0 | XD=0 重读 TMEM。否则为不小于 2×PW 的 2 次幂，PW 取 1/2。XD 未在固定版 board 暴露，扫参须在 slice 层覆盖或补传，先查展开值 |
| `QUANT_SWW/QUANT_QSTB` | 上游 1/0 | SWW 以 32 bit 字计。宽写为 2 的幂，4×SWW≤min(2L,U) 且小于 D。QSTB 要 XD>0、SWW>1、4×SWW=U 及行连续对齐 |
| `QUANT_SPLIT/QUANT_HL/QUANT_QSTHL` | 上游 bit，0/0/0 | 对应 SPLITQ、QHL、QSTHL。HL 需 SPLIT、等待表和 XD×L≥8192，模式 0/1 禁开。QSTHL 还要查 SPLIT、XD×L≥8192、WG>1、分组 ROW 和 QSTB |
| `QONCE` → QACT.ST / LDA / `DPORT` | 上游 bit，0 | SWW>1、4×SWW=U 只是必要条件。DMA、SEQ、ACT 写口和软件能力同时满足才可开，检查端口互斥和最后提交 |
| `ACT_ROWS/ACT_BLOCKS/ACT_UCOLS` | 上游 16/128/0 | 每记录 D 字节码＋8 字节尺度，16×128×136=278528 B。先用 BRAM，其他原语须核器件。ACT_ROWS 必须是 MCOLS 的正整数倍，多组时 MCOLS 为 2 的幂，0≤ACT_UCOLS≤MCOLS。ACT 写口 LANES=ULANES×QUANT_PW，分配还要计 DUP 和 PAIR |
| `Q_GR/ACT_ASK` | 派生 512/0 | Q_GR 为 max(8,4×ACT_BLOCKS,floor(TMEM_WORDS/D)) 向上取 2 的幂。仅 MXU_AASK 且 WG>1 且未泵送时 ACT_ASK=min(D/8,MXU_CL) |

量化路径沿用 `SYNTHESIS` 的仿真检查边界。禁止用宏各自切换量化器和 MXU 的尺度记录格式。

### 10.2 优化选项及联动

| 对应方向 | 配置项与取值（首项为起点） | 生效条件、改动边界与代价 |
|---|---|---|
| §7.1 吞吐 | 上游 XD 1024/512/256/128/0，R1 0/1，PW 1/2 | 先缩 XD 再加宽。数据区 XD×L×4 B，256 档 8 KiB。PW 加倍须验证 ACT 写宽和多行信用 |
| §7.2 存储 | 上游 ROWS×BLOCKS 16×128、8×128、4×128、8×64、4×64。拟 `ACT_DUP={copy,alias}`、`SCALE_STORE={full,packed}` | 编译器重排活跃区，先无 PAIR 测别名。压缩后读出须还原原 64 bit 尺度，部分覆盖不能破坏共享因子 |
| §7.3 发布 | 拟 `ACT_PUBLISH={command,block}` | 按块发布须先得全行峰值，再以行、块、代数及码和尺度双有效放行 MXU。最后消费者释放前不得覆盖。无重叠时退命令发布 |
| §7.4 直通 | 拟 `Q_SOURCE={tmem,vpu,mxu}`、`Q_KEEP_WRITE={1,0}`、`Q_IN_WORDS={0,768,2048}` | 0 为无新增缓存。预留完整段或证明可流式前进，附行块标签与末拍掩码。未匹配前整条回退，已经接受后不可再执行一次。省写需新合同 |
| §7.5–7 精度和门控 | 拟 `ACT_BITS={8,6,4}`、`SUBBLOCK={32,16,64}`、`ACT_ISOLATE={0,1}` | 试验格式在量化、打包和 MM 成对实现。门控只冻结无效数据。KV 写合并深度归 DMA，SWW 仅决定发出宽度 |

### 10.3 最小配置回归

| 试验 | 仅改变的配置 | 观测、准入与回退 |
|---|---|---|
| Q0 行缓冲 | 固定 L=8，XD 单扫后试 PW=2 | 1×768、1×2048、4×128 比码、尺度、峰值和第二遍停顿。收益不足退 1024/1 |
| Q1 ACT 复用 | 4×128 对 8×64，再试按块发布 | 同为 68 KiB，逐行比较读地址、最后消费与空槽回收，禁止跨代读。失败退 16×128 命令发布 |
| Q2 两条写路 | SWW=2、QSTB 先关后开，另组 Q_SOURCE=vpu | 44 K＋44 V 验非连续回退、相邻字节和读可见。直通测试满停、取消与复位。码或尺度不符退窄写及 TMEM |

**参考入口**：[量化 RTL 测试][tr] · [ISA 定义][isa] · [指令常量][ic] · [算子分析](LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md) · [架构评审](LFM3-Omni-2B_ZCU102架构与优化方案评审.md)。本文完成源码与轨迹复核、容量和理想服务拍复算；不含本次新跑的 ISA、RTL、综合或实板结果。

[a]: ../../third_party/opentpu/rtl/mem/otpu_actram.sv
[q]: ../../third_party/opentpu/rtl/vpu/otpu_quant.sv
[slice]: ../../third_party/opentpu/rtl/top/otpu_slice.sv
[pkg]: ../../third_party/opentpu/rtl/top/otpu_pkg.sv
[seq]: ../../third_party/opentpu/rtl/seq/otpu_seq.sv
[m]: ../../third_party/opentpu/rtl/mxu/otpu_mxu.sv
[tm]: ../../third_party/opentpu/rtl/mem/otpu_tmem.sv
[dma]: ../../third_party/opentpu/rtl/dma/otpu_dma.sv
[exp]: ../../third_party/opentpu/rtl/exp/
[isa]: ../../third_party/opentpu/docs/isa.md
[c]: ../../third_party/opentpu/opentpu/compiler.py
[fp]: ../../third_party/opentpu/opentpu/fp32.py
[sim]: ../../third_party/opentpu/opentpu/isasim.py
[ic]: ../../third_party/opentpu/opentpu/isa.py
[wait]: ../../third_party/opentpu/opentpu/waits.py
[w]: ../../third_party/opentpu/opentpu/quant.py
[tr]: ../../third_party/opentpu/tests/test_quant_rtl.py
[man]: ../../web/LFM3-Omni-2B-Visual/public/data/manifest.json
[p0]: ../../web/LFM3-Omni-2B-Visual/public/data/p0.json
[p15]: ../../web/LFM3-Omni-2B-Visual/public/data/p15.json
[p16]: ../../web/LFM3-Omni-2B-Visual/public/data/p16.json
[mix]: ../../web/LFM3-Omni-2B-Visual/public/data/p16-fp4.json
[red]: ../../web/LFM3-Omni-2B-Visual/public/data/p16-reduced.json
[end]: ../../web/LFM3-Omni-2B-Visual/public/data/p127.json
[seqspec]: HSA-Omni-ACC-v1_SEQ-IMEM模块设计Spec.md
[alg]: HSA-Omni-ACC-v1_算法调优与研究方向.md

## B 首轮接口冻结（2026-12-29 Profile B-v2 修订）

> 建议统一采用 **Profile B-v2（64K TMEM / 64K IMEM / 双 HP）**，以 **`ISSUE_MODE=0` + W8** 作首次功能联调，园区演示切 **`ISSUE_MODE=1/2` + `mixed-attn` FP4 + `R=4` 多行 Prefill**。

以[公共接口冻结 P0](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract)与[园区演示四端对齐 Spec](HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)为准。以下约束优先于上游对照和候选方案：

- **2026-12-29 状态格式与容量决议**：B 版正式统一沿用 **INT8 KV（`QST`）+ FP32 尺度**（不再引入未定义的 BF16 状态格式），因此 **`QST` 为 B 版必选路径**。`ACT_ROWS=16, ACT_BLOCKS=128` 保持不变以支撑 E3 多行 Prefill（`M=2/4`），`QUANT_XD` 缩容（1024→256）继续作为独立 Profile X 面积对照。
- **FRZ-001/005/006**：码和尺度较晚的末写含副本记 t，t+2 done，t+3 落 RAM，t+4 才允许依赖 go 与有效读，t+5 采码和尺度。SEQ 负责保护槽至读者退休。QST 末笔后等 `sw_wr_idle`，与 DMA 共享同一全局写空（`wr_idle_i`）。优先以 `VARIANT=0` 上游包装层打通上板闭环，再替换为自研 `VARIANT=1`，测试错开末码与尺度、转置尾字节和同址立即 MM。
