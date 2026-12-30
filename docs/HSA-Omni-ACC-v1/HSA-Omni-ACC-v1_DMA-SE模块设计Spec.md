# HSA-Omni-ACC-v1｜DMA 数据搬运与存储访问优化（含状态流引擎）

**模块设计评审稿 · 2026-12-17 · ZCU102 / LFM3-Omni-2B 语言主干**

**首版交付**：复用 OpenTPU LD/ST、TMEM 固定节拍读写、B 口按序返回、写掩码和排空逻辑。先跑原版，再裁剪 DeltaNet 专有路径。矩阵权重仍由 MXU 请求，QST 由 QUANT 生成。专用短卷积引擎仅作候选。

| 先做什么 | 首次实验 | 决策依据 |
|---|---|---|
| P0-1 缩减硬件 | 关 DSTEP 并换兼容 VOP 序列，再扫 DEPTH=128/64/32 | 逐字对照、资源、同频整层周期。SRUN=32，不能直接试 16 |
| P0-2 隐藏历史读取 | 提前读 0/1/2 行，分别测串行和可重叠调度 | 13 层稳态共读 624 KiB 历史。看关键路径缩短和 TMEM 增量 |
| P0-3 改善供数 | 分解 B 口争用、通道等待和写排空，再改仲裁 | 混合 p16 的 MM 占逻辑访问约 99.72%。用 MXU 缺数及实测时延确认瓶颈 |

