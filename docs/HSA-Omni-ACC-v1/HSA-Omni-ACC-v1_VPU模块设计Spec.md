# HSA-Omni-ACC-v1 ｜ VPU 模块设计规格

设计评审稿 · 2026-12-17 · AMD ZCU102 · LFM3-Omni-2B 语言主干 · 单会话、batch=1

**首版交付**　以 8 路 FP32、单条在途 VOP、TMEM 双读单写为起点。先复现 12 种实际用到的子功能，按目标输出与位置策略增补 MIN、RMAX、ARGMAX。先用 PC14 验收普通乘法，再用 PC6 验收归约，最后跑 PC57…64 的门控与量化交接。首版仍通过 TMEM 交接，不引入新操作码。

**设计评审首先要决定的三件事**

| 问题 | 当前判断 | 首个决策实验 |
|---|---|---|
| 关闭 DSTEP 后能否再开 VSIG？ | 原连接不能。VSIG、FSUM 依赖 C8 复合计算硬件 | 保持同一数据路径，对比普通长 lane、C8 关闭 VSIG、C8 开启 VSIG 三组 |
| 门控结果能否直接送 QUANT？ | 可以研究。单在途控制器若等 VPU 退休才发 QACT，两个模块可能互等 | PC62→63，先做有容量保证的 768 元素暂存，故意延迟 QUANT 接收 |
| 哪些算子优先做专用化？ | 先看 SiLU、量化交接与短卷积。短上下文 Softmax 的指令多、有效元素少 | 同时记录有效元素、TMEM 访问和不可隐藏的等待，按整层周期重新排序 |

**容量前提**　p16 的 TMEM 峰值为 43,012 个 32 位字，超过顶层初配 32,768 字。先用 65,536 字回放，32K 目标须重分块、重算等待表并复测。不得通过截断地址或仅缩小 RAM 映射旧程序。

[1 范围](#s1) · [2 上游实现](#s2) · [3 接口与数值](#s3) · [4 详细设计](#s4) · [5 真实指令](#s5) · [6 优化实验](#s6) · [7 验证](#s7) · [8 PPA](#s8) · [9 节点](#s9) · [10 宏与参数](#config) · [11 证据](#s10)

<a id="s1"></a>
## 1. 模块概述

### 1.1 设计目标与实验边界

[顶层 §5–6][top] 定义功能范围，[架构 v2 §3、§4.7][v2] 定义部署方式和能力选择，[SEQ 规格][seqspec] 约束首版命令生命周期。VPU 负责向量运算、门控、旋转、归约和残差。语言主干有 13 层门控短卷积、6 层全注意力、5 层滑窗注意力。媒体编码器和语音输出不计入下表。

**既有轨迹复算**　按 static 统计静态程序，按 dynamic 中的 pc 重访 static 展开循环，ordinal 与 PC 不可混用。读写为 §5 定义的逻辑字节。B 表示字节。

| 轨迹 | 输出词表 | 静态总数 / VOP | 动态总数 / VOP | VOP 元素 | TMEM 读 B | TMEM 写 B |
|---|---|---:|---:|---:|---:|---:|
| [p0 精简 W8][p0] | 否 | 3807 / 2577 | 5463 / 3441 | 1998852 | 10681572 | 7097600 |
| [p15 精简 W8][p15] | 是 | 4079 / 2737 | 5735 / 3601 | 2328311 | 13280000 | 8396688 |
| [p16 精简 W8][p16] | 是 | 4079 / 2737 | 5735 / 3601 | 2328839 | 13282288 | 8398096 |
| [p16 混合 W4F][p4] | 是 | 4079 / 2737 | 5735 / 3601 | 2328839 | 13282288 | 8398096 |

p16 精简 W8 中 VOP 占 62.79%。其中 SiLU 的 1200 条处理 921600 个元素，Softmax 标签的 440 条仅处理 7392 个元素。优先验证前者的连续向量带宽和后者的短行启动代价。两种权重格式的 VOP 规模相同，不代表数值、矩阵耗时或功耗相同。已有静态样本覆盖短上下文，1024 位置为部署目标。

### 1.2 谁负责什么

| 责任侧 | 向 VPU 提供 | 接收或承担 |
|---|---|---|
| 编译器、ISA 模拟器 | 形状、布局、VOP 子功能、广播、能力清单和等待项 | 编译器检查别名与存活期，模拟器提供逐字参考 |
| SEQ/IMEM | 已解析的 cmd_t 和 start，控制跨指令依赖 | 按 rdy 预约，按 done 回收，负责非法编码和故障收口 |
| VPU | 生成每个 lane 的读写字地址及掩码，执行 FP32 运算 | 持有未提交结果、内部重放状态和归约槽，发布 done |
| TMEM | 返回 A/B 数据、整组授权与读重放事件 | 负责 bank 映射、冲突仲裁、按有效位提交 |
| MXU | 经 TMEM 提供投影或 QK、PV 结果 | 消费 ACT 码和尺度，执行矩阵计算，首版无 VPU 直连 |
| QUANT/ACT | QACT 可做行列缩放 | 计算量化范围、码和尺度，维护 ACT 发布及 QST 写入 |
| DMA / 状态管理 | LD 载入历史、系数、输入 | ST 更新历史，PS 管游标和恢复，VPU 不自行发 DDR 请求 |

### 1.3 参数与构建

| 参数 | 上游约束 | v1 建议与冻结方法 |
|---|---|---|
| LANES、CL | 默认 8，普通 CL 在 8 路时为 2 | 首版 8/2，4、16 路仅用于合法长 lane 构建对照 |
| D、HAS_SE | [slice][slice] 的 HAS_SS 取决于 HAS_DSTEP、8 路和 D≥32 | D=128。精简组 DSTEP 关，C8 组保留所需硬件 |
| 数据与地址 | FP32，端口每 lane 32 位字地址，VPU 内部 AW=20 | 先检查完整地址再缩位，实际容量取 target，区别于 SEQ 地址宽度 |
| 行列与步长 | 各 16 位无符号 | 编码上限 65535，物理可用值受末地址、分块及专用模式限制。检查舍入到整组时加法溢出 |
| 归约 | NP=64，RL=64/LANES，RL≥LA | 8 路时 RL=8 个有效推进拍。变更加法延迟必须重验反馈距离 |
| 基础流水 | LM=2、LA=4、SL=1+LM+LA=7 | 保留乘加两次舍入。复合长 lane 最多 10 个 slot，C8 的 CNS 仅 3 或 5 |
| 命令 | 原 cq 有两项，可与算术在途重叠 | 模式 0 单在途，1/2 同时跟踪多个单元。保留队列接口，按 §4.1 重验 |
| 写缓冲 | WBUF 为开关，深度由 FB/SE 推导 | 按 ARB_MASK 选直写或缓冲。启用时普通 4 项、SE 8 项，详见 §4.6 |
| 扩展 | VSIG、FSUM、MAC 默认关 | 独立能力位，编译与加载均核对。旧板壳配置不可充当新板证据 |
| 时钟与复位 | 核域 clk 上升沿，rst_vpu 接高有效 rst | 频率待定，同 XDC 比较布线后结果。跨域事务留在 Shell |

<a id="s2"></a>
## 2. 固定版 OpenTPU 实现

### 2.1 数据通路

```mermaid
flowchart LR
  S[SEQ] -->|cmd 和 start| Q[cq 两项命令队列]
  Q --> C[can_begin 与分块发射]
  C --> A[地址和广播]
  A -->|ta 和 tb| T[TMEM 仲裁]
  T -->|读返回| I[操作数与元数据对齐]
  I --> F[slot 0 基础算术]
  I --> P[快速选择路径]
  F --> L[普通长链或 C8 循环]
  F --> R[64 路部分和与折叠树]
  L -->|可选 FSUM| R
  L --> W[写回选择]
  F --> W
  P --> W
  R --> W
  W --> B[直写或 WBUF]
  B -->|tw| T
  T -->|gnt 和 rhold| C
  B -->|done| S
```

定位 [otpu_vpu.sv][vpu] 的 cq、can_begin、issuing、ew_n、red_act、fs_act、g_wdir、g_wbuf。上游不靠任意合并不同流水线输出解决冲突。发射时比较本次与上次结果抽头，避免短路径越过前一长路径。归约和空命令还要等逐元素在途清空。

### 2.2 两条指令怎样走完

| 事件 | PC14 MUL | PC6 RSSQ |
|---|---|---|
| 接收 | SEQ 将基址加到地址字段，预约后送一次 start | 同一入口，识别单源行归约 |
| 读 | 从字 24580 和 28676 各取 2048 个 FP32，8 路分 256 组 | 从字 0 读 2048 个元素，不申请 B |
| 推进 | 读失效时按 TMEM 机制重放，只有有效返回进入乘法 | 按有效拍推进部分和，停顿不可让旧项再次累加 |
| 计算 | 每个乘积独立舍入，输出地址和 mask 随流水传播 | 各项先平方舍入，再累加并折叠 |
| 退休 | 向字 30725 起写 2048 项，末组实际提交后完成 | 只写字 20480。后继 PC7 读取前必须可见 |

### 2.3 时延和资源复用

**普通路径**保留 CL 条长 lane，其余 lane 仅有基础 slot。slot 表示一次逻辑运算位置，包含寄存、乘法、加法等流水级。简单 COPY 等走快速路径。复合操作在长 lane 上发射，不能用 LANES 计算复合函数吞吐。

**C8 路径**用 [se_comp][sc] 驱动 slot 0 和 [se_tail][tail] 的 U、Q 运算级。CNS=5 时再增加两级。第 k 步落在级 k mod CNS，分多趟绕回。无停顿时一圈的间隔为 CNS×SL+4 拍。返回的旧分块可能占用入口，需要提前抑制新发射。

| 操作 | 上游逻辑步骤 | CNS=3 趟数 | CNS=5 趟数 |
|---|---:|---:|---:|
| EXP2、EXP2SUB | 9 | 3 | 2 |
| RECIP | 6 | 2 | 2 |
| RSQRT | 10 | 4 | 2 |
| VSIG 的 SIGMOID、SILU | 跨两段复合运算 | 6 | 4 |

表中趟数不含命令排队和写回。Latency 量启动至退休的拍数，II 量相邻独立输入被接受的间隔，吞吐量用有效元素除以总周期。C8 每次送 8 列不保证每拍都能发新组。

### 2.4 归约和可裁剪边界

上游 [vtree][tree] 按固定顺序折叠 64 个部分和，保持不同并行度的数值顺序。RMAX 走比较树，ARGMAX 额外携带列号。不能把不生成 RDOT 指令理解为可以删除 RSSQ 的共享乘积和累加路径。

| 功能与入口 | v1 处理 | 保留或恢复条件 |
|---|---|---|
| [fp][fp]、[fpipe][pipe]、[vtree][tree] | 复用 ADD/SUB/MUL、指数、倒数、平方根倒数和归约 | 同一数值模型逐位通过 |
| VPU 的 OUTER、OUTER1、LOG2、ABS、RSUB、RDOT | 精简映像拒绝未声明功能 | 扫描全部配置后再综合裁剪。共用列缓存须兼顾 MAC |
| VSIG、FSUM、VMAC | 先关，分别测 | 核对 [CAPS2][obs] 的 19、16、20 位及实际参数 |
| DSTEP/STREAM、FOLLOW | 主干不发状态流或多 slice 指令 | 若保留 C8，只禁发指令，不直接断开共享算术级 |
| 广播、ARGMAX、MIN、RMAX | 保留四种广播寻址能力，按输出和常驻模式选择子集 | 全量词表样本不能代表贪心或动态掩码 |
| BF16、定点、专用旁路 | 研究构建 | 先定义格式、能力和回退，禁用时拒绝对应程序 |

<a id="s3"></a>
## 3. v1 架构与外部契约

### 3.1 建议逻辑划分

下图使用建议的逻辑模块名，原实现可保持单文件。实线为首版，虚线为候选。流水边界同时寄存数据和标签。

```mermaid
flowchart TB
  S[SEQ] -->|cmd_t| D[vpu_decode]
  D --> C[vpu_ctrl]
  C --> G[vpu_agu]
  G -->|两组 8 路字地址| T[TMEM]
  T -->|两组 8 x 32 bit| I[读返回寄存与广播]
  I --> A[vpu_alu]
  I --> F[vpu_sfu]
  A --> R[vpu_reduce]
  A --> W[vpu_wbuf 或直写]
  R --> W
  F --> W
  W -->|8 x 32 bit 与 mask| T
  T -->|授权和重放| C
  W -->|容量反馈| C
  W -->|完成| S
  W -.->|候选 vpu_bypass| B[行缓存]
  B -.->|数据与行块标签| Q[QUANT]
  Q -.->|ready| B
```

### 3.2 接口表

方向相对 VPU，L=LANES。源端见 [VPU 165–210 行][vpu]，连接见 [slice 753 行起][slice]。内部 cmd_t 用包定义，不能将 256 位原始指令直接送入。

| 信号 | 方向 / 位宽 | 对端 | 采样与保持 |
|---|---|---|---|
| clk、rst | 入，各 1 | 核域 | 上升沿，复位清队列、有效位和未发布标志 |
| cmd、start、rdy | 入 cmd_t、入 1、出 1 | SEQ | rdy 为队列许可，start 为一次启动脉冲，采样沿 cmd 稳定 |
| done | 出 1 | SEQ | 每条命令一次，普通结果末写提交后退休。FSUM 另见 §6.4 |
| ta_en、tb_en | 出，各 L | TMEM | 按 lane 发有效读，无需的操作数不访问 |
| ta_addr、tb_addr / ta_data、tb_data | 出 / 入，每组 L×32 | TMEM | 以字寻址，返回按读延迟和 replay 标签接收 |
| ta_ben、tb_ben / ta_bad、tb_bad | 出，各 L / L×32 | TMEM PBR | 按 bank 排列的读使能与地址，启用合并时校验旋转 |
| tw_en / tw_addr / tw_data | 出，L / L×32 / L×32 | TMEM | 整组提交，有效 lane 才写 |
| gnt、rhold、ren | 入 1、入 1、出 1 | TMEM | rhold 来自 A/B 丢读或，ren 为前端使能。gnt 含义取决于 WBUF |
| pf_u、pf_frz | 出 1、32 | 统计端 | 退休后报告冻结周期，不能替代全部停顿统计 |
| fol、fol_top、fol_done / ss_* | 条件端口 | GATHER、状态流 | 单 slice 关闭 FOLLOW。保留 C8 时按 slice 绑定空闲状态流，不悬空 |
| fault_valid、fault_code | 建议出 1、8 | SEQ/Shell | 原端口没有通用错误返回。首版优先由 SEQ 拦截非法命令 |
| bp_valid、bp_ready、bp_data、bp_mask | 候选出、入、出、出，1/1/32L/L | QUANT | 仅握手前进，同行块标签见 §4.7 |
| perf_snapshot | 候选出，每项 64 | Shell | 核域锁存后整体跨域，避免撕裂 |

### 3.3 数值规则

按 [ISA 数值章节][isa]、[fp32.py][pyfp] 与 RTL 三方核对。使用 binary32 位型和最近偶数舍入（RNE），指数域零的算术输入、输出均按符号冲零。没有动态舍入模式或 IEEE 异常标志。禁止用主机默认浮点库逐项替代复合运算。

| 对象 | 规则 |
|---|---|
| TMEM、向量结果、QUANT 入口 | 32 位字。混合 W4F 改矩阵权重，VPU 仍接收 FP32 |
| 乘加 | 24 位有效数乘积进入规格化与舍入；乘法、加法分别舍入，不替换为一次舍入 FMA |
| 归约与指数 | 每个乘积、部分和、树节点和 Horner 步按原函数舍入。溢出为带符号无穷，微小值按 FTZ |
| 特殊值 | add/mul 无效产生 0x7FC00000。比较按冲零后的符号幅度全序，−0 小于 +0。COPY、FILL 和选择操作的 NaN 载荷按参考保留 |
| 特殊函数 | EXP2(NaN) 为正无穷，RECIP(NaN) 为同符号零，负号 NaN 的 RSQRT 为 +0，正号 NaN 为 NaN。详细边界见 §4.4 |
| 立即数与索引 | 默认按 FP32 位解释；ARGMAX 将有符号整数基址加列号再 i2f 写第二字。FSUM 的 imm 为字地址 |

### 3.4 编码与功能清单

w0 低到高依次 opcode[7:0]=0x30、ra/rb/rc/rd 各 4 位、flags[31:24]。按[编码器 vop][enc]和 [pkg][pkg]，dst、a、b 分别为 R[ra]+w1、R[rb]+w2、R[rc]+w3。w4 低/高 16 位为行/列，w5 为 dst/A 行距，w6 低 16 位为 B 行距、[23:16] 为 func、[25:24] 为 bmode。imm=R[rd]+w7 的低 32 位。地址均为 TMEM 字。禁止未知模式和未声明 flags。

| 功能 / 编号 | 输入 → 输出 | 单元与用途 | 状态 |
|---|---|---|---|
| ADD 0 / SUB 1 | A±B → 同形 | ALU 残差、旋转 | 必需 |
| MUL 3 | A×B → 同形 | ALU 门控、抽头 | 必需 |
| MAX 4 | max(A,B) → 同形 | 比较，在线最大值 | 必需 |
| COPY 8 / FILL 13 | A / B → 同形 | 选择，复制和初始化 | 必需 |
| EXP2 9 / EXP2SUB 14 | 2^A / 2^(A−B) → 同形 | SFU 门控和概率 | 必需 |
| RECIP 10 / RSQRT 11 | 倒数 / 平方根倒数 → 同形 | SFU 归一化 | 必需 |
| RSUM 16 / RSSQ 18 | A / A² → 每行一和 | 归约，概率和与均方 | 必需 |
| MIN 5 / RMAX 17 | min(A,B) 同形 / A 每行最大值 | 比较和归约，动态掩码 | 常驻配置核对 |
| ARGMAX 20 | A → 每行最大值及首个索引 | 词表分块归约 | 贪心配置 |
| SIGMOID 21 / SILU 22 | 1/(1+2^(A×B))，后者再乘 A | C8 门控 | VSIG |
| MAC 23 | dst+round(A×B) → 原址 | 基础乘加，卷积候选 | VMAC |
| FSUM | 14 产生概率与后台行和，16 配对取回 | SFU 与归约 | flags bit2，无独立编号 |

**解码实算**　PC14 的八个十进制字为 `[48,30725,24580,28676,134217729,402655232,202752,0]`。寄存器基址均零，1×2048，drs=0、ars=6144、brs=6144，func=3、bmode=0。第 7 列读 T[24587] 与 T[28683]，写 T[30732]。用示意输入 1.5 和 −2，结果 −3（0xC0400000）。轨迹证明地址，数值例子用于单元测试。

<a id="s4"></a>
## 4. 子模块详细设计

### 4.1 译码与控制

`V01`　复用 [otpu_vpu][vpu] 的 cq、cq_h、cq_n 和 can_begin。rdy 为 `cq_n<2 && !(SE && ss_rq)`。发射端按 [SEQ][seq] 的预约节拍送一次 start，不能把 start 持续拉高等待 done。接收沿锁存整个命令，释放队首仅表示开始执行。首版在收到对应 done 前不再发第二条。预检查 func、bmode、flags、能力、地址和别名；上游仿真 fatal 不能替代硬件与装载器的拒绝路径。

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Decode: 接收
    Decode --> Fault: 非法
    Decode --> Issue: 资源就绪
    Decode --> Drain: 空操作或有效取回
    Issue --> Issue: 下一组或暂停
    Issue --> Drain: 末组已发
    Drain --> Retire: 末写或完成标记提交
    Retire --> Idle
    Fault --> Idle: 隔离后复位
```

上图描述一条命令的逻辑生命周期，RTL 的读前端、运算和写回可同时运行。记录 `ir/ic/ch/nch`、当前模式、行基址、末组掩码和未提交结果。零行或零列按 h_empty 跳过算术，不产生数据写，但仍须有完成事件。FSUM take 另见 §6.4。复位优先于采样，清 cq、有效链、写队列、完成暂存和后台归约资格。中途取消后，已落地数据不能回滚，PS 必须使该步状态失效。测试连续长短指令、空命令、复位碰末写、禁用功能。

### 4.2 地址生成和广播

`V02`　对当前行 r、首列 ic 和 lane l，c=ic+l。只在 c<cols 时读写。普通 A 访问 `a+r×ars+c`，输出 `dst+r×drs+c`。单值归约只写每行首字。输入与输出末地址用加宽整数检查，不能用有用字节数代替含 stride 的跨度。

| bmode | B 的字地址 | 示例：b=100、brs=8、2×3 张量第二行 |
|---|---|---|
| 0 全张量 | b+r×brs+c | 108、109、110 |
| 1 行广播 | b+r×brs | 三项均为 108，brs=0 时全张量复用 100 |
| 2 列广播 | b+c | 100、101、102 |
| 3 标量 | imm | 不占 B 读口 |

**实际越界检查**　[编译器][comp] 的 tmem_peak 统计存活区间长度之和。p16 的 PC2689 为 VOP.ADD，输出基址 64971、4 行、64 列、drs=129。末字为 `64971+3×129+63=65421`，是本次逐条复算的 VOP 最高写地址。当前布局仅该写操作就要求至少 65422 字。峰值 43012 不能当作物理寻址上限。改布局后要重算所有单元的读写区间。

`V03`　逐元素同址可在每一项旧值已读后覆盖。跨行偏移、广播源被前序目的覆盖、归约写入未来输入等情况先在编译器拒绝或引入临时区。复用 [TMEM][tm] 的 PBR 与重放协议，地址旋转和 lane mask 同步。直接路径无授权时保持；缓冲路径的丢读在下一拍抑制前端推进，不能重新累加已消费项。验证 1、7、8、9 列、非连续 stride、最后合法字和跨 bank 同时请求。

### 4.3 ALU 和数据对齐

`V04`　ADD/SUB 按原符号和零处理执行，MUL 使用规格化、24×24 尾数乘法和舍入。保留 [fpipe][pipe] 的分级函数与 en。slot 0 可实现两路乘积再相加，实际保留的乘法器由参数和综合决定。MAX/MIN、COPY/FILL 从较短路径返回，比较值与来源选择位须同步。禁止以有符号整数比较代替浮点全序。模板 [xilinxus][dsp] 主要服务 MXU，不能据其端口推断 VPU 的 DSP 数量。

每个有效分块携带函数、目的字、行列、有效 lane、末组及完成属性。让短路径和长路径按发射约束错开；若新增独立结果端，必须增加仲裁或独立 FIFO 并证明不会同拍丢写。输入 A/B 与元数据任一未对齐时不得更新累加器。回归：长 EXP2 后接短 COPY、同址残差加、带符号零比较。

| LANES | 128 列 | 2048 列 | 6144 列 | 7680 列 | 双读单写 B/拍 | 假设 150 MHz 时 GB/s |
|---:|---:|---:|---:|---:|---:|---:|
| 4 | 32 | 512 | 1536 | 1920 | 48 | 7.2 |
| 8 | 16 | 256 | 768 | 960 | 96 | 14.4 |
| 16 | 8 | 128 | 384 | 480 | 192 | 28.8 |

表中是单行基础运算理想发射拍数 ceil(N/L)，不含流水填排、访存冻结和归约。每拍需求为 3×4L 字节，按十进制带宽计。扩大 L 增加尾数乘法、对阶、选择器、跨 bank 旋转和写端口压力；先报告总线实际授权率再判断是否增宽。

### 4.4 SFU 复合流水

`V05`　基准采用 [ISA 数值定义][isa] 和 [fp32.py][pyfp] 的逐步舍入。以下写法中每个乘、加、减各自舍入，bits 与重解释位型不作数值转换。控制字段含函数、趟号、范围标志、原符号与指数。循环回流优先保留已分配的运算级，入口必须遵守 hold。暂停时操作数、趟号、校正量和写回目的同时冻结。

| 函数 | 实现步骤 | 边界与成本 |
|---|---|---|
| EXP2 | i=floor(x)，f=x−i2f(i)，p=C7。k 从 6 到 0 迭代 p=round(round(p×f)+Ck)，最后指数加 i | x<−126 输出 +0，x≥128 输出 +∞。7 次乘、7 次加外加范围缩减和首级，系数逐位取原表 |
| EXP2SUB | 先按 A−B 舍入，随后执行同一指数链 | 不在 TMEM 保存差值。测相近输入消去、超界和掩码 |
| RECIP | 非零输入的有效数 a∈[1,2)，初值位型 0x7EF311C3−bits(a)。两次 y=y×(2−a×y)，再算 e=1−a×y、y=y×e+y，恢复指数和符号 | 主迭代及校正共 6 乘、4 加减。零返回 +0，绝对值≥2^126 返回同符号零。检查 1、2 的幂及相邻数 |
| RSQRT | 正有限 x 的指数域≤2 时用 x′=16x，250…254 时用 x′=x/16，其余不变。初值位型 0x5F3759DF−(bits(x′)右移1)，h=x′/2。两次 y=y×(1.5−h×(y×y))，再算 e=0.5−h×(y×y)、y=y×e+y，分别恢复为 4y、y/4、y | 含 h 乘法为 10 乘、4 加减；非正和 +∞ 返回 +0。检查指数域 1/2/3、249/250/254 和 4 的幂 |

RECIP 的归一化初值要求绝对误差因子 abs(1−ay)<1；RSQRT 的正初值须落在 0<x′y²<3 的迭代区间。固定版只执行规定次数，不能根据误差提前退出。数值模型按 [test_fp][tf] 检查，硬件按 [test_fp_rtl][tfr] 复验。任何新分段、系数或舍入位置先进入近似组。

### 4.5 归约单元

`V06`　对 RSUM 取 z=x，RSSQ 取 z=round(x×x)，RDOT 取 z=round(A×B)。每行补 +0 至 64 的整数倍。对 q=0…63，p[q] 从 +0 开始，按 q、q+64、q+128 顺序相加。折叠时步长依次为 32、16、8、4、2、1，每一级对 i<步长更新 p[i]=round(p[i]+p[i+步长])。即使是补零也执行加法，保护负零行为。

```mermaid
flowchart LR
  I[输入及尾部补零] --> M[直通或先乘后舍入]
  M --> P[64 个交错部分和]
  P --> A[前后半折叠为 32]
  A --> B[16]
  B --> C[8]
  C --> D[4]
  D --> E[2]
  E --> F[1 个行和]
```

8 路时各 lane 持有相隔 8 的部分和，8 个推进拍后才更新同一项，允许 4 拍加法反馈完成。例：65 列全 1，第一轮 8 组覆盖 0…63，第二轮第 0 路再加 x64，其余 63 项加 +0。共 16 个发射组，p0=2，其余为 1，结果 65。不得在第 9 组直接终止折叠。连续行以 cap、row_last、root_v 对齐 [vtree][tree]，下一行不能覆写上一行尚未取出的部分和。

RMAX/ARGMAX 使用独立有效掩码，负数尾组不能补零参与最大值。位型相同时先取小列号，再跨组保留最早者。ARGMAX 多行要求 drs≥2。检查 63/64/65、全负、重复极值、−0 与 +0、每行不同基址。若改变 LANES 或插拍，重新核对反馈和树各级时标。

### 4.6 写回缓冲

`V07`　按 [slice 的 ARB_MASK][slice] 和 [VPU 的 g_wdir/g_wbuf][vpu] 选择。直写时普通路径 `en=gnt && f_ok`，无授权保持输出，dpend 保存待完成事件。缓冲时 gnt 只取队首，前端按 en 推进，后端 en_b 晚一拍，读返回和 mi2 元数据经寄存器对齐。rhold 影响下一次推进，不能用当前 gnt 直接替代 en_b。

- 缓冲项 wb_t 存 en[L]、a[L]（每项 20 位）、d[L]（每项 32 位）、dn。首版按序，不额外假设已有任务 ID。扩展多出口时才增加标签。
- 以 `push=en_b && (任一有效写 || done_i || dpend)`、`pop=(wn!=0) && gnt` 更新 wn，允许同拍入出。空队列不得弹出。`done<=pop && hd.dn`，无数据的完成标记也要被消费。
- WBUF 开时 FB 生效，NWQ 取 SE ? 8 : 4。使能提前按预期占用及重放条件计算，阈值与物理容量分开。不可用“满才停”替换预留信用。复位清指针、dn 资格和写使能。

| 示意采样沿 | 原队首 / gnt | 后端动作 | 沿后可见结果 |
|---|---|---|---|
| t0 | A / 0 | 已在途末组 B 携 dn 入队 | A、B，未完成 |
| t1、t2 | A / 0 | 无推入，抑制新发射 | A 地址数据不变 |
| t3 | A / 1 | 只弹 A | 剩 B，done=0 |
| t4 | B / 1 | 弹 B | 空，done=1 |
| t5 | 空 / 1 | 无动作 | done=0 |

### 4.7 候选直通接口

`V08`　先验证普通 TMEM 路径。旁路现有 VOP 时，bp_data、bp_mask 同时携带行号、块号、ACT 槽、首尾标志和会话代次。行号建议 16 位，块号随最大分块数，槽号按 ACT 配置推导。valid 且 ready 时接收，阻塞期间全部保持。若还要写 TMEM，分别锁存两端接受位，禁止已接受一端重复提交。

**单在途下的进度保证**　原 VOP 不能等待尚未发射的 QACT 提供 ready。先按完整可缓存行预留信用，VPU 退休后 QACT 再取缓存；空间不足走 TMEM。另一选择为联合预约并由一个融合命令管理两端。未经编译器证明死值或新语义授权，不删除外部可观察写。QACT 完成需要 ACT 码、尺度与偏移均可读。复位清旁路标签，错误中止时作废部分 ACT 槽。

<a id="s5"></a>
## 5. 沿真实 PC 跟读模型

### 5.1 算子和数据依赖

下表为 p16 精简样本的静态 PC，下标从零开始。实际执行顺序按 dynamic 展开，示例省略交错的其他头。T[n] 表示 TMEM 第 n 个字。以下各组 VOP 都由 VPU 执行。

| 算子 / PC | 顺序与执行单元 | 输入 → 输出 | 不能越过的依赖 |
|---|---|---|---|
| RMSNorm 6…12 | RSSQ→MUL→ADD→RSQRT→MUL→MUL→QUANT.QACT | x=T[0]，2048 项，行系数 T[20483]，γ=T[16384]，结果 T[22532] | r=1/√(sum(x²)/2048+ε)，按 (x×r)×γ 舍入。归约结束前保留原行 |
| Sigmoid 236…240 | MXU.MM→MUL→EXP2→ADD→RECIP | 头门控投影 → σ(x)=1/(1+2^(−x log₂e)) | 后续门控等待倒数完成 |
| SiLU 57…61 | MUL→EXP2→ADD→RECIP→MUL | G=T[57358]，中间 T[60434]，最终 T[63506] | 最后乘原 G，不能提前释放 |
| SwiGLU 53…64 | MXU 门和上投影交错，SiLU→MUL→QACT→MXU.MM | PC62 将 T[63506] 和 T[58127] 相乘，写 768 项到 T[64274] | PC63 量化 6 个 D=128 块，PC64 等 ACT 发布。PC65 循环继续分块 |
| 在线注意力 311…329 | MXU.QK，DMA.LD 尺度，MAX、两次 EXP2SUB、FILL、MUL、QACT、MXU.PV、COPY、MUL、RSUM、ADD | PC320 的概率 T[19825] 为 4×17，PC321 的缩放 T[19893] 为 4×1，PC328 将行和写到 T[20489] | 旧最大值、分母、分子与新块按 §6.4 更新，四行是查询头 |
| RoPE 229…234、248…253 | MUL、MUL、SUB、MUL、MUL、ADD | K 从 T[53019]、T[53083] 取两半，系数 T[40450]、T[40514]，4×64 两半写 T[53531]、T[53595] | 输出为 x₀cos−x₁sin 与 x₁cos+x₀sin，drs=129，禁止提前覆盖任一半 |
| 门控短卷积 14…38 | 输入 MUL，DMA.ST×2，当前 MUL，六组 LD/MUL/ADD，输出 MUL，QACT 和 MM | u=B×X 存在 T[30725]，累加七项后乘 C | 历史槽用 _ring_rows，先核对旧值存活期。p<6 只读有效历史 |
| 残差与复制 46、326 | ADD、COPY | T[0] 原地加 T[45066]；T[16796] 更新最大值 | 写前读取旧值；掩码和初始化用 FILL，不能把填充当有效输入 |
| 词表末段 4062…4078 | MXU.MM 与 DMA.ST 交替，HALT | 全量返回 128000 个 FP32 | 本样本无词表 ARGMAX。设备归约另编，检查分块索引基址和相等时首选 |

### 5.2 用逻辑访问量筛选实验

按 [export_trace.py][export] 的有用字节口径，n=rows×cols。每条动态 VOP 算 n 个输入位置，非 FILL 的 A 算 n 字。双源或 FILL 的 B 按全张量、按行、按列、立即数分别计 n、rows、cols、0 字。归约写 rows 字，其余写 n 字。每字 4 B。下表仅计 VOP，排除 QACT、MXU、LD/ST、重放及跨步空洞。元素数不等于 FLOP。

| p16 的 kind 分组 | 动态 VOP | 元素 | 读 B | 写 B | 可减少的往返 / 所需支持 |
|---|---:|---:|---:|---:|---|
| silu | 1200 | 921600 | 4423680 | 3686400 | 指数前后中间量，C8 或专用链 |
| mul 门控尾部 | 240 | 184320 | 1474560 | 737280 | 乘积，QUANT 行缓存 |
| softmax | 440 | 7392 | 31680 | 18304 | 概率重读，后台归约 |
| qNorm+kNorm | 330 | 85140 | 369600 | 228800 | 行缩放，原行缓存 |
| ropeQ+ropeK | 330 | 84480 | 506880 | 337920 | 乘积暂存，配对读口 |
| conv | 169 | 346112 | 2768896 | 1384448 | 抽头累加，局部部分和 |
| bx+convGate | 26 | 53248 | 425984 | 212992 | 首尾门控寄存 |
| opNorm+ffnNorm+finalNorm | 222 | 153747 | 721536 | 213776 | 复用 QACT 的行列尺度 |
| postOpNorm+postFfnNorm | 288 | 295056 | 1573632 | 787200 | 残差仍消费 FP32，不能直接删输出 |
| residual1+residual2 | 48 | 98304 | 786432 | 393216 | 依赖允许时原址 |
| attnGate+gateProj | 88 | 23232 | 93632 | 92928 | 广播与门控链 |
| qk+pv 中的向量步骤 | 220 | 76208 | 105776 | 304832 | 填充、尺度与状态更新 |

从仓库根目录运行以下只读 Python 片段可复核表格。按标签相加仅描述该指令归类，不代表整个模型算子耗时。

```python
from pathlib import Path
from collections import Counter
import json
root = Path("web/LFM3-Omni-2B-Visual/public/data")
for name in ("p0-reduced", "p15-reduced", "p16-reduced", "p16-fp4"):
    j = json.loads((root / (name + ".json")).read_text(encoding="utf-8"))
    groups = {}
    for e in j["dynamic"]:
        ins = j["static"][e["pc"]]
        if ins["op"] != "VOP":
            continue
        w, f = ins["words"], ins["sub"]
        r, c, mode = w[4] & 65535, w[4] >> 16, (w[6] >> 24) & 3
        n = r*c
        a = 0 if f == "FILL" else n
        b = (n,r,c,0)[mode] if f in "ADD SUB MUL MAX FILL EXP2SUB".split() else 0
        y = r if f in ("RSSQ","RSUM") else n
        groups.setdefault(ins["kind"], Counter()).update(ops=1, elements=n, rd=4*(a+b), wr=4*y)
    print(name, sum(groups.values(), Counter()), groups)
```

<a id="s6"></a>
## 6. 优化方案与决策实验

所有实验先替换一个变量。保持原舍入和可见写入的改动走兼容组，改变函数、位宽或求和次序的改动走近似组。以下容量和节省量为推算，未取得新 RTL 周期和实板收益。

### 6.1 SiLU / Sigmoid：先拆清“少发指令”和“少算几拍”

原链每个 SiLU 分块 5 条，Sigmoid 4 条。常规 B 为 −log₂e，不能对所有调用硬编码此值。上游 `VPU_SIG` 与实际 `CAPS2[19]` 均须有效。原 [slice][slice] 将 HAS_SS 定义为 HAS_DSTEP、LANES=8 且 D≥32 同时成立；HAS_SE 驱动 C8。关闭 DSTEP 后直接强开 VSIG/FSUM 不成立。若要剥离状态流，仅保留 C8 运算路径，须独立验证综合裁剪、握手和能力发布。

- **已有证据**　profile_isa_variants.log 的 p15 静态 4079→3662，VOP 2737→2320。按 [优化分析 §4][analysis] 展开，5735→4742。可复算为 24 层×10 个 SiLU 分块×4 条加 11 个门控×3 条，共 993 条。历史 p0…2 强制输出的逐位对照来自报告，未在本次重跑。p16 的 1200 条 SiLU 若全部合为 240 条，单独省 960 条，不能再与 993 相加。
- **首个实验**　用 PC57…61 的 768 元素行和整层前向，对比 A 普通长链、B C8 关闭 VSIG、C C8 开启 VSIG。先固定 CNS=3，再单独改 5。B 与 C 比较指令收益，A 与 B 比较硬件代价。记录每块 start→done、TMEM 授权、流水回流占用、DSP 和 Fmax。
- **采用条件**　相同输入逐位一致，且实测整层改善或等吞吐能耗下降。若仅减少发射而 SFU 仍忙，先分析高占用区间，再试独立流水和 §6.8 的近似实现。关闭能力时编译回原链。

### 6.2 SwiGLU→量化：先保留写回，再试死值消除

设 Z=SiLU(G)×U。比较普通链、VSIG+MUL+QACT、保留写回的旁路、融合 SWIGLU_Q。用 PC57…64 的 1×768 实例，单块 FP32 为 3072 B；十块覆盖一层 7680 个元素。`QUANT_XD` 表示可缓存的 chunk 数，原 slice 默认 1024，8 路的 768 列仅需 96 项。[QUANT][quant] 已可缓存预缩放行，在量化第二遍读 FIFO。先核实目标 XD，不能将已有的第二遍复用再次计为节省。

| 每 token 的 Z 路径 | 计算 | 可少访问 TMEM |
|---|---|---:|
| 旁路仅读，写仍可见 | 24×7680×4 | 737280 B（720 KiB） |
| Z 无其他读者，写读均省 | 24×7680×4×2 | 1474560 B（1.40625 MiB） |

这两行互斥。若现有 QACT 为无缓冲两遍读，另按实测端口计数。首轮先用已有行 FIFO 接预缩放输入，检查暂停、首尾、激活范围和下投影累加。新增成本为多路选择、信用控制、标签和可能的额外 RAM。若流水等待抵消读取收益则保留 VSIG 和普通 QACT。

### 6.3 RMSNorm：让已有量化器先承担缩放

```mermaid
flowchart LR
  X[2048 个 FP32] --> B[保留原行]
  X --> R[RSSQ]
  R --> E[乘 1/N 加 epsilon]
  E --> S[RSQRT]
  S -->|行系数有效| M[先乘行系数]
  B --> M
  M --> G[再乘 gamma]
  G --> Q[范围统计和量化]
  Q --> A[ACT 码与尺度]
```

1. 比较 PC6…12 的显式两次缩放与 PC48…52 一类的 RSCALE/CSCALE 折叠路径。以同一行及同一 γ 重编，保持 (x×r)×γ 顺序。优先在编译器完成，不能对仍需 FP32 残差的行删写。
2. 行缓冲 2048×4=8192 B，双缓冲 16 KiB。逻辑部分和 64×4=256 B，不含树寄存器。γ 每行 8 KiB，跨行复用才计节省。RSSQ 同时抓取 x 最多可省一次 8 KiB 重读；每一项真正删除的完整中间写读各省 16 KiB/行，不与已折叠的访问重复计。
3. 比较已有折叠、原行缓存、RMSNORM_Q 联合执行及独立归约单元。延迟 RSQRT 和 QUANT ready，确认缓冲不被覆写。若归约不是主因或 γ 供给受限，停止新增归约树。

### 6.4 Softmax：先检查块宽

对已缩放到以 2 为底的分数 S，各行的更新为 `m′=max(m,max(S))`、`α=2^(m−m′)`、`P=2^(S−m′)`、`l′=αl+sum(P)`、`O′=αO+PV`。最后按 O/l 归一。公式只描述代数依赖。实际 QK/PV 归 MXU，VPU 管最大值、指数和分母，QUANT 负责概率与尺度，不能据公式改变舍入、掩码或量化顺序。

**已有 FSUM 协议**　构建 VPU_FSUM 且 CAPS2[16] 开启，C8 路径可用。EXP2SUB 标志位 2 只接受非标量 B、rows≤256、cols≥64，行和区与 P 不重叠。末次 P 提交可先报完成，后台复用归约树。中间可以消费 P，不可触碰行和。RSUM 同标志按生产顺序取回，目的行距 1；行和刷新后 take 只做同步。每个 producer 在 HALT 前必须匹配一个 take。禁止在后台写完前抢占归约资源。

| 对照 | 已有记录 | 新实验 |
|---|---|---|
| 原链与 FSUM | arch_isa_exploration.json 中 p15/16 无 take，p63/127 各 44 次，动态数分别仍为 5735/5647 | 统计 P 重读、行和等待和量化重叠，不按指令数估时 |
| 合成注意力 | fsum_check.json 的 16、63 列为 0 对，64、127、128 列均 4 对。257 为 256+1，4 对。各 2048 个输出字均无差异 | 增测 32 列、掩码、全掩码边界及目的重叠拒绝。257 合成结果不能证明整网支持 |
| SMX_UPDATE | 无硬件实测 | 先融合 m、α、P 和 l，保留外部 PV。再单独测概率直送量化 |

区分 p 和实际列数 p+1。现有整网短程序先验证 16/32/63/64/128。256、512、1024 需新程序及滑窗边界验证。若短块占绝大多数且省下的访问不在关键路径，保留原链。专用方案还需行状态 RAM、指数资源和跨块标签。

### 6.5 RoPE：保留原舍入的四乘方案优先

PC229…234 的两半各 4×64。先把两组系数锁存在局部寄存器，按原四乘两加减顺序直接消费中间乘积。同一指令组理论可省四组 4×64 FP32 乘积的写读共 8192 B，前提是没有其他消费者。比较普通编排、局部转发和 ROPE 子功能，验证配对顺序、stride=129、尾组、两类频率表和写回阻塞。

三乘候选对 (a+ib)(c+id) 计算 ac、bd、(a+b)(c+d)，再恢复实部与虚部。减少一次乘法但增加加减、范围和消去误差。只有在同吞吐预算下综合确认 DSP 真正下降才保留。BF16/定点系数与三乘法分别消融，按 §7.3 验收。

### 6.6 门控短卷积：先测历史读取，再决定专用化

统一称 `CONV7_STEP`，旧称 SCSTEP。参考 `u=B×X，z=Σ w[k]×u[t−k]，y=C×z`，按原 tap 顺序执行。先将 MUL→ADD 改为两次舍入的 MAC，检查 bmode 和列宽。上游 VMAC 的逐列 B 限 256 列，2048 列须至少切为 8 段；标量 B 不能替代任意系数向量。比较新增分块指令和省下的临时写读。

| 格式 | 六项有效历史/层 | 13 层有效历史 | 13 层若实际分配七槽 |
|---|---:|---:|---:|
| FP32 | 48 KiB | 624 KiB | 728 KiB |
| BF16 | 24 KiB | 312 KiB | 364 KiB |
| INT8 | 12 KiB | 156 KiB | 182 KiB |

公式为 2048×槽数×元素字节数×层数。七槽仅为预算情景。镜像写、尺度、bank 复制、地址对齐和双缓冲另计，按实际分配器核对。首轮测 p=0/1/5/6/7 与跨会话复位，比较 DMA 逐项、两行预读、单层环缓存、多层常驻。DMA/状态管理拥有槽和提交游标，VPU 只消费已发布历史。只有外部搬运显著且 BRAM 可容纳时才评估专用端口及全七路并行。

### 6.7 混合精度

按 [算法调优计划][alg] 分离校准、调参和验收输入。冻结 BF16 源权重与处理器版本，分别固定 W8A8 和混合 W4F；两组沿用 FP32 TMEM 和卷积历史、INT8 K/V 加 FP32 尺度。一次只改变表中一项。

| 候选 | 主要误差和范围 | 保留与新增成本 |
|---|---|---|
| TMEM FP16/BF16 | FP16 指数范围、BF16 尾数精度 | 先测试存储转换再测计算。半字 pack、掩码、跨 bank 与布局版本必需 |
| 向量乘 BF16/定点 | 乘积溢出与小值消失 | 标定每层和模态，输出先扩回 FP32 |
| 残差、平方和 | 小残差消失，平方放大异常值 | 保持 FP32 累加，检查跨 24 层漂移 |
| SiLU、Sigmoid | 零附近曲率、负尾部和有符号零 | 定点区间需饱和规则和转换器 |
| Softmax | 行最大值改变、分母过小、掩码泄漏 | 首轮保留最大值、分母和累计输出 FP32，只变指数实现 |
| RoPE 系数 | 不同位置相位误差 | 覆盖全局、滑窗和长位置 |
| 历史状态 | 误差跨步传播 | 比较 BF16 与 INT8 每行尺度、反量化和状态恢复 |

16 位仅在真正打包时减半有效字节，BRAM 端口和 DSP 数量由实际映射决定。布局变化必须重编地址、stride 和等待项。先做离线校准，逐层回升敏感项精度。若仍不满足任务预算，再评估 QAT 或微调并重新冻结模型版本。

### 6.8 特殊函数近似与共享

用真实文本、图像及语音前缀收集每层 SFU 输入分位点、正负尾部、零附近密度与异常值。对比统一间距 LUT、按分位点分段的 PWL、低阶多项式、现有 Newton 及减少一轮校正。EXP2 用归一小数域，RECIP/RSQRT 用归一尾数域，Sigmoid/SiLU 另测饱和区。按误差上限加密断点，禁止只按高频区间拟合而遗漏低频极值。

共享乘加链可减少独立单元但增加复用器、反馈和占用冲突；独立管线可减 II 但会增加 DSP 和寄存器。用相同吞吐目标比较 LUT 读端口复制、系数 ROM、转换器、布线和能耗。在真实分布及最坏边界均通过后才进入整网评估。

### 6.9 并行度与 DSP

先对合法配置 LANES=4/8/16、普通 CL 为不超过 L 的二次幂、C8 的 CNS=3/5 做分组扫描。保持 RL≥LA 和完整折叠顺序。WBUF 深度变化须同时重算在途信用；组合 VSIG/FSUM/VMAC 前先独立测量。先做模块综合，再在完整 TMEM 端口下布线。

[UG579][ug579] 的 DSP48E2 为 27×18 有符号乘法器，SIMD 针对加减通路。FP32 正规数带隐藏位后为 24×24，不能直接按“一路一个 DSP”估算。BF16 正规数有效数为 8 位，仍有指数、对阶、舍入和符号成本。候选打包先限共享操作数，证明保护位、跨段进位、连续累加和拆包正确，再比较 LUT 混合方案。上游 [vpu_pump][pump] 以双频分时共享乘加器，区别于位段打包，需另验生成时钟、保持时间与脉宽。

### 6.10 TMEM 与布局

按 §4.3 的 96 B/拍上限，分别测无争用、DMA 同时写、QUANT 并读、真实重放四组。有效带宽=提交的有效读写字节/测量时间，另计重复请求。实验顺序为行标量锁存、列系数分块复用、按 bank 重排临时区、相邻 VOP 转发、最后做跨单元旁路。每次更新 [footprint][wait]，检查未读输入与新目的区间不交叠。若主因是 SFU 回流或启动气泡，暂停扩口。

### 6.11 ISA 决策

所有新编码待分配。先验证编译器已有序列，然后尝试保持可见结果的透明转发。只有结果集合、同步方式或地址空间改变才新增语义。

| 功能 | 原链 → 建议层级 | 读写范围与完成 | 代价和回退 |
|---|---|---|---|
| SILU/SIGMOID | MUL/EXP2/ADD/RECIP/可选 MUL → 现有 22/21 | FP32 A、B → 单 tile，末写完成 | C8 循环，退回展开 |
| SWIGLU_Q | SILU/MUL/QACT → 联合命令候选 | 读 G、U 字区，写 ACT 块和尺度，双方完成才释放 | 行缓存，退回普通 QACT |
| RMSNORM_Q | RSSQ、缩放、QACT → 先复用 RSCALE/CSCALE | x、γ、ε 到 ACT；原行保留至缩放结束 | 归约及缓存，退回独立归约 |
| SMX_UPDATE | MAX/EXP2SUB/RSUM → 先 FSUM，再评估多输出命令 | 读分数、掩码和旧状态，写 P、α、m、l，未经单独事件不得提前读 | 多目的与同步，退回分步 |
| ROPE | 四乘两加减 → VOP 子功能候选 | 输入两半和系数表，输出两半均提交 | 暂存与额外寻址，退回六条 |
| CONV7_STEP | 七项 MUL/ADD → 局部微序列或独立状态命令 | 读门控、系数、旧槽，写结果和新槽，游标由状态管理确认 | 多读口和状态恢复，退回 LD/ST 与 VOP |

多地址命令若超出原 cmd_t 表达范围，先定义版本化描述符，不能借用未启用 flags。同步更新编码、目标能力哈希、编译器选择、模拟器、pkg、SEQ、等待表和反例测试。旧设备不识别时重新 lowering，禁止默默忽略。单在途也须检查可见性；模式 1 核对所有在途访问范围，模式 2 对 VPU 生产者按相对次序维护 WAITC 掩码，不可只等最近一条。

### 6.12 优先级和立项门槛

| 优先级 | 证据与问题 | 首次实验 / ISA | 观察收益 | 主要代价 / 难度 |
|---|---|---|---|---|
| P0 | 12 类基础功能，地址接近 64K | §4 与 §7，无新增 | 正确性与周期基准 | TMEM 接口，中 |
| P1-A | SiLU 占 1200 条，C8 依赖可能提高面积 | §6.1 三构建，已有指令 | 区分发射减少与算术加速 | 复合级、Fmax，中 |
| P1-B | 门控乘积单向 720 KiB | §6.2 PC62→63，先透明暂存 | 降低端口压力，再推广到 RMSNorm | 跨单元反压，高 |
| P1-C | 卷积核心 346112 个元素、历史多次读 | §6.6 两行预读与分块 MAC | 降低历史等待和乘积写回 | 槽一致性及 BRAM，高 |
| P2 | Softmax、RoPE、混合精度 | FSUM 边界、旋转暂存、分段近似 | 依实测上下文调整 | 精度与额外端口，高 |

研究假设分别为“按激活分布分配函数精度”“用可证明存活期的缓存跨越单在途指令边界”“按卷积历史复用距离选择驻留层”。上游已提供的 VSIG、FSUM、MAC 作为对照。建议预先登记工程门槛：兼容组必须零位差，热点整层周期至少改善 5% 或等吞吐资源/能量显著改善，且整网无超出复测波动的退化。只改善单核但系统无收益则缩减，出现死锁、精度超标或布线不收敛则回退。5% 为建议立项阈值，非实测结果。

<a id="s7"></a>
## 7. 验证设计

### 7.1 独立 Golden Model

建议 Python 输入为八字机器码、寄存器快照、初始 TMEM 位型、target 和种子。独立解析地址与广播，逐行生成源坐标、逐次舍入结果、有效写地址及值、完成事件和预期异常。每个命令执行前保留输入快照，对不允许的覆盖先报错。按位模型使用整数位操作复现 RNE、FTZ、范围缩减和 64 项折叠，另设高精度数学参考，不把 DUT 调用结果当期望值。

### 7.2 兼容组

固定版 [Machine._vop][sim] 验证程序语义，[原始 RTL][vpu] 验证启动、重放和退休。先用相同输入交叉核对独立模型与两者，再接候选 RTL。比较每个有效字的地址和 uint32 位型，记录首次差异的 PC、动态序号、行列、输入、期望、实际及波形周期。允许延迟改变，禁止重复提交、越界或遗漏写。旁路仅在已经声明的可见边界比较，透明实现仍须保留原写入。

### 7.3 近似组

校准、选择和最终测试数据分离。先固定同一目标权重格式与输入，单独开启每项近似，再做组合。误差阈值需在看测试集之前由算法与硬件负责人冻结；缺少上限时仅报告曲线，不作通过判定。

| 层次 | 指标与控制变量 |
|---|---|
| 单算子 | 最大/平均绝对误差、相对误差（近零单列）、ULP 分布、单调性、饱和率和特殊值分类 |
| 单层 | 同一输入下输出余弦相似度、最坏通道、归约和 KV/卷积状态误差 |
| 整网 | 固定前缀逐位置比较 logits、Top-1 一致率、Top-k 集合重叠和语料困惑度，再独立做自由生成 |
| 真实任务 | 文本任务准确率、图像问答得分、语音转写字错率和输出音频可懂度。固定媒体编码、采样和解码设置，分离 PC 端变化 |

### 7.4 模块回归

| 编号 | 激励 | 对照与观察点 | 通过条件 |
|---|---|---|---|
| T01 | 12 种必需功能及禁用组合 | cmd、start、done、写口 | 合法逐字一致，非法无写 |
| T02 | 4 种广播，stride=0/129，尾列 1/7/8/9 | ta/tb/tw 地址和掩码 | 无越界，标量不读 B |
| T03 | PC14、PC46 原位和非法偏移 | 输入快照、两端地址 | 同址正确，危险别名拒绝 |
| T04 | ±0、非规格化、NaN、∞、临界指数与极值 | 位型、每级舍入 | 按 §3.3 与 §4.4 |
| T05 | 63/64/65/2048 列，连续行，同值极大 | partial、root_v、索引 | 顺序一致，无串行污染 |
| T06 | TMEM 同 bank 冲突和丢读 | gnt、ren、rhold、en_b | 重放只消费一次 |
| T07 | WBUF 临满，连续拒写 50 拍，同拍入出 | wn、push、pop、dn | 无溢出、重复或早退 |
| T08 | EXP2 后 COPY，归约后连续乘法 | can_begin、last_tap、写序 | 无输出碰撞 |
| T09 | VSIG 两档 CNS；FSUM 63/64/128、漏取或错取 | P、行和、take、能力 | 满足配对，非法程序拒绝 |
| T10 | 入队、回流、末写、后台行和时复位 | cq、WBUF、标签、done | 新任务无旧响应 |
| T11 | PC62→63，量化延迟、旁路空间不足 | 信用、码、尺度、槽 | 有界回退，无互等 |
| T12 | p0/15/16、混合权重、短卷积环回 | 张量、最终状态、输出 | 同格式零位差，近似按独立门槛 |

### 7.5 断言与覆盖

保持未授权的写头，阻塞时待接收数据、地址、掩码及身份稳定。每条普通命令的每个有效目的元素恰好提交一次，无效 lane 无写。检查队列占用守恒、空不弹、满不覆盖、完整末写前不得 done。FSUM 后台和 take 分别计账。复位后禁止旧代次提交。假设下游最终响应、无外部取消且命令有限，合法任务最终退休。覆盖 func×广播×尾块、重放×写阻塞、复位×阶段及能力负例。仿真超时只作定位，不能证明死锁不存在。

<a id="s8"></a>
## 8. 性能计数与 PPA

以下为建议计数项。每轮启动前清零，核域上升沿累计，任务排空后读取同一快照。建议 64 位并提供溢出标志，受资源限制时分组构建。现有 pf_u/pf_frz 单独保留对照。

| 计数器 | 增量条件 |
|---|---|
| vpu_busy_cycles、vpu_op_count | 有待执行、在途或未提交写时每拍加一；实际接收按 func 加一 |
| alu_active_cycles、sfu_active_cycles、reduce_cycles | 各路径有有效数据推进时分别加一，允许重叠 |
| lane_valid_count | 首次发射成功的有效元素数，排除补零、重放和复合回流 |
| tmem_read_stall、tmem_replay_count | 有效读因仲裁未前进的拍数、实际重新请求的组数 |
| wbuf_full_cycles、tmem_write_stall | 信用不足阻塞前端的拍数、队首写有效未获授权的拍数；另报物理满拍 |
| pipeline_bubble | 有工作但无有效组发射，且不属于明确读写阻塞或必要复合回流 |
| bypass_bytes | 旁路握手有效 lane 数×4，保留的镜像写另计 |

主停顿按写信用、读等待、复合回流、归约等待、其他气泡互斥归因；流水局部活动、写端阻塞不能直接相加。测 start 至 done 的 Latency、同类输入平均 II、有效元素/秒和 lane 利用率（有效元素除以同类可用槽位，分基础与复合）。TMEM 读写按实际接受的有效字计，重放另列。

统一器件、工具版本、目标频率、工作负载和活动窗口。报告模块与整机 LUT、FF、DSP、BRAM，布线后 WNS、hold、脉宽和实测通过约束的最高测试频点。功耗仿真注明 SAIF 覆盖及环境；实板报告电源轨、空载、采样频率与积分时间。区间能量除以操作数或生成 token 数，明确是否扣除空闲功耗。

冷暖分组，记录 Prefill 位置数/用时、首 token 延迟、首 token 后的 Decode token/s、每 token 能量及任务精度。报告运行次数、中位数和 P95。若基线不可重叠时间占比 f 的部分加速 s 倍且其余不变，总加速为 `1/((1−f)+f/s)`。不能将 62.79% 代入 f；若改动影响仲裁、频率或重叠，重测关键路径。

<a id="s9"></a>
## 9. 实施节点

| 阶段 | 输入与工作 → 交付 | 退出条件 / 回退 |
|---|---|---|
| 1 功能冻结 | §1 轨迹及 target → 清单、地址校验和接口签核 | 32K 重映射未过，先用 64K |
| 2 数值基线 | §3–4、[浮点测试][tf] → 独立模型和单元替身 | 位型不符先定位原 FP 步骤 |
| 3 RTL | 原 VPU 与精简路径 → T01…T08、T10、资源及时序报告 | 关闭并发和可选功能排障 |
| 4 上游能力 | C8 与 [SE 测试][ts] → T09、VSIG/FSUM 单项曲线 | 关闭能力，恢复普通链 |
| 5 融合 | PC62/63、RMSNorm、卷积 → T11 和整层测量 | 退回 TMEM、普通 QACT 和逐 tap |
| 6 精度 | 校准和保留集 → 精度/PPA 曲线 | 敏感路径恢复 FP32 |
| 7 集成 | T12、完整构建 → 板测及多轮请求记录 | 保留最后通过配置和首次差异证据 |

接口冻结清单：TMEM 容量与仲裁组合、WBUF 和重放、C8 是否保留及 CNS、目标时钟、QUANT_XD 与旁路信用、FSUM 屏障、精度误差预算。首版不依赖新编码。

<a id="config"></a>
## 10. 宏定义与参数设计

**先核对复合函数的数据通路，再决定编译器能生成什么。** 基线保留 §3.4 的精简 VOP 及 FP32 舍入顺序。W4F 权重只改变 MXU 输入，不允许据此把 VPU 激活改成四位。

**配置入口**　见[架构 §8](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#config)。拟用 `HSA_VPU_VARIANT` 静态选择 0 原核、1 裁剪核、2 试验核。宏只按 §8.2 隔离环境和观测逻辑。下列“拟”项均为待实现设计，扫描值不代表已经通过验证。

### 10.1 参数传递与派生约束

| [slice][slice] → [VPU][vpu] | 类型与起点 | 推导与约束 |
|---|---|---|
| `LANES/VPU_CL` → `LANES/CL` | 上游 int，8/2 | 4/1、8/2、16/4 分别试编。CL 是长复合函数路数，C8 单独计。双读单写按 12×LANES B/拍计，8 路为 96 B/拍逻辑需求 |
| `HAS_DSTEP` → `HAS_SS` → `HAS_SE` | 派生，精简组 0 | 固定版 `HAS_SS=HAS_DSTEP && LANES==8 && D>=32`。VPU 内 SE、C8 据此生成。`SE_R=0` 不会单独关闭 C8 |
| `VPU_SIG/VPU_FSUM/VPU_CNS` → `VSIG/FSUM/CNS` | 上游 int，0/0/3 | 前两项仅在 HAS_SS 时传入，CNS 取 3 或 5。还须检查 CAPS2[19]/[16]。不得仅根据请求位发布能力 |
| `VPU_MAC/VPU_OUTER1/OUTER` | 上游，目标 0/0/0 | MAC 的 B 限标量或每列且列数≤256。OUTER1 要求 MAC 且完整 OUTER 关闭。保留原多指令回退 |
| `LM/LA/SL/NP/RL` | 内部常量及派生 2/4/7/64/8 | SL=1+LM+LA，RL=64/LANES，须整除且 RL≥LA。16 路已到 4 拍边界。改流水须连同有效位、地址和归约反馈调整 |
| `ARB_MASK` → `WBUF` | 派生 bit，基线 1 | 非 SE 4 项、SE 8 项。改变 TMEM 授予方式必须同步写缓冲。拟开放 `WBUF_ROWS` 时先重算最长在途返回与信用 |

普通功能仿真保留 `ifndef SYNTHESIS` 的非法指令和归约检查。若拟用 `C8_STANDALONE=1` 单独保留复合函数，须解耦 SE 尾部、复核共享乘加仲裁及能力寄存器，默认 0。

### 10.2 优化选项及联动

| 对应方向 | 配置项与取值（首项为起点） | 生效条件、改动边界与代价 |
|---|---|---|
| §6.1、6.8 非线性 | 上游 VPU_SIG、VPU_CNS。拟 `SFU_MODE={original,lut,pwl,poly}`，`SFU_SEG={16,32,64}`，`SFU_SHARE={shared,dedicated}` | 原序列与 C8 先逐位对照。近似版单独冻结范围、系数、饱和与极值，比较查表 RAM、DSP 复用及 II |
| §6.2–3 量化 | 拟 `Q_SOURCE=vpu`，`VQ_OP={swiglu,rms}`，`RMS_BUFS={1,2}` | QUANT 统一接收。先留原写，768 项门控块 3 KiB，2048 项原行单/双缓冲 8/16 KiB。归约结束后才能用行因子 |
| §6.4 在线归约 | 上游 VPU_FSUM。拟 `SMX_MODE={vop,fsum,update}` | FSUM 要非标量 B、行数≤256、列数≥64。EXP2SUB 与 RSUM 按序配对，HALT 前取完。update 新语义需独立能力与误差测试 |
| §6.5–6 旋转、短卷积 | 拟 `ROPE_MODE={vop,rot4,rot3}`、`CONV_MODE={vop,mac,scstep}` | rot4 保留四乘舍入，rot3 另验误差。MAC 先核 B 模式。SCSTEP 由 DMA 侧协调状态提交，VPU 不另设环游标 |
| §6.7、6.9–11 精度和搬运 | 拟 `VEC_FMT={fp32,bf16,fp16,fixed}`、`V_FWD={off,bcast,chain}` | 先只降函数内部精度，累加保持 FP32。改存储需与 TMEM 打包协议匹配。转发要求地址、掩码和生产者版本命中，失配重读。新编码待分配 |

### 10.3 最小配置回归

| 试验 | 仅改变的配置 | 观测、准入与回退 |
|---|---|---|
| V0 并行度 | LANES 4/8/16，同步 RPB 和 CL | 比 63/64/65 归约、原地更新和连续拒写。数值或反馈错退 8/2 |
| V1 复合函数 | C8 参照组先开 DSTEP，随后分别开 SIG、FSUM，最后扫 CNS | 对照 §5 并扫 16/63/64/128 列。统计实际发射、WBUF 停顿和整层周期。触发不足时保留 VOP |
| V2 融合或近似 | 每次只换 Q_SOURCE 或 SFU_MODE | 随机停顿至缓冲满，比较提交序列。近似版另按 §7.3 测任务质量和能耗，任一未过退 FP32 经 TMEM |

<a id="s10"></a>
## 11. 证据与参考资料

**版本**　工作树 docs/v1-top-level-spec，HEAD c0913da3de8ecd28e11970b1d1a7ac526f120d6f，导入子树 3c0f989c5f3ab1375471638537dc1801c34d47cc，与顶层记录一致。[OpenTPU 固定版][up] 版本 d84db55712aba0d40811d7762cb052f05d55b7e5 取自导入记录。Omni 文档及网页样本按本地工作树读取。旧 [MoE ISA][old]、[进展][prog] 仅供兼容背景。

- 设计：[顶层][top]、[架构 v2][v2]、[算子分析][analysis]、[评审][review]、[算法调优][alg]、[SEQ][seqspec]。软件入口为 [compiler.vop][comp]、[isa.vop / exp2sub_sum / fsum_take][enc]、[Machine._vop / _fsum_check][sim]、[waits.footprint][wait]。
- 测试参考：[浮点 RTL][tfr]、[线性递推扩展][tv]、[量化][tq]、[上游 SEQ/VPU 探索][exp]。实验线只用于对照。
- 本地记录根目录 `E:\NJU课题组\D-Smart\MoE_FPGA\_spec_work\lfm3_omni_isa`。isa_text.py:95–165 为 compile、convolution、attention、text_step；profile_isa.json 与 profile_isa_variants.log 区分早期配置和开关；reduced_isa_comparison.json 记录 18 步及 p15…17 的 logits 位一致，reduced_isa_position_sweep.json 为位置扫描；fsum_check.json 是合成输入，arch_isa_exploration.json 的 FP64 代数检查不含 QACT/MXU。本次只读复算，没有新硬件或模型实验。

**外部依据**　检索窗口 2023-12-17 至 2026-12-17，器件手册和持续维护的仓库不限首发年份。下列资料用于提出对照，不作为本机 PPA 结果。

1. AMD [UG579][ug579]、[UG573][ug573]、[PG060][pg]、[UG906][sta]。分别用于 DSP、BRAM、浮点 IP 差异与脉宽检查。自定义浮点规则以固定 RTL 为准。
2. Kim 等，[Hardware Accelerator for Approximation-Based Softmax and Layer Normalization in Transformers](https://doi.org/10.3390/electronics14122337)，Electronics 2025。借鉴指数分段和迭代近似，LayerNorm 的均值路径不能直接移入 RMSNorm。
3. [QuaRot](https://proceedings.neurips.cc/paper_files/paper/2024/hash/b5b939436789f76f08b9d0da5e81af7c-Abstract-Conference.html)，NeurIPS 2024。参考低比特异常值处理，旋转跨过门控与卷积需另证。
4. [FlashAttention-3](https://papers.nips.cc/paper_files/paper/2024/hash/7ede97c3e082c6df10a8d6103a2eebd2-Abstract-Conference.html)，NeurIPS 2024。参考异步计算重叠，不移植 Hopper 时序假设。
5. [AraXL](https://arxiv.org/abs/2501.10301)，2025 预印本。借鉴向量通道物理分组，目标 FPGA 要重测旋转网络与布线。
6. [hls4ml 激活函数实现](https://github.com/fastmachinelearning/hls4ml/blob/main/hls4ml/templates/vivado/nnet_utils/nnet_activation.h) 与 [Liger Kernel](https://github.com/linkedin/Liger-Kernel)。前者参考 HLS Softmax 变体，后者参考 GPU 算子融合边界，未移植或复现。

[top]: HSA-Omni-ACC-v1_顶层设计Spec.md
[alg]: HSA-Omni-ACC-v1_算法调优与研究方向.md
[seqspec]: HSA-Omni-ACC-v1_SEQ-IMEM模块设计Spec.md
[v2]: LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md
[analysis]: LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md
[review]: LFM3-Omni-2B_ZCU102架构与优化方案评审.md
[old]: ../HSA-MoE-ACC-v1/HSA-MoE-ACC-v1_ISA指令集架构Spec.md
[prog]: ../HSA-MoE-ACC-v1/HSA-MoE-ACC-v1_项目进展与实验记录.md
[up]: https://github.com/FeSens/openTPU/tree/d84db55712aba0d40811d7762cb052f05d55b7e5
[ug579]: https://docs.amd.com/api/khub/documents/pTysoma4TYgNH95BrY1Sbw/content
[ug573]: https://docs.amd.com/r/en-US/ug573-ultrascale-memory-resources/Block-RAM-Summary
[pg]: https://docs.amd.com/r/en-US/pg060-floating-point/Denormalized-Numbers
[sta]: https://docs.amd.com/r/en-US/ug906-vivado-design-analysis/Report-Pulse-Width
[p16]: ../../web/LFM3-Omni-2B-Visual/public/data/p16-reduced.json
[p15]: ../../web/LFM3-Omni-2B-Visual/public/data/p15-reduced.json
[p0]: ../../web/LFM3-Omni-2B-Visual/public/data/p0-reduced.json
[p4]: ../../web/LFM3-Omni-2B-Visual/public/data/p16-fp4.json
[export]: ../../web/LFM3-Omni-2B-Visual/scripts/export_trace.py
[vpu]: ../../third_party/opentpu/rtl/vpu/otpu_vpu.sv
[fp]: ../../third_party/opentpu/rtl/vpu/otpu_fp.sv
[pipe]: ../../third_party/opentpu/rtl/vpu/otpu_fpipe.sv
[tree]: ../../third_party/opentpu/rtl/vpu/otpu_vtree.sv
[quant]: ../../third_party/opentpu/rtl/vpu/otpu_quant.sv
[sc]: ../../third_party/opentpu/rtl/vpu/otpu_se_comp.sv
[tail]: ../../third_party/opentpu/rtl/vpu/otpu_se_tail.sv
[slice]: ../../third_party/opentpu/rtl/top/otpu_slice.sv
[seq]: ../../third_party/opentpu/rtl/seq/otpu_seq.sv
[tm]: ../../third_party/opentpu/rtl/mem/otpu_tmem.sv
[pkg]: ../../third_party/opentpu/rtl/top/otpu_pkg.sv
[pump]: ../../third_party/opentpu/rtl/exp/vpu_pump/vpu_pump_lane.sv
[exp]: ../../third_party/opentpu/rtl/exp/seq_vpu/cands.txt
[dsp]: ../../third_party/opentpu/rtl/tech/xilinxus/otpu_tech_dsp.sv
[obs]: ../../third_party/opentpu/docs/observability.md
[isa]: ../../third_party/opentpu/docs/isa.md
[pyfp]: ../../third_party/opentpu/opentpu/fp32.py
[enc]: ../../third_party/opentpu/opentpu/isa.py
[comp]: ../../third_party/opentpu/opentpu/compiler.py
[wait]: ../../third_party/opentpu/opentpu/waits.py
[sim]: ../../third_party/opentpu/opentpu/isasim.py
[tf]: ../../third_party/opentpu/tests/test_fp.py
[tfr]: ../../third_party/opentpu/tests/test_fp_rtl.py
[tv]: ../../third_party/opentpu/tests/test_vops.py
[ts]: ../../third_party/opentpu/tests/test_se_vpu.py
[tq]: ../../third_party/opentpu/tests/test_quant_rtl.py

## B 首轮接口冻结（2026-12-29 Profile B-v2 修订）

> 建议统一采用 **Profile B-v2（64K TMEM / 64K IMEM / 双 HP）**，以 **`ISSUE_MODE=0` + W8** 作首次功能联调，园区演示切 **`ISSUE_MODE=1/2` + `mixed-attn` FP4**。

以[公共接口冻结 P0](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract)与[园区演示四端对齐 Spec](HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)为准。以下约束优先于上游对照和候选方案：

- **2026-12-29 容量升级与 PR #20 衔接**：PR #20 已合入 `rtl/vpu/hsa_vpu.sv` 与 `rtl/vpu/hsa_vpu_check.sv`（支持 12 种基础功能与参数化 `WORDS`、`ENABLE_ARGMAX`/`ENABLE_RMAX`）。随 Profile B-v2 将 `TMEM_WORDS` 升至 **65,536**，同步将 `hsa_vpu_check` 实例化边界与 `tests/vpu/tb_checks.sv` 越界用例更新至 65,536；E1 常驻掩码按能力启用 `MIN/RMAX`，园区演示采用选择性子词表 LM Head + PS 侧 GBNF 掩码，不依赖设备端 `ARGMAX + RLD`。
- **FRZ-003/005/007**：B 不启用第二条未退休命令。`vpu_gnt` 是整组授权，`v_ren` 表示读推进，`v_rhold` 时保持 VA/VB 配对，成功后下一拍才消费。WBUF 入队不算提交，末写被接收并保证后续可见后报 done。关闭直通，用双源交替失利、写回阻塞和 64K 地址边界测试。