[1 需求](#scope) · [2 指令](#isa) · [3 DMA](#dma) · [4 SE](#se) · [5 接口](#ports) · [6 复用](#reuse) · [7 研究](#research) · [8 验证](#test) · [9 交接](#plan) · [10 宏与参数](#config)

<a id="scope"></a>
## 1. 模块定位与设计需求

### 1.1 基线与适用范围

项目分支 `docs/v1-top-level-spec`，HEAD `c0913da3de8ecd28e11970b1d1a7ac526f120d6f`。本目录按工作区文件评审，未跟踪文档无法由 HEAD 还原。[OpenTPU d84db55712aba0d40811d7762cb052f05d55b7e5](https://github.com/FeSens/openTPU/tree/d84db55712aba0d40811d7762cb052f05d55b7e5) 本地检出与导入版 DMA、slice、native_dram、VPU、SE tail、lfm2.py、isa.md、stream.md 八文件忽略 CRLF 后文本相同。

| 配置 | 范围 | 实施约束 |
|---|---|---|
| A · [架构 v2 §4.3、4.8][v2] | 单 slice、D=128 B、8 lane、WG=1、64K 字 TMEM、INT8 KV＋FP32 尺度，卷积 FP32 | 原调度和匹配的等待表作对照。历史双 HP 壳为 Qwen 参考，不能代替 LFM3 上板 |
| B · [顶层设计][top] 与 [SEQ 首版][seqspec] | 单 HP 起步、32K 字 TMEM、默认单在途，可选记分牌或 WAITC 多在途，目标 1024 位置 | 重做分配和编译。FP32 状态可走 LD/ST，BF16 需另定义打包转换。沿用 A 的 KV 布局时必须保留 QST |
| C · 后续研究 | 多指令并发、状态缓存、双 DDR、SCSTEP | 按功能开关独立对照，未通过 §8 前不得宣称支持 |

PC 请求、PS 作业、SEQ 指令、DDR 请求是四个不同粒度。一条在途 LD 仍可产生多笔 DDR 读。单作业也可以在并行 SEQ 上重叠多个执行单元。

```mermaid
flowchart LR
 PC[PC] -->|模型与输入| PS[PS]
 PS -->|映射与同步| D[(PS DDR)]
 PS -->|LOAD 或 RUN| S[Shell]
 S -->|装载与启动| Q[SEQ / IMEM]
 Q -->|命令| B[DMA]
 B <-->|LD / ST| T[(TMEM)]
 T <--> V[VPU]
 T --> A[QUANT]
 A -->|QACT| R[(ACT RAM)]
 R --> M[MXU]
 M -->|结果| T
 B <-->|B 口普通数据| F[访存前端]
 F -->|B 码与 A 尺度| M
 A -->|SW 状态写| F
 F <-->|Native 通道| S
 S <-->|HP| D
 B -. 原版状态流 .-> E[SE]
 E -. 更新段与行输出 .-> B
 V -. 共享归约 .-> E
 B -. 候选历史搬运 .-> H[ShortConv]
 S -. 候选独立控制器 .-> P[(PL DDR)]
```

实线为基线数据与控制，虚线为选配或候选。MXU 箭头表示返回数据，地址请求由 MXU 反向发起。LOAD 装载程序与 ISA 的 LD 是两件事。

### 1.2 可验收需求

| 编号 | 功能与通过要求 | 状态 | 用例 |
|---|---|---|---|
| DMA-001 | LD 按字搬运，首尾无效 lane 不写，最后 TMEM 写落地后完成 | 必须复用 | T1–T3 |
| DMA-002 | ST 连续写至 DDR，未选字保持原值 | 必须复用 | T1、T4 |
| DMA-003 | 读请求先占槽，返回不丢失，按序交付 | 必须 | T3、T5 |
| DMA-004 | 拼接、掩码、分批写与末批冲刷 | 必须 | T4 |
| DMA-005 | 在途跟踪、顺序完成与写排空，故障不得发布成功 | 必须，Shell 协同 | T5–T7 |
| DMA-006 | LDQ=2、LDA、WAITW | 上游可选，B 不依赖 | T8 |
| MEM-001 | A/B/SW 接受、响应归属和最终读写可见性 | 前端及 Shell 必须 | T6、T7 |
| SE-001 | DSTEP、STREAM 与共享资源隔离 | B 计划裁剪 | T8 |
| SE-002 | 历史预读、环缓存和 SCSTEP | 后续优化 | T9、T10 |

### 1.3 真实负载

[清单][manifest]。短文本 batch=1，16 个输入 token。p0、p6 为中间步，p15 产生首词，p16 为下一步 Decode，全量 logits；p127 单列为边界样本。均为已有 ISA 轨迹复算。

| 样本 | LD/ST 条数 | LD 有效 B | ST 有效 B | MM 读取 B | QST 写 B | LD/ST 触及 Chunk 数 |
|---|---:|---:|---:|---:|---:|---:|
| [p0][p0] | 198/26 | 1557168 | 212992 | 1482544240 | 11616 | 12208/1664 |
| [p6][p6] | 276/13 | 2197200 | 106496 | 1482579088 | 11616 | 17200/832 |
| [p15][p15] | 277/42 | 2206976 | 724992 | 1747335360 | 11616 | 17264/5664 |
| [p16 W8][p16] | 277/42 | 2207152 | 724992 | 1747341168 | 11616 | 17264/5664 |
| [p16 混合 W4F][mix] | 277/42 | 2207152 | 724992 | 1048743792 | 11616 | 17264/5664 |
| [p16 精简 W8][red] | 277/42 | 2207152 | 724992 | 1747341168 | 11616 | 17264/5664 |
| [p127][end] | 277/42 | 2226688 | 724992 | 1747985856 | 11616 | 17396/5664 |

逐项遍历 dynamic，取 static[pc].op、kind 和 words，循环按执行次数计。LD、MM 汇总 read 中 DDR 条目，ST、QST 汇总 write 中 DDR 条目。地址与长度按字节。七组均未执行 WAITW、DSTEP、STREAM、LDA。所有 LD/ST 起址均对齐 128 B，非对齐必须另造用例。

| p16 对象 | 操作 | 单次 B × 次数 | 总 B | 特点与处理 |
|---|---|---:|---:|---|
| input | LD | 8192×1 | 8192 | PC 已查表，逐位置变 |
| conv | LD | 57344×13 | 745472 | 每层 7×2048 个 FP32 tap，跨步只读 |
| historyLoad | LD | 8192×78 | 638976 | 每层 6 行，优先尝试预读 |
| historyStore | ST | 8192×26 | 212992 | 主槽与镜像，见 §7.2 |
| opNorm、postOpNorm、ffnNorm、postFfnNorm | LD | 8192×24×4 | 786432 | 跨步常量，四类各 196608 B |
| finalNorm | LD | 8192×1 | 8192 | 仅输出步 |
| ropeTable | LD | 256×22 | 5632 | 本步按地址去重仅 1024 B |
| qNorm、kNorm | LD | 512×11×2 | 11264 | 小常量，优先看启动延迟 |
| pv | LD | 68×44 | 2992 | 17 个位置的辅助项，末段不足整块 |
| lmHead | ST | 32768×15＋20480×1 | 512000 | 全词表 FP32，设备端归约另测 |
| K/V 追加 | QST | 132×88 | 11616 | QUANT 写，K 连续、V 转置，读取计入 MM |

p16 混合总量 1051687552 B，其中 DMA 为 2932144 B，约 0.279%。LD 涉及 17264×128=2209792 B，额外 2640 B 来自 44 次各 60 B 的尾部。ST 全块有效。这里计算 B 口对齐范围，前端合并、填充读、AXI 转宽和 DRAM 命令另计。优化小传输要证明减少了等待或读写切换。

### 1.4 模块责任

| 主责 | 交接 | 联合验收 |
|---|---|---|
| 编译器 | 给 SEQ 地址、依赖及映像 | [load/store][comp] 与 [footprint][wait] 一致 |
| SEQ | 给 DMA 已解算命令，接收完成或错误 | 无重复、越序和越权预读 |
| DMA | 给 TMEM 分段读写，给 B 口请求、掩码和数据 | 信用、顺序及末写 |
| TMEM | 为 DMA 保证固定服务，处理其他组冲突 | 共享 bank 不丢拍 |
| MXU | 自行请求码、尺度并反馈消费和缺数 | DMA 负责人只联调争用 |
| QUANT | 生成 SW 写地址、码和掩码 | [QST 合同][qs]及后继 MM 可见性 |
| 访存前端 | slice 选源，Native 层排队和路由 | DMA 负责人牵头内部仲裁，MXU、QUANT 复核 |
| Shell / PS | AXI、CDC、窗口、错误和缓存维护 | 板级负责人保证完成号与内存可读一致 |

<a id="isa"></a>
## 2. 指令与数据格式

### 2.1 LD（0x10）

[ISA][isa]与[编码器][ic]：256 位，八个 32 位字。w0[7:0] 为 opcode，随后 ra、rb、rc、rd 各 4 位，flags[31:24]。普通 LD/ST 用 ra、rb，保留字段、flags 和 w4～w7 在首版生成时清零。A=R[ra]+w1 是 DDR 字节地址，T=R[rb]+w2 是 TMEM 字索引，n=w3 是字数。

LD 将 M32[A+4i] 原位模式送到 TMEM[T+i]，0≤i<n。p16 PC 4 八字十进制 [16,48415232,2048,14336,0,0,0,0]，R0=0。读取卷积 tap 57344 B、448 块，写 T[2048..16383]。

### 2.2 ST（0x11）

ST 将 TMEM[T+i] 写至 M32[A+4i]。PC 15 为 [17,48497152,30725,2048,0,0,0,0]，R0=0。从 T[30725..32772] 写 8192 B，64 块，两批各 32。已越过 B 的 32768 字边界，禁止将旧映像直接换小 RAM。

两指令均连续、无二维步长。n=0 空完成，无访存。n>0 时宿主用加宽算术检查 A%4=0、A+4n 在许可窗口、T+n≤TMEM_WORDS，并保证对齐后的读范围可访问。拒绝跨未映射区、只读区写、回绕和非法字段。RTL 右移地址不能代替校验。

### 2.3 可选能力

| 入口 | 原实现 | B 配置与影响 |
|---|---|---|
| WAITW 0x07 | DMA 轮询 M32[A]，用 w4 掩码和 R[rc]+w3 按 EQ/NE/GE 比较，成功写 T；w5 间隔、w6 超时 | 先禁发，再证明超时与主机协议无依赖后裁逻辑 |
| DSTEP 0x12 | DMA＋SE，更新单头 Gated DeltaNet 状态 | 关闭前核对 VPU 共享资源 |
| STREAM 0x13 | TMEM 中 8 字描述符配置通用流 | 与 DSTEP 一起评估 |
| LDA 0x14 | DMA 从 DDR 搬回量化 ACT 码和记录 | QONCE=0 禁用，开启时 QUANT 写优先 |
| QACT.ST | QUANT 同时输出 ACT 与外存副本 | 与 LDA 配套，普通 ST 无法直接替代 |

WAITC 是指令依赖信息，WAITW 是轮询指令，wr_idle 是硬件排空条件，三者不可互换。

### 2.4 地址、分段与掩码

令 a=A/4，CW=D/4=32，W=min(CW,LANES)=8，SPC=CW/W=4。n>0 时 Chunk 数为 ceil(((a mod CW)+n)/CW)，Segment 数为 ceil(((a mod W)+n)/W)。第一段从 floor(a/W)×W 开始。字 j 有效当且仅当 a≤j<a+n，对应 T+j−a。连续 8 字映射不同 TMEM bank，具体旋转由 TMEM 负责。

```text
B 口一个 Chunk 128 B ＝ 32 个 Word
| Segment 0 | Segment 1 | Segment 2 | Segment 3 | 每段 8 字
|   Native CH0 64 B     |   Native CH1 64 B     | CHASH=0
| 4 个 128-bit HP beat  | 4 个 128-bit HP beat  | 满块载荷等价
```

Beat 为一次总线握手的数据宽度，Burst 含 LEN+1 拍。历史桥在 512 位一侧 LEN=0，转换到 128 位后的实际突发必须观测。

| 例 | A、n | B 块及有效字掩码（十六进制） | 有效段 |
|---|---|---|---|
| 整块 | 0x1000，32 | 0x1000：FFFFFFFF | 4 段全开 |
| 跨块 | 0x1074，6 | 0x1000：E0000000；0x1080：00000007 | 前段 lane 5–7，后段 0–2 |
| 单块短传 | 0x100C，2 | 0x1000：00000018 | 首段 lane 3–4 |

LD 丢弃范围外字，ST 掩码每位控制 4 字节。跨 4 KiB 的逻辑区间可合法分片，物理 AXI burst 不得跨越该边界。

<a id="dma"></a>
## 3. DMA 微架构

### 3.1 数据通路

下图按 [otpu_dma.sv][rtl] 内部信号划分逻辑职责，首版保留单文件。

```mermaid
flowchart LR
 C[cmd / pcmd] --> G[地址和长度]
 G --> R[LD 发读与预留]
 R --> B[B 口]
 B -->|返回| F[(共享 Chunk RAM)]
 F -->|选段及释放| L[LD 写寄存器]
 L --> T[(TMEM)]
 T -->|ST 读返回| P[拼接和掩码]
 P --> F
 F -->|SRUN| B
 G --> P
 F -. 可选状态流 .-> E[SE]
 E -. 更新段 .-> P
 L --> D[顺序完成]
 B -->|写确认| D
```

### 3.2 子功能与状态

| 分区 / 代码锚点 | 数据及内部状态 | 推进条件与实现要求 |
|---|---|---|
| 命令 busy、ackw | 256 位 cmd_t、在途类型 | 空闲或可排队才预约。复位清任务有效性 |
| 地址生成 gd | WA 位字地址、32 位 n、sw、so、ic、ns、nc | sw 段对齐，so 补偿头偏移，ic 块对齐 |
| 队列 pcmd、sl_q、sl_f、sb | 排队命令及前后任务状态 | LDQ=2 才启用，按发射顺序回 done |
| 读引擎 ld_req、ld_iss | 块地址与 cleft | 有信用才请求，获准才减数 |
| 返回 RAM、wp/rp | D×8 位项，occ、cnt 各 PW+1 位，PW=log2(DEPTH) | 按序收数据，读响应无 ready |
| LD 拆段 seg_end、ld_eat | 8 字及 lane 使能 | 寄存读取，末有效段出缓冲后可复用槽 |
| TMEM 读 st_rd、st_pend | 8 路 32 位地址和数据 | adv 保护拼接级，地址、掩码与读延迟配对 |
| ST 拼接 cbm、lm | D 字节数据，CW 位字掩码 | st_push 按完整或末部分块入队 |
| ST 发送 st_wq、st_wn | 每批至多 32 块 | st_iss 才出队，最后不足一批也要送出 |
| 完成 ld_fin、ackw、sb_fin | done、err | 读看末写，写看排空。err 为 WAITW 超时，不表示 AXI 错误 |

### 3.3 LD：预留在先，最后写落地才完成

```mermaid
flowchart LR
 A[锁存起址和 n] --> B{有可用槽}
 B -->|是| C[B 请求获准后预留]
 C --> D[按序收返回]
 D --> E[寄存读出有效段]
 E --> F[写 TMEM]
 F --> G{末段落地}
 G -->|是| H[done]
 G -->|否| E
 B -->|否| I[等待末段释放]
 I --> B
```

请求、接收、交付可并行。普通 LD 的 occ_next=occ+ld_iss−ld_eat，cnt_next=cnt+b_rvalid−ld_eat。保持 0≤cnt≤occ≤DEPTH。未回块数为 occ−cnt。返回时不能再尝试分配 FIFO。最后一块释放不等于最后一次 TMEM 写入。

### 3.4 ST：合并、批量发送与确认

```mermaid
flowchart LR
 A[读 TMEM] --> B[段数据与 mask 对齐]
 B --> C[末有效段形成块]
 C --> D[(共享 RAM)]
 D --> E{满 SRUN 或末批}
 E -->|是| F[获准后逐块写]
 E -->|否| A
 F --> G[末块已接受]
 G --> H[等 wr_idle_i]
 H --> I[done]
```

普通 ST 的 occ_next=occ+st_push−st_iss。写队列满时阻止覆盖。部分块使用 lm[rp]。SRUN 是内部 B 口组织，不能推导出 AXI 一定生成 32 拍突发。

### 3.5 排队及前后命令

LDQ=1 时 rdy=!busy；LDQ=2 时 rdy=!(sl_q 或 sl_f 或 sb)。第二条 LD 可在前一条读请求全部发完后提前发读。前序 ST 处于确认等待时，检查 q_ov，不得提前读相交字。LDA 不跟在 ST 的等待期启动。前后读共享顺序队列，后命令不得越过前命令的最终交付。

连续 ST 的 go_s 允许后命令先收集 TMEM 数据。前一条以 sb 保留待完成状态，新写批必须等待 sb 清除，否则全局 wr_idle 无法单独归因。WAITW、DSTEP、STREAM 不与其他命令并行。DMA 的共享 RAM 不缓存 MXU 权重。LDQ=2 也无法绕过单在途 SEQ。

### 3.6 参数选择

| 参数 | 上游默认 → A / B 建议 | 约束、资源影响 |
|---|---|---|
| D、LANES | DMA 叶模块 32 B、8 → 128 B、8 | D/4 与分段按 2 的幂配置。保持 MXU、前端、ISA 同步 |
| DMA_DEPTH | 128 → 128 / 先 128 再扫 | 2 次幂且≥SRUN；数据区 DEPTH×D，另有掩码与控制 |
| DMA_LDQ | 1 → 1 / 1 | 仅 1、2；并行 SEQ 再试 2 |
| SRUN / RUN | 局部常量 32 / 64 | 普通 ST 一批 32，状态流一轮 64。保留 SE 时不试小于 RUN 的深度 |
| HAS_DSTEP / SE_R | 1 / 0 → A 按映像，B 0 / 0 | HAS_SS 还要求 LANES=8、D≥32。独立引擎 SE_R>0，SR 取不超过 SPC 的 2 次幂 |
| DSTEP2 / ST16 / ST16S | 0 / 0 / 0 → 关闭 | 双路、矩阵 16 位模式（1=e6m9、2=bf16）、单侧转换；不定义普通 LD/ST 转换 |
| QONCE / LDA | 0 → 0 | 开启时 ALANES≥8、为 2 次幂、整除 4W，2≤W≤16，另核 QUANT 写宽 |
| AW / WA | 32 / 32 → 32 / 32 | WA=max(32,AW−2)。不同于 PS 描述符 64 位及历史 AXI 物理地址 40 位 |
| NCH / CB / CHASH | 历史壳 2 / 64 B / 0 | Native 通道按 64 B 交织。B 改为单 HP 需重新合流与排序，不能只改 NCH |


<a id="se"></a>
## 4. SE 状态流引擎与裁剪

### 4.1 原始状态流路径

依据 [STREAM 设计][stream]、[DMA][rtl]、[VPU][vpu]、[SE tail][tail]。SE_R=0 时共享 VPU slot-0 的部分和及折叠树，后续计算在 otpu_se_tail；SE_R>0 且能力满足时可另设 otpu_se_eng。两种路径的资源冲突不同。

```mermaid
flowchart LR
 A[DSTEP 字段或 STREAM 描述符] --> B[DMA 申请 SE]
 B --> C[TMEM 填入向量和标量]
 C --> E[归约及 SE tail]
 D[(DDR 状态矩阵)] -->|按行分段| F[读缓冲]
 F -->|ss_in_d| E
 E -->|ss_y_d| G[收集更新段]
 G -->|写批| D
 E -->|ss_o_d| H[TMEM 行结果]
```

共享模式下等在途 VOP 清空并获 ss_gnt，再填充。流执行期间保持 ss_req。ss_pe 允许推进，缺输入或更新段空间不足时停顿，末输入后仍要送推进拍排空。DMA 收集输出段并写回，行结果写入 TMEM。不能在最后输入送入时释放引擎。

### 4.2 状态差异

| 项目 | Gated DeltaNet | LFM3 门控短卷积 |
|---|---|---|
| 状态 | 分头递归矩阵 | 每层 6 个有效历史向量，每向量 2048 项 |
| 更新 | 流读矩阵，归约、更新及写回 | 每步产生一个新向量，替换过期槽 |
| 计算 | 状态矩阵与向量耦合 | 7 个 tap 按通道乘加，末端门控 |
| 映射 | DMA＋共享或独立 SE | LD/ST＋VPU；前后投影归 MXU |

### 4.3 裁剪门槛

1. 编译器扫描所有可达指令、flags 与目标能力，关闭 DSTEP、STREAM、DSTEP2、ST16、ST16S 和不使用的 LDA。WAITW 先从白名单移除，原 DMA 无独立 WAITW 参数，若要物理裁剪须新增生成条件并检查 err、ww_held 及板级等待逻辑。
2. [slice][slice] 中 HAS_SS=HAS_DSTEP 且 LANES=8 且 D≥32。VSIG、FSUM 的连线也受 HAS_SS 限制。按 [VPU Spec][vs] 对比普通 VOP、保留 C8 关闭复合函数、保留 C8 开启复合函数。禁用后由编译器选择已验证的基础向量序列，核对 IMEM 余量与舍入。
3. 保留普通 Chunk RAM、LD/ST、VPU 通用归约、SW 写确认。专用描述符、填充路径、流状态寄存器、更新段缓存和 SE 尾部先依参数综合，再用层次报告判断残余。不要按文件名整份删除。
4. 同步目标描述、能力寄存器、[ISA 模拟器][sim]、加载器白名单和测试。DSTEP 对应 CAPS bit6、QONCE 对应 CAPS2 bit24。缺能力时拒绝旧映像并重编。历史精简实验同时改动 PAIR、DSTEP、OUTER，不能据此单独归因 SE 的资源收益。

### 4.4 保留的研究入口

先沿用环形地址与 VPU。若历史读等待或状态指令占据关键路径，再按 §7.6 评估专用地址生成、卷积和门控。复用状态流握手思想，不复用 DeltaNet 的数学语义。

<a id="ports"></a>
## 5. 接口与时序协议

### 5.1 信号组

表中箭头为生产者到消费者，斜线隔开的同组信号按序给出宽度。DMA、slice、TMEM、VPU 使用核心 clk 域，DMA 接 rst_dma。复位清有效状态，不依赖 RAM 清零。

| 端口或信号 | 方向 | 位宽及单位 | 接受、回压及完成 |
|---|---|---|---|
| start、cmd | SEQ → DMA | 1、[cmd_t][pkg] 256 bit，含解析后的地址 | rdy 预约后只发一次寄存启动脉冲，不能当持续 valid |
| rdy、done、err、ww_held | DMA → slice | 各 1 | rdy 表示可接新命令，done 顺序返回。后两项为 WAITW 超时及持有条件达成事件 |
| t_ren、t_raddr、t_rben、t_rbad | DMA → TMEM | 各路使能 8 位，地址各 8×32 位字索引 | P_DMA 逻辑 lane 与按 bank 的请求，依 TMEM 配置选择；按发读时刻对齐返回 |
| t_rdata | TMEM → DMA | 8×32 bit | 固定返回，无逐拍响应 ready，ST 必须提前保证接收空间 |
| t_wen、t_waddr、t_wdata | DMA → TMEM | 8、8×32、8×32 | W_DMA 写使能即提交到既定写流水，未选 lane 不改 |
| b_req、b_we、b_addr、b_wmask、b_wdata | DMA → slice | 1、1、WA 位字地址、32 字使能、1024 bit | b_req 且 b_gnt 才接受，拒绝时不得消耗数据。B 读按 Chunk 对齐 |
| b_gnt、b_rvalid、b_rdata、wr_idle | slice → DMA | 1、1、1024、1 | 返回无 ready，按序写预留槽。wr_idle 接内部 wr_idle_i |
| ss_req、ss_cfg、ss_gnt | DMA → SE，gnt 反向 | 1、按包定义 ss_cfg_t（24 位）、1 | 申请至释放保持独占，未授予不送有效流 |
| ss_fk、ss_fi、ss_fd | DMA → SE | 3、5、LANES×32 | 填充种类、索引与向量，配置保持至消费 |
| ss_pe、ss_in_v、ss_in_d | DMA → SE | 1、1、SR×LANES×32 | 推进与实数据有效分开，尾部允许空泡 |
| ss_y_v、ss_y_d、ss_o_v、ss_o_d | SE → DMA | 1、SR×LANES×32、1、SR×32 | 按有效事件分别收更新段及行输出 |
| act_busy；act_we、act_row、act_idx、act_data | QUANT 经 slice → DMA；DMA → ACT | 1；ALANES、8、32 位字节索引、8×ALANES | 可选 LDA 让位给 QUANT，不能同拍双写 |
| asc_we、asc_row、asc_blk、asc_data | DMA → ACT | 1、8、16、64 | 记录与码同属一个行块，按 ACT 写流水发布 |

**关键差异**：[TMEM][tm] 内部存在 G_DMA 分组，但原 DMA 叶模块没有 t_gnt，b_gnt 只管 B 口。既有逻辑必须保证 DMA 固定服务，其他冲突组等待或重放。若要允许 TMEM 拒绝 DMA，必须新增接受事件、冻结段计数和掩码、保留已发读的返回空间，并同步修改完成时刻。原版验证应制造冲突并验证服务保证，不能向不存在的端口注入拒绝。

| 前端接口 | 方向与宽度 | 协议 |
|---|---|---|
| b_req/b_rdy、b_tag、b_rtag、b_rvalid | slice ↔ [板级前端][board]，各 1 | LOAD 使用装载器，运行时排除 ic_req 后 DMA 优先，b_tag=1 指 DMA 类，0 指 MXU。DMA 返回还要排除 ic_rv_i |
| a_req/a_rdy、a_addr、a_rvalid/a_rdata | MXU 经 slice ↔ 前端，控制 1，地址 WA 字，WG=1 返回 256 bit | 尺度请求独立排队，每口按序，不能将尺度量漏出带宽统计 |
| sw_req/sw_rdy、sw_addr、sw_wdata、sw_be | QUANT 经 slice → 前端，ready 反向 | SWW=1 时地址 32 位字索引，数据 32、掩码 4 位。sw_v 暂存可先接收 |
| n_cvalid/n_cready、n_cwe、n_caddr | Native → [历史桥][bridge]，ready 反向 | 每通道控制 1、行地址 25 位。命令与写数据分别握手，禁止重复接受 |
| n_wvalid/n_wready、n_wdata、n_wmask | Native → 桥，ready 反向 | 每通道 512 bit、64 字节使能位。持有未接受部分 |
| n_rvalid/n_rdata、n_wdone、n_err | 桥 → Native/壳 | 1/512、16 位完成计数、1 位错误。每通道按序回读，无返回回压 |
| m_ddr_ar*、m_ddr_r* | 桥 → PS，R 反向 | 40 位物理地址、512 位读数据，AR、R 分别以 valid 且 ready 接受，检查 RRESP 和 RLAST |
| m_ddr_aw*、m_ddr_w*、m_ddr_b* | 桥 → PS，B 响应反向 | 40 位地址、512 位数据、64 位 WSTRB。AW/W 独立握手，WLAST 正确，BVALID 且 BREADY 后检查 BRESP |
| 拟新增 sc_cmd、sc_in、sc_out、sc_commit | SEQ → 状态引擎 ↔ TMEM | 候选 8×FP32、lane mask、位置、层号和代数，标签位宽待定。valid/ready 停顿持稳，提交前不可覆盖旧状态 |

**历史硬件路径**：[壳][shell] 实例化 otpu_board，NCH=2、CB=64、CHASH=0。逻辑地址由 n_caddr、通道位、6 个零拼接。低 2 GiB 逻辑地址加 0x8_0000_0000 映射至 PS 高窗；逻辑 0x80000000～0x9FFFFFFF 映射到 0x60000000～0x7FFFFFFF，其余拒绝。首测只用已分配高窗，额外窗口不可默认占用。

[构建脚本][tcl] 请求核心 112 MHz、HP 332.8 MHz，经 AXI 时钟转换与位宽适配接两路 128 位 HP。桥侧 ARLEN=AWLEN=0、SIZE=6，读队列上限 32，写前等通道读清空。新工程逐通道核查 CDC、复位释放与宽度转换，禁止把历史频率当作本版时序结论。

### 5.2 典型时序

图表示事件依赖，不指定未经仿真验证的延迟。

```mermaid
sequenceDiagram
 participant S as SEQ
 participant D as DMA
 participant B as B口
 participant T as TMEM
 S->>D: LD 启动
 D->>B: 请求块0
 B-->>D: 未授权，保持
 B-->>D: 接受块0，预留槽
 D->>B: 请求块1并获准
 B-->>D: 返回块0
 D->>T: 分段写块0
 B-->>D: 返回块1，占已预留槽
 D->>T: 最后有效段写入
 D-->>S: 写落地后 done
```

```mermaid
sequenceDiagram
 participant S as SEQ
 participant T as TMEM
 participant D as DMA
 participant F as 前端
 S->>D: ST 启动
 D->>T: 读有效段
 T-->>D: 固定延迟返回
 D->>F: 拼块、掩码、发写
 F-->>D: 末笔请求被接收
 Note over D,F: 等写响应，禁止相交 LD 提前读
 F-->>D: wr_idle_i
 D-->>S: done
 S->>D: 后继同址 LD
```

并发例：B 输出寄存器空或下游接受时 b_rdy_i=1。无装载及 ic_req 时，DMA 与 MXU 同拍请求，DMA 获准，MXU 保持。返回按标签而非当前仲裁选择路由。TMEM 同 bank 冲突检查 G_DMA 获得服务及其他组恢复。SE 选配顺序为 ss_req → ss_gnt → ss_fk 填充 → ss_pe 推进 → ss_y_v/ss_o_v 收集 → 写排空 → 释放。

```mermaid
sequenceDiagram
 participant D as DMA
 participant B as slice B
 participant M as MXU
 participant T as TMEM
 D->>B: LD 请求块 n
 M->>B: 同拍请求权重
 B-->>D: B 可接收时授予 DMA
 Note over M,B: MXU 保持请求
 B-->>M: 下个无 DMA 竞争的可用拍授予
 B-->>D: 按源标签交回数据
 D->>T: W_DMA 写
 Note over T: 其他组同 bank 冲突时等待或重放
 B-->>M: 仅向权重消费者交付对应返回
```

### 5.3 依赖、排空与主机可见性

| 风险 | 责任和处理 |
|---|---|
| TMEM RAW、WAR、WAW | 编译器登记区间，SEQ 在旧写完成后放读、旧读结束后放写，相交写串行。DMA 局部排队不得越过依赖 |
| DDR ST→LD/MM、QST→MM | 足迹包含有效码、尺度、重叠字及必要读改写保护范围。不得用部分掩码推断相邻写一定安全 |
| 重排与合并 | 前端按通道保存源标签，保持 B 口返回顺序。禁止跨屏障、错误边界或存在相关性的事务合并 |
| WAITC 与单在途 | A 按实际能力加载匹配等待项；B 按 ISSUE_MODE 选择串行、记分牌或等待表，模式 1/2 必须保持来源归属及同址写排空。关闭 WAITC 不等于关闭所有硬件依赖 |

[原版 slice][slice] 中 b_rdy_i=!b_req 或 b_rdy。写排空要求 wr_idle 且 !sw_v 且 !(b_req && b_we)。读排空要求 rd_idle、!a_req、!(b_req && !b_we)、!b_rvalid_i 全成立。正常 HALTED 只说明发射结束。Shell 还要确认无错误、相关读写及桥响应排空，再发布本次完成号；PS 完成缓存同步后方可读回或复用缓冲。

### 5.4 复位、异常和恢复

- 启动前由 PS 验证会话、窗口、长度和所有权，Linux 使用 DMA 映射与同步，裸机按方向清理或失效缓存并执行屏障。控制字与数据不得跨所有权范围共享未保护缓存行。
- 原版 DMA err 只覆盖 WAITW 超时。历史桥给出 n_err。新壳要求锁存首错来源、地址、方向和任务号，遇越界、RRESP/BRESP 错误或超时停止新发射，禁止发布成功。
- 已接受的事务不可假设被复位撤销。先隔离新任务、排空或安全丢弃旧响应，再复位相关控制域和 FIFO 指针。无法证明排空则整条路径协调复位，受影响 KV/卷积槽失效，从可信前缀重建。
- 信用越界、空读、失序作为仿真致命断言。硬件粘滞错误和超时阈值为新增要求，待 Shell 联合冻结。

<a id="reuse"></a>
## 6. 复用与设计差异

| 原始入口 | v1 处理 | 同步变更 |
|---|---|---|
| [DMA][rtl] 常规地址生成、掩码、RAM、ld_fin、ackw | 直接复用，先不动流水 | 模块用例锁定语义 |
| [包定义][pkg]、[SEQ][seq]、[等待项][wait] | 保持指令与已解析宽度，B 简化并发 | 配置检查、程序重编 |
| [VPU][vpu]、[尾部][tail] | 条件裁剪 SE，保留基础归约 | 能力与复合函数回退 |
| [ACT][act]、[QUANT][quant] | LDA 关闭，QST 按 KV 配置保留 | SW 与 B 协同排空 |
| [MXU][mxu]、[Native][native] | 先保留权重预取、分源 FIFO、通道标签 | 内部仲裁改动需与读者联验 |
| [板壳][shell]、[桥][bridge] | 外部专用封装，移植时重核窗口、AXI、CDC | PS 驱动与位流能力绑定 |

建议项目层新增同端口 wrapper，以 elaboration 参数选择原版或候选实现。仿真和综合使用同一文件清单与宏定义，固定顶层参数、依赖和随机种子。每轮只替换一处，先比最终字节和协议，再看周期。固定延迟发生改变时必须修改配套接收端。


<a id="research"></a>
## 7. 后续优化与研究方向

| 优先级 | 瓶颈证据或待测假设 | 修改位置与 ISA | 预期收益和代价 |
|---|---|---|---|
| P0-1 裁剪与调参 | 七份轨迹未使用状态流 | DMA、VPU、能力配置；不改基本编码 | 减少资源；可能损失复合函数 |
| P0-2 历史预读 | 78 次历史 LD，串行依赖可能暴露延迟 | 编译器、SEQ、TMEM；先沿用 LD | 隐藏读等待，增加活跃区 |
| P0-3 供数调度 | B 口竞争，通道写前排读 | slice、Native、桥；无 ISA 变化 | 减少缺数；增加公平性与定时风险 |
| P1 权重预取 | MM 主导逻辑字节，等待占比待测 | MXU、前端；先内部实现 | 隐藏启动间隙，可能浪费带宽 |
| P1 常量驻留 | 重复的小数据读取 | 编译器、TMEM、DMA | 减少启动，挤占 BRAM |
| P1 专用状态引擎 | 历史与乘加交替 | DMA、VPU，候选 SCSTEP | 缩短状态路径，增加 DSP 和一致性成本 |
| P2 双 DDR | 单组 PS DDR 可能饱和 | Shell、布局、前端 | 增加独立带宽，增加控制器与重排开销 |

### 7.1 P0-1　功能裁剪与缓冲参数

1. V0 固定完整 A，跑 PC 4 的 448 块 LD、PC 15 的 64 块 ST、PC 318 的 17 字 LD，记录请求、TMEM 写回、FIFO 峰值及资源分项。用真实 p16 流作为整步对照。
2. V1 关闭专用 SE，分别验证基础 VOP 与 C8 对照。V2 另禁 WAITW、LDA 等未用入口。已关闭参数不重复记省下的资源，比较综合后实际保留逻辑。
3. V3 在无 SE 时扫 DEPTH=128/64/32，对应 16/8/4 KiB 裸码区。先 LDQ=1；并行 SEQ 再试 2。原版 SRUN=32 小于等于 DEPTH 为硬约束，16/8 档须先参数化 SRUN 并复验整批、末批和计数器。状态流另有 RUN=64 的信用要求。
4. V4 仅在报告显示残留控制逻辑代价明显时重构。交参数、端口兼容表、层次利用率及 T1–T8 结果。同频同结果下选择实际减少 RAM 或逻辑且整层周期不恶化的最浅档。宽度限制导致 BRAM 不降时优先保留深队列。

### 7.2 P0-2　短卷积历史预读与缓存

[适配 convolution()][model] 生成 bx=B×x，逐 tap 读取历史，再乘 C 并输出投影。按 [lfm2._ring_rows][ring]，K=7，动态访问用 2K=14 行：行 0 为临时行，1～7 为主槽，8～13 为前六槽的镜像。静态位置 p 写 1+p%7，当 p%7<6 时再写后移 7 的镜像。运行参数路径用 w=(p+1)%7，写 w 和 w+7。w=0 时涉及临时行。不可把两类位置的目的地址硬编码成同一组。

因此 p16 写 26 行而 p6 只写 13 行。每行 FP32 为 8192 B。当前静态位置仅取 min(p,6) 行；未填满的历史按模型初始条件处理。删镜像会改变地址公式及静态/常驻程序交接，必须连同编译器、初始化和跨轮恢复一起改。

| 格式 | 单层 6 行 | 13 层 6 行 | 13 层 7 槽 | 13 层原 14 行布局 |
|---|---:|---:|---:|---:|
| FP32 | 48 KiB | 624 KiB | 728 KiB | 1456 KiB |
| BF16 | 24 KiB | 312 KiB | 364 KiB | 728 KiB |
| INT8 | 12 KiB | 156 KiB | 182 KiB | 364 KiB |

表中后两行为候选裸数据，未计独立尺度、对齐和有效位。紧凑六行环必须先读出最旧项再覆盖，不能照搬先写本步再读历史的顺序。

```mermaid
flowchart TB
 subgraph A[原顺序]
 M1[输入 MM] --> S1[生成并存 bx] --> L1[历史 LD] --> V1[有序乘加]
 end
 subgraph B[候选提前读取]
 I[确认旧槽可读] --> M2[输入 MM]
 I --> L2[独立历史 LD]
 M2 --> S2[生成并存 bx]
 S2 --> V2[按原顺序乘加]
 L2 --> V2
 end
```

**实验**：先复查 [hoisted_conv][hoist] 与[原始记录][expdata]。架构 v2 记录 pos=7、15、16 的单行真实权重 ISA 对照逐位一致，TMEM 分配峰值增加 24 KiB。该结果仅支持对应功能样例，不证明硬件已重叠。

- 先测提前 0/1/2 行，再按空间扩展到 3/6。冻结相同模型与编译布局约束，分别统计纯搬运拍、MM 重叠拍、分配峰值及整层周期。提前两行的有效数据为 16 KiB，分配峰值还受其他临时量存活影响。
- 串行 B 前移只能改变次序。并发需要允许独立指令发射，或在保证不可见、可取消和地址安全的前提下在硬件内部预读。先不加 opcode。
- 比较 FIFO 暂存、部分层静态驻留和紧凑环。多行 Prefill 优先转发组内历史，跨组只提交已完成位置。测试 0、1、5、6、7、13、14、15、16、127，跨轮续写与新会话隔离。

交位置到物理行映射、各版本状态快照和等待图。任何槽覆盖、数值漂移或 TMEM 越界退回原序列。若仅改变排序而整层没有改善，保留最浅预读或关闭。降精度按[算法质量门槛][alg]单测。

### 7.3 P0-3　面向负载的访存协同调度

**先定位在哪一级排队。** [slice][slice] 的 B 仲裁只比较 DMA 和 MXU 等 B 请求；[Native][native] 每通道的基础优先次序为 A、SW 填充读、SW 最老写、B、可选 W。历史配置 NAT_FILL 默认开，SW 不完整 beat 可能先读再合并整拍。桥还有写前等读队列清空的开销。改变 B 优先级不能直接消除桥内排空。

```mermaid
flowchart LR
 M[MXU 码] --> R[B 选源]
 D[DMA] --> R
 M -. FIFO 水位 .-> R
 R --> B[B 队列与标签]
 A[尺度 A] --> C[分通道仲裁]
 Q[QST SW 合并与填充] --> C
 B --> C
 C --> X[Native 至 AXI]
 X --> F[返回标签与信用]
 F --> M
 F --> D
```

1. **重放并分类**。固定 p0/p15/p16 W8 和混合映像。采样 B 双请求、A 等待、SW 填充、桥读未清、首个权重返回到消费的间隔。单在途无实际争用时另用受控并发激励，分列压力和模型结果。
2. **只改 B 层**。原 DMA 优先对照 MXU 优先、轮询、加权轮询。在可授权拍才更新轮转状态。水位版用 MXU 剩余可消费数据与 DMA 剩余信用，加等待年龄兜底。不得让已授予的写批中途更换请求身份。
3. **再改通道层**。在相同 B 策略下对比读写分批与关键路径优先。优先服务阻塞后继的已就绪请求。设置最大连续服务数和老化阈值，数值由延迟分布扫描。先保证 SW 填充可返回、写可排空，再放行依赖读。
4. **保护正确性**。源标签、槽号和返回空间与接受同步分配。受阻时保持已选命令，不允许后请求绕过同址写。预留排空资源，禁止写队列等读槽而读槽又等同一写队列释放。公平性按下游持续可接受且无依赖的机会计数。

交每源等待 P50/P95/最大值、饥饿事件、读写切换、有效带宽与整步延迟。MXU 组负责水位语义，DMA 组维护选源及信用，Shell 组观察 HP 握手与时钟。若仅压力用例获益，或长尾写延迟失控，则不替换默认策略。

### 7.4 P1　跨块和跨矩阵权重预取

先复用 [MXU][mxu] FIFO 与早启动。p16 PC 13 是 1×2048 乘 6144×2048 的转置。W8 读码 12582912 B、尺度 122880 B；W4F PAIR 读码 6291456 B、尺度 417792 B。码减半，尺度增加。按实际布局与流次序配对。

**可复算预算**：假设预取 16 个连续输出行的完整 K 维，W8 每行 2048+20 B，双缓冲 2×16×2068=66176 B；混合该矩阵每行 1024+68 B，对应 34944 B。均未加端口取整和标签。若可消费带宽是 16 B/核心拍、往返 100 拍，至少提前 ceil(1600/128)=13 个等效块覆盖在途，另加实际抖动余量。这是设计示例，A/B 要分别测速；若平均供给不足，增加预取深度只能延后缺数。

按原 FIFO → 加深及调整提前量 → 下一 MM 安全描述符 → 独立预取器四档对照。标签含模型代数、矩阵、块号、格式和码/尺度有效位。冲刷后丢弃旧代返回但必须归还信用。只读静态地址先内部实现；只有跨控制流需要提示时再评估编译元数据。显式异步提交与等待才立项 ISA 扩展。交命中、浪费、首块缺数、BRAM 与整网周期；若总带宽饱和且缺数不降则停止加深。

### 7.5 P1　常量驻留

按模型版本及实际地址区间去重，测跨层、跨 token 重用距离。p16 的 RoPE 22 次访问仅覆盖 4 个 256 B 区间，先用编译器复用 TMEM，不能跨位置误用。Q/K Norm 合计 11 KiB，四类归一化 768 KiB，tap 728 KiB。先试小表静态驻留，再在相同容量下比较按层保留、替换缓存及低精度常量。

冷启动计装填和切换，稳态报请求与字节命中率、节省的 B 请求和新增 RAM。模型切换使常量失效，位置变化使相关 RoPE 条目失效。优先不改 ISA。输出容量曲线与访存轨迹；若复用距离超过容量、挤占工作区或端到端无改善，保留直接 LD。

### 7.6 P1　短卷积状态引擎

```mermaid
flowchart LR
 C[位置及层号] --> G[环形地址生成]
 G --> H[(历史行)]
 X[投影分量 B 与 x] --> U[计算 bx]
 U -->|当前项| P[按 lag 顺序乘加]
 H --> P
 K[(tap 参数)] --> P
 P --> V[乘门控 C]
 V --> T[TMEM 输出]
 U --> W[待提交状态]
 W -->|旧读完成后| H
```

| 档位 | 实现 | 成本与判定 |
|---|---|---|
| 原序列 | LD/ST＋VOP | 作为逐通道参考 |
| V1 | 专用地址、槽位和预读，VPU 计算 | 增加控制 LUT、FIFO；先验证环回 |
| V2 | 再加入按通道并行的 7 tap 乘加 | DSP 和 tap RAM 增加，先复用乘法器，再扫并行度 |
| V3 | 融合 bx、末端门控及更新 | 多读口和写缓冲，检查浮点次序及反馈时序 |

**SCSTEP 候选，编码待分配**。V3 输入为 TMEM 中 B、C、x 的基址或有界描述符，另含输出字地址、DDR 状态及 tap 字节基址、通道数、位置、环布局、精度与会话代数。首测 FP32、2048 通道，读三个向量、七行 tap 和至多六行历史，写一行输出及匹配布局的状态槽。V1/V2 另列能力，不能把不同结果范围复用成同一未区分语义。

先算 bx=B×x，累加器置为 bx×tap[6]，依次加 lag 1…min(6,p) 对应的 history×tap[6−lag]，再乘 C。保持参考中的逐步舍入，不能擅自用 FMA 改变结果。锁定旧读后发布新状态，背压冻结索引和部分和。仅在输出可读、状态写确认后完成。等待范围保守覆盖环区和输出，发生错误废弃本位置。能力位、编译 lowering、模拟器、调度与 RTL 同步开发，无能力回退原序列。先做独立数值模型及周期预算，有整层净收益才申请编码。

### 7.7 P2　独立 PL DDR

按[板卡指南 UG1182](https://docs.amd.com/api/khub/documents/rt6tROKcAceWoROXFPMY5w/content)与顶层清单，PS DDR 4 GiB、PL DDR 512 MiB，容量不能直接拼接。历史 HP0、HP1 共享 PS DDR。PL DDR 需独立控制器、引脚时序、校准、CDC、预加载和错误恢复，历史壳未接通该路径。

| 方案 | 放置 | 首个可判定实验 |
|---|---|---|
| A | PS 存全部 | 单 HP / 双 HP 同输入测实际带宽与资源 |
| B | PL 放 KV 和历史 | 测状态尾延迟和竞争，短文本收益可能受限 |
| C | PL 放部分层或 LM Head | W8 词表按逻辑 264704000 B，核实打包及预留空间后试独立流送 |
| D | 同一矩阵跨两套 DDR 分块 | 按实测速率切分，码与尺度一致分区，返回按块号重排并共用 MXU |

优先 C，测出双路可并行且合流不堵后再试 D。新增物理区域由映射表选路，不将旧高窗或额外 PS 窗口误作 PL DDR。若无法透明映射，再扩展描述符而非直接改基本指令。交控制器资源、预加载、稳态带宽、能耗与首词对照。

### 7.8 其他有证据的探索

- **转置 V 写入**：每步 44 条 V 追加，步长 128 B。对照现有 SW 合并、NAT_FILL 与支持掩码时的直接写。计填充读、WSTRB 有效比例和后继 MM 等待。先验证相邻字节与一致性，不能只关填充位。
- **二维搬运或描述符链**：只有分段数量造成可测发射空洞，才考虑描述符预取、逐段边界检查及错误定位。先用编译器生成连续 LD/ST 参考，微码不能跨越依赖。空闲 bank 使能和寄存器门控以开关活动证据为准。
- **外部参考**：[LlamaF](https://arxiv.org/abs/2409.11424) 的 TinyLlama 1.1B、ZCU102 与 PS 对照适合参考矩阵向量流水和软硬划分；[FlightLLM](https://arxiv.org/abs/2401.03868) 的 U280、LLaMA2-7B、batch=1 研究可参考低比特供数与片上复用。两者均未验证本项目 A/B/SW 端口协议。结合 [OpenTPU 实验目录][explore] 的 tmem_nocopy、tmem_pump 和 mx_mxu 评估片上端口代价，单独控制频率变化。

### 7.9 统一研究交付

每个候选保留原版、单开、组合配置及回退记录。交源码差异入口、编译/位流配置、输入哈希、波形或计数、资源及时序报告。先淘汰功能失败者。资源优化要求同频实占下降且无显著性能回退；性能优化要求相同质量下整层改善超过测量波动，再进入整网。不可累加多项重复节省。

<a id="test"></a>
## 8. 功能验证与性能评估

### 8.1 三层对照

独立 Python Golden Model 用字节数组按 i 顺序复制 4 字节，另用范围交集推导每个块的有效字集合，不直接调用 RTL 地址表达式。初始化前后保护字，保存指令、寄存器、源数据、目的快照和随机种子。状态参考按逻辑时间维护最近六行，再映射物理槽，避免与同一环函数相互证明。

[ISA][sim] 核对最终字与状态；事务模型核对地址、掩码、顺序和未改动区；RTL 核对逐拍接受、背压、信用和提交。JSON 仅提供地址及执行信息，真实数据需从固定权重回放另行导出。

### 8.2 验证环境与用例

Driver 驱动命令及存储模型。DDR 模型分离请求接受、返回和写确认。TMEM 固定返回，另接真实仲裁器。MXU、QUANT 注入并发。Monitor 在 DMA、slice、Native 和 AXI 分层记录，Scoreboard 以源、任务、逻辑字位置核对。

| ID | 激励 | 通过条件 |
|---|---|---|
| T1 | LD/ST 0、1、8、32、33 字；偏移 0、1、7、29、31 字 | Word 到 Chunk 映射正确，零长无请求 |
| T2 | §2.4 三例、窗口末字、随机长度、越界、跨 4 KiB | 哨兵不变，非法输入发射前拒绝，合法跨界拆分 |
| T3 | 448 块 LD、FIFO 满、连续返回、长响应延迟、TMEM 冲突 | 每请求一次返回，原版 DMA 固定服务，无覆盖、空读 |
| T4 | 部分写、31/32/33 块、ST 紧接同址 LD | 掩码正确、末批冲刷、后读可见 |
| T5 | LDQ=1/2，LD→LD、ST→ST、ST→不相交 LD，随机 B 停顿 | 无重复命令，done 顺序一致 |
| T6 | MXU 抢 B、A 尺度读、QST 与 ST 并发、V 追加后读 | 无错路由，写确认排空，与串行结果相同 |
| T7 | 发出未回、末写未确认时复位；RRESP/BRESP 错、超时 | 禁止错误发布成功，旧返回隔离，干净重启通过 |
| T8 | SE 开关、基本与复合 VOP、WAITW 超时、LDA 与量化冲突 | 有能力者与参考一致，缺能力者明确拒绝 |
| T9 | 历史不足、环翻转、多行尾组、会话切换 | 输出和所有有效槽与对应布局参考一致 |
| T10 | 真实 Prefill、首词、Decode、W8/混合/精简全轨迹 | 同格式逐步比较 TMEM、KV、历史、logits 与 token，独立记录未覆盖范围 |

**断言与覆盖**：检查 0≤cnt≤occ≤DEPTH（LD）、响应必有预留、写使能不得越界、被阻塞的已选请求保持、同一命令只完成一次、未写排空不结束 ST、错误后禁止新提交。活性断言假定下游有限时间内服务。交叉覆盖长度×偏移、队列×冲突、写批余数×回压、复位阶段×在途类型。不可达项附理由。

### 8.3 基线等价性

原版与候选使用相同命令和初始存储，回压按事务编号回放。内部周期可变。固定 TMEM 读延迟、字节顺序、命令提交、可见性及接口握手不变。允许合法请求合并时按屏障间有效写集和每次可见读结果比较，不能只比最终 DDR。

在 OpenTPU 根目录准备 pytest、项目依赖与 Verilator 后，先运行现有测试（本次未执行）：

```bash
python -m pytest -q -rs tests/test_dma_ldq.py tests/test_native_dram.py tests/test_waits.py
python -m pytest -q -rs tests/test_stream.py tests/test_stream_rtl.py tests/test_dma_lda.py
```

[test_dma_ldq][ldt] 的 directed、random、buffer_full、overlap 先作回归入口。记录实际参数、PASS/FAIL/SKIP。跳过不算通过，旧测试不代替板桥错误注入。

### 8.4 性能计数器

优先复用 slice 的 perf_t、pf.mac、pf.bwait、mxu_level、mxu_starve、mxu_block、dma_breq 与 B 授予信号。perf 事件存在寄存延迟，采样窗口须对齐。以下为建议统计名，不代表已有寄存器。默认各自时钟域 64 位饱和计数并置溢出标志，峰值项 32 位取最大。空闲时清零，按 RUN 编号锁存，跨域读一致快照。

| 观测项 | 计数点、条件与单位 |
|---|---|
| dma_busy_cycles | DMA 至少一个未完成任务，每核心拍最多加一 |
| dma_ld_cycles / dma_st_cycles | 各类有在途任务的拍数，LDQ=2 允许重叠，不能直接相加 |
| dma_ddr_wait_cycles | 分列有效 B 请求未获准、已发未回且无段可交付、末写排空 |
| dma_tmem_wait_cycles | 只在新增可停顿接口按请求未授予计。原版标不适用，另计 DMA 导致其他组等待 |
| dma_read_bytes / dma_write_bytes | 有效 LD 提交字或 ST 接受掩码置位数×4。另计 B 请求×D |
| dma_fifo_full_cycles / dma_fifo_empty_cycles | 需新槽而满、需交付而无返回，排除空闲 |
| dma_outstanding_peak | 读请求已接受未回数量最大值，独立于桥队列峰值 |
| mxu_starve_cycles | 采样有效任务内的 pf_starve，交叉核对尺度、激活未就绪和依赖等待 |
| ddr_rw_switches | 各 Native 通道相邻已接收命令方向变化次数，只代表命令切换 |
| prefetch_hit / prefetch_waste | 首次需求命中有效标签次数、失效前未消费的预取 B |
| axi_beats / axi_useful | HP 侧 R 与 W 分开按握手计，写有效字节按 WSTRB。读有效载荷另从消费者追踪 |

同拍多个阻塞可同时打标，独占归因时按“未发射 → 信用不足 → 端口拒绝 → 返回等待 → 写排空”记录首个阻塞。检查分解总和不超过对应窗口。

### 8.5 综合、时序与板测

下表均为待测。资源按 LUT/FF/DSP/BRAM36 等效给出，既看模块层次也看全设计。

| 版本 | 资源四项 | 布线 MHz | LD/ST 拍 | 有效 GB/s | MXU 缺数拍 | W、J/token | 首词 ms、Prefill/Decode token/s |
|---|---|---|---|---|---|---|---|
| V0 完整 | — | — | — | — | — | — | — |
| 精简 | — | — | — | — | — | — | — |
| 缓冲调参 | — | — | — | — | — | — | — |
| 历史预读 | — | — | — | — | — | — | — |
| 动态仲裁 | — | — | — | — | — | — | — |
| 权重预取 | — | — | — | — | — | — | — |
| SCSTEP | — | — | — | — | — | — | — |

- 固定 XCZU9EG、工具版本、实现策略、种子、核心/HP 时钟、窗口、量化、序列和输出模式。对齐 p0/p15/p16 执行范围；板测建议 16 输入、至少 8 步生成，冷暖分组，报告次数、中位数和 P95。
- 有效带宽=有效字节/实测秒数。HP 数据拍利用率=有效传输拍/观察拍，载荷效率=请求有效字节/对应总线字节，读写及接口分别统计。指令、RTL 拍、AXI 拍与实际 DRAM 访问不能互相替代。
- 检查 setup、hold、pulse width、CDC、未约束路径，重点查 B 选源、信用比较、拼接掩码和宽 FIFO。多档实现验证 Fmax，不由单次 WNS 直接外推。
- 首词从提交到首个可用 token，Prefill 按输入位置计，Decode 从首词后计生成间隔。PL 时间单列。功耗标明 SAIF/VCD 来源与覆盖、频率和温度；实板注明电源轨和空闲扣除，窗口能量除有效生成数。

<a id="plan"></a>
## 9. 阶段性交付

| 阶段 | 主责与协作 | 交付及退出条件 |
|---|---|---|
| 1 范围 | DMA 牵头，SEQ、TMEM、Shell | 冻结目标、B 口、固定 TMEM 服务、窗口、错误与排空条件 |
| 2 参考 | DMA 独立建模，编译器供向量 | Python 事务模型、轨迹清单、掩码样例，T1/T2 通过 |
| 3 RTL | DMA 独立封装，存储组联调 | LD/ST 基线与 T1–T7 波形，原版对照一致 |
| 4 裁剪 | DMA、VPU、SEQ | 能力矩阵、T8、资源和时序扫参，确认保留配置 |
| 5 历史 | 编译器、DMA、VPU、TMEM | T9、槽位快照、峰值和重叠报告，越界或无益即回退 |
| 6 供数 | DMA、MXU、QUANT、Shell | 分源计数、T6/T10、整网对照，确认净收益 |
| 7 专用化 | 算法、ISA、DMA、验证 | SCSTEP 语义、模型及板测门槛，达标再决定编码 |

**首轮评审需冻结**：选用 A 的复现映像还是 B 的重编映像；是否保留 C8；仲裁改动的维护边界；单 HP 合流与地址窗口；复位后谁隔离旧响应；允许的资源增量和最小整网收益。先完成 T1–T7，再讨论新增指令。

<a id="config"></a>
## 10. 宏定义与参数设计

**先区分三类缓冲。** `DMA_DEPTH` 保存 DMA 事务数据，`FIFO_DEPTH` 传给 MXU，桥侧读队列记录外部在途请求。增大其中一项不能替代返回信用或写可见性检查。

**配置入口**　见[架构 §8](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#config)。拟用 `HSA_DMA_VARIANT` 静态选择 0 原核、1 裁剪核、2 试验核。宏只按 §8.2 隔离环境和观测逻辑。下列“拟”项均为待实现设计，扫描值不代表已经通过验证。

### 10.1 参数传递与派生约束

| [slice][slice] → [DMA][rtl] / 访存前端 | 类型及建议值 | 约束和选择方法 |
|---|---|---|
| `D/LANES/AW` | 上游 128 B/8/32 bit | D/4=32 个 32 位字，满块理想 4 个八路提交组。WA=max(32,AW−2)，跨窗末字先用扩位地址判断 |
| `DMA_DEPTH/DMA_LDQ` → `DEPTH/LDQ` | 上游 128/1 | 深度为 2 的幂。普通路径至少 SRUN=32，保留状态批处理至少 RUN=64。LDQ 只取 1、2。128 档裸数据 16 KiB，另计标志和地址 |
| `HAS_DSTEP/SE_R/DSTEP2` | 精简组 0/0/0 | 实际 DMA.HAS_DSTEP 接 HAS_SS。SE_R>0 且 HAS_SS 才有独立路径，SR 为不超过 SPC 的合法 2 次幂。原 SE 用于 DSTEP/STREAM，与七抽头更新分开 |
| `ST16/ST16S` | 上游 0/0 | 1=e6m9，2=BF16，单侧转换须有对应状态格式。不得用 ST16 切换普通 LD/ST 或卷积历史精度 |
| `QONCE/QUANT_SWW` | 上游 0/1 | LDA 与 QACT.ST 共开。按 §3 检查 ALANES≥8、为 2 的幂且整除 4W，2≤W≤16。另验 ACT 写入仲裁 |
| `NCH/CB/CHASH/QB` | 上游 2/64 B/0/6 | NCH×CB=128 B。QST 等待按 2^QB=64 B 覆盖可能的填充读改写。变更填充粒度同步更新 SEQ、软件和桥 |
| `NAT_FILL`、桥 `RD_DEPTH` | 上游填充开，历史桥 32 槽 | 读槽数不等同于 HP 实际并发。历史核侧单拍，拟 `BURST_BEATS={1,4,8}` 需先实现拆条、4 KiB 边界和返回重组 |

`SYNTHESIS` 不控制 SE 的有无。裁剪由能力和参数共同决定。关闭状态流前先核 VPU 复合函数。等待专家的 WAITW 不属于 LFM3 基线，拟 `ALLOW_WAITW=0` 由装载器执行白名单，不能据此宣称硬件面积已减少。

### 10.2 优化选项及联动

| 对应方向 | 配置项与取值（首项为起点） | 生效条件、改动边界与代价 |
|---|---|---|
| §7.1 减深 | 上游 DMA_DEPTH 128/64/32，DMA_LDQ 1/2 | 深度 32 只测无 SE 路径。16/8 须先改批长与信用。第二 LD 队列在并行组单独评估 |
| §7.2、7.6 历史 | 拟编译 `HIST_AHEAD={0,1,2}` 行，拟 `HIST_ROWS={0,6,7,14}` 每驻留层，`HIST_FMT={fp32,bf16,int8}` | 默认 DDR 14 槽，0 表示无片上副本。6 行紧凑环先读再覆，13 层裸 FP32 为 624 KiB。切格式重建状态与尺度。`CONV_MODE=scstep` 需单次提交、错误回滚和新 ISA |
| §7.3 仲裁 | 拟 `B_POLICY={dma,mxu,rr,wrr,watermark}`、`MAX_GRANTS={4,8,16}`、`AGE_LIMIT={16,32,64}` | 后两项只在有界策略下生效，单位为可服务机会。B 选源与通道读写分批分测。冻结受阻请求，保留 SW 排空信用 |
| §7.4 权重 | 拟 `PREFETCH_SLOTS={0,1,2}`、`AHEAD_CHUNKS={0,8,16,32}`、`PF_ROWS={1,16}` | 0 槽禁新增预取。先同 MM，后跨 MM。提前量按 ceil(消费 B/拍×往返拍/D) 起扫，受返回空间限制。A 尺度/B 码各记有效，epoch 失效只还信用 |
| §7.5 常量 | 拟 `CONST_KIB={0,1,11,32}`、`CONST_POLICY={static,replace}` | 先测 RoPE 按位置驻留，再测 Q/K Norm。按模型、位置和区间失效，若占 TMEM 须同步预留字数 |
| §7.7 外存 | 拟 `MEM_ROUTE={ps,split_layer,split_matrix,split_tile}` | 其他档均要求 PL DDR 控制器、独立地址窗口、装载和重排。双 HP 仍是 ps，不能靠改 NCH 得到独立 DDR |
| §7.8 KV 与搬运 | 拟 `KV_TILE={0,16,32,64}` 位置、`SW_MERGE={0,2,4,8}` 新增项、`DMA_DESC={off,rect,chain}` | 热区按层/头/位置/版本命中。转置 V 按字节掩码合并，冲刷或转发后再读。描述符逐段检查范围及错误，先保留 LD/ST 展开路径 |

### 10.3 最小配置回归

| 试验 | 仅改变的配置 | 观测、准入与回退 |
|---|---|---|
| D0 减深 | 深度 128→64→32 | p16 PC4/15/318 与长回压，核对读写字节、末批和队列峰值。深度不合法或 RAM 无节省退上一档 |
| D1 供数 | PC13 固定 W8 或 W4F，独立扫策略和槽数 | 按 §7.4 的 16 行双页裸预算 66176/34944 B 分开计尺度和码。测等待 P95、浪费、首块缺数及整步，饥饿或无收益退默认 |
| D2 状态 | 先前移 LD，再试历史或 KV 缓存 | p0/5/6/7、跨轮切换及旧返回，检查地址镜像、QST→MM 和 HALTED 后写响应。任何旧值可见均退原 DDR 路径 |

**证据范围**：本稿检查源码、[算子分析][opt]、[联合评审][review]、七份执行轨迹及历史配置，复算数据量、缓冲和地址示例。未重新执行 ISA、RTL、综合、实现或上板。外部本机链接以 E 盘工作区为准。

[rtl]: ../../third_party/opentpu/rtl/dma/otpu_dma.sv
[slice]: ../../third_party/opentpu/rtl/top/otpu_slice.sv
[pkg]: ../../third_party/opentpu/rtl/top/otpu_pkg.sv
[seq]: ../../third_party/opentpu/rtl/seq/otpu_seq.sv
[tm]: ../../third_party/opentpu/rtl/mem/otpu_tmem.sv
[act]: ../../third_party/opentpu/rtl/mem/otpu_actram.sv
[mxu]: ../../third_party/opentpu/rtl/mxu/otpu_mxu.sv
[native]: ../../third_party/opentpu/rtl/mem/otpu_native_dram.sv
[board]: ../../third_party/opentpu/rtl/shell/otpu_board.sv
[quant]: ../../third_party/opentpu/rtl/vpu/otpu_quant.sv
[vpu]: ../../third_party/opentpu/rtl/vpu/otpu_vpu.sv
[tail]: ../../third_party/opentpu/rtl/vpu/otpu_se_tail.sv
[isa]: ../../third_party/opentpu/docs/isa.md
[stream]: ../../third_party/opentpu/docs/stream.md
[ic]: ../../third_party/opentpu/opentpu/isa.py
[sim]: ../../third_party/opentpu/opentpu/isasim.py
[comp]: ../../third_party/opentpu/opentpu/compiler.py
[ring]: ../../third_party/opentpu/opentpu/llm/lfm2.py
[wait]: ../../third_party/opentpu/opentpu/waits.py
[ldt]: ../../third_party/opentpu/tests/test_dma_ldq.py
[explore]: ../../third_party/opentpu/rtl/exp/
[manifest]: ../../web/LFM3-Omni-2B-Visual/public/data/manifest.json
[p0]: ../../web/LFM3-Omni-2B-Visual/public/data/p0.json
[p6]: ../../web/LFM3-Omni-2B-Visual/public/data/p6.json
[p15]: ../../web/LFM3-Omni-2B-Visual/public/data/p15.json
[p16]: ../../web/LFM3-Omni-2B-Visual/public/data/p16.json
[mix]: ../../web/LFM3-Omni-2B-Visual/public/data/p16-fp4.json
[red]: ../../web/LFM3-Omni-2B-Visual/public/data/p16-reduced.json
[end]: ../../web/LFM3-Omni-2B-Visual/public/data/p127.json
[top]: HSA-Omni-ACC-v1_顶层设计Spec.md
[seqspec]: HSA-Omni-ACC-v1_SEQ-IMEM模块设计Spec.md
[qs]: HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md
[vs]: HSA-Omni-ACC-v1_VPU模块设计Spec.md
[alg]: HSA-Omni-ACC-v1_算法调优与研究方向.md
[v2]: LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md
[opt]: LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md
[review]: LFM3-Omni-2B_ZCU102架构与优化方案评审.md
[shell]: <E:/NJU课题组/D-Smart/MoE_FPGA/_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_shell.v>
[bridge]: <E:/NJU课题组/D-Smart/MoE_FPGA/_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_native_axi.v>
[tcl]: <E:/NJU课题组/D-Smart/MoE_FPGA/_spec_work/zcu102_eval/max_hp_4b/build_max_hp.tcl>
[model]: <E:/NJU课题组/D-Smart/MoE_FPGA/_spec_work/lfm3_omni_isa/isa_text.py>
[hoist]: <E:/NJU课题组/D-Smart/MoE_FPGA/_spec_work/lfm3_omni_isa/explore_arch_isa.py>
[expdata]: <E:/NJU课题组/D-Smart/MoE_FPGA/_spec_work/lfm3_omni_isa/arch_isa_exploration.json>

## B 首轮接口冻结（2026-12-29 Profile B-v2 修订）

> 建议统一采用 **Profile B-v2（64K TMEM / 64K IMEM / 双 HP）**，以 **`ISSUE_MODE=0` + W8** 作首次功能联调，园区演示切 **`ISSUE_MODE=1/2` + `mixed-attn` FP4**。

以[公共接口冻结 P0](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract)与[园区演示四端对齐 Spec](HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)为准。以下约束优先于上游对照和候选方案：

- **FRZ-001（P0 必改项）**：原表 `wr_idle` 对应本项目输入 `wr_idle_i`，来自 `u_mem_frontend.sw_wr_idle`，经 `hsa_core` 与 QUANT 同网。ST 末笔获准后最早下拍检查排空，写响应延迟 20 拍时不得提前完成。
- **2026-12-29 双 HP 与 64K TMEM 升级**：B 版恢复 **双 128-bit HP（`HP_COUNT=2`，280 MHz 目标起步）**，两逻辑通道分别接 HP0/HP1（配合 Shell `VARIANT=2` 每口 4 笔在途），继续裁剪 `DSTEP/STREAM`（SE）、`WAITW` 与 `LDA`，保持 `DMA_LDQ=1`。`TMEM_WORDS=65536` 下旧 PC15 `[30725,32773)` 合法，越界拒绝用例更新为 `≥65536` 边界。
- **FRZ-002/005/009 与落地顺序**：读按源有序且无返回 ready，发请求前预留槽。优先以 `VARIANT=0` 封装上游 DMA/前端打通 ZCU102 闭环，再替换为自研 `VARIANT=1`。
