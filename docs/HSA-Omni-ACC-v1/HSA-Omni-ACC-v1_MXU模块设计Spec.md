# HSA-Omni-ACC-v1 ｜ MXU 模块设计 Spec

**设计评审稿 · 2026-12-17 · 未签核**　[2026-12-26 模块实现及验收边界](#mxu-w8-status)

[1 范围与优先级](#s1) · [2 原始架构](#s2) · [3 接口与命令](#s3) · [4 执行与数值](#s4) · [5 FIFO 与多行](#s5) · [6 drain 与完成](#s6) · [7 优化设计](#s7) · [8 性能模型](#s8) · [9 验证与准入](#s9) · [10 待冻结项](#s10) · [11 宏与参数](#config)

**本稿依据顶层 Spec_v2、OpenTPU 原始 MXU/Slice/DSP 源码及现有优化分析形成，只定义设计需求和后续研究路线，不表示新增优化已经实现。** 初稿未运行仿真与综合。当前 W8 进度见文末。LFM3 实板验收尚未完成，历史 Qwen/LFM2 的数据只用于实验方法，不能外推 LFM3 的资源、频率、吞吐或功耗（S2:7、S2:29-37）。

| 标记 | 含义 |
|---|---|
| 【源码事实】 | 本次直接读取 OpenTPU RTL、Python、testbench 或原始设计文档所得 |
| 【继承约束】 | 顶层或模块 Spec 已规定的行为，目标板证据另列 |
| 【新增设计】 | 本稿提出的设计或优化需求，需评审和实现 |
| 【待验证】 | 必须通过 ISA、RTL 或板级试验确认的事项 |
| 【待冻结】 | 会改变接口、数值、资源、性能或验收且尚未决定的事项 |

<a id="s1"></a>
## 1. 范围与推进优先级

### 1.1 模块职责与优化边界

MXU 执行 `Y=XWᵀ`：从 DDR 读取权重码和尺度，从 ACT RAM 读取量化激活，将整数累加结果经 FP32 epilogue 写入 TMEM。单 token 投影通常 `M=1`；注意力中四个 Q 头形成的 `M=4` 不是四个 token（S2:636-654）。

| 场景 | 首要问题 | 后续优化顺序 |
|---|---|---|
| 单行 Decode | 权重码/尺度流量和返回等待 | 混合精度质量 → A/B 配对与 credit → FIFO/预取 → 其他计算优化 |
| 多行 Prefill | 同一权重流服务多行的真实收益 | M=2/4 功能和流量 → ACT/TMEM 容量 → PAIR/drain → 阵列扩展 |
| 多行推测 Verify | 全行 LM Head、拒绝后缀和状态事务 | 先算法与功能 ISA，再评估 MXU 缺口；不得与 E3 末行输出混同 |
| 注意力短块 | 结果 FIFO、ACC/ASCALE/RMAX 和 TMEM 写回 | 结果 FIFO/drain 分解 → 布局/调度 → 条件性旁路或流水 |
| 架构研究 | 计算阵列或系统供数已证明是瓶颈 | DSP、MCOLS、WG、PL DDR 分别独立评估，不叠加启动 |

### 1.2 当前工作聚焦

【新增设计】**当前先做 P0 基线和 P1 现有能力对照，不直接启动 DSP、扩列或新存储架构。** 只有测量证明供数、写回或计算阵列是主瓶颈，才进入对应 RTL 原型。

| 优先级 | 工作内容 | 进入下一阶段的条件 |
|---|---|---|
| **P0：构建识别与基线** | 读取 `CFG_UARCH/CAPS`；保存逐 MM 的 A/B、FIFO、ACT、MAC、drain、TMEM、SEQ Trace | 实际 `MXU_IMPL`、参数、数值和停顿构成可复现 |
| **P1：现有能力对照** | `M=1/2/4 × W8/W4F × 普通/PAIR × 当前/候选供数` | 同格式输出一致；实际 DDR 读量和容量符合模型；确定首要瓶颈 |
| **P2：针对性 RTL 原型** | 仅选择 FIFO、预取、结果 FIFO、drain 或旁路中被证实的一项 | 功能冻结，预期整层/整网收益覆盖资源和验证成本 |
| **P3：计算架构研究** | DSP 打包、流水、MCOLS、WG>1 分别评估 | 实测计算阵列饱和，且供数/写回不再主导 |
| **P4：系统级研究** | PL DDR、双源权重、长上下文状态存储 | 独立控制器、容量、CDC、装载和合流均先有证据 |

### 1.3 Must-Have、Should-Have 与 Non-Goals

**Must-Have**

1. 保持现有 MM 的地址、数值、输出和完成语义，保留 W8、普通 W4F 和单行回退。
2. 明确参数、命令字段、FIFO 信用、ACT/TMEM 依赖和 `start/go/rdy/done` 契约。
3. 建立独立功能 Golden、逐 MM Trace、故障注入和端到端 PPA 口径。
4. 多行试验同时报告实际 DDR 权重读量、ACT/TMEM 峰值和 drain，不以 M 增大代替收益证明。

**Should-Have**

- 在当前 MM 内优化码/尺度配对、FIFO 信用和确定性预取。
- 根据实测选择结果 FIFO、drain 调度、TMEM 布局或 drain→QUANT 旁路。
- 并行开展逐矩阵 W4F、FFN 块剪枝和 LM Head 权重/输出分离研究。

**Non-Goals**

- 不在 P0/P1 阶段新增指令、WG>1、MCOLS=8、PL DDR 或专用 Draft 引擎。
- 不把 `DRAM_WAIT` 或 `MXU_STARVE` 单独当作全部停顿，不把功能 ISA 执行时间当作 FPGA 周期。
- 不把 `ceil(M/MCOLS)` 直接当成 DDR 权重重复读取次数；当前源码可在 FIFO 内重放同一权重行。

<a id="s2"></a>
## 2. 原始 MXU 架构与参数

### 2.1 当前源码实现

【源码事实】当前 `otpu_mxu.sv` 是带命令重叠的 systolic 实现，`IMPL != 2` 会触发 `$fatal`，即源码只保留 IMPL=2 的点积实现（MXU:17-25、MXU:279-281）。文档中的 IMPL0/1 是历史对照，不应作为“新增 systolic”的重复工作。

核心行为：

- 每个权重 chunk 可被最多 MCOLS 个 ACT 行复用；4-bit chunk 携带两个 K 块。
- 行首必须满足整行 chunk/尺度和结果 FIFO 信用，开始后不允许行中停顿。
- MXU 持有 drain 头 `h` 和下一命令 `n`，满足格式兼容时下一命令可在前一命令 drain 期间进入流水（MXU:34-39、MXU:104-107、MXU:591-596）。
- PAIR 的两列整数结果在 result FIFO 前合并；epilogue 仍执行既有 FP32 顺序（MXU:1-25）。

【源码事实】`Builder.quantize()` 按 `ACT_ROWS` 划分 stationary chunks，随后由 `Builder.dot()` 为每个 chunk 生成 MM（COMP:2148-2176、COMP:2704-2721）。因此 M>MCOLS 时通常是**一条较大 M 的 MM 内部 replay**，不是编译器先拆成多条 MCOLS 行 MM。replay 减少 DRAM 权重读取，但不减少 advance、MAC、epilogue 或 drain 工作量；性能模型必须分别计算 DDR 节省和计算组开销。

### 2.2 参数分层

| 参数/派生量 | 原始源码或 HSA 目标 | 本稿使用方式 |
|---|---|---|
| `D` | 模块默认 32；HSA 目标 **128** | 权重块元素数及 WG=1 时 B 口 chunk 字节数 |
| `MCOLS` | 模块默认 8；HSA 目标 **4** | 每行组 ACT 列数；M 行分组计算 |
| `ROWS/ACT_ROWS` | 默认等于 MCOLS；HSA 目标 **16** | 单命令最大 ACT 行数，不等于一次计算列数 |
| `LANES/TLANES` | 目标 **8/8** | TMEM drain lane 和 bank 数 |
| `IMPL` | **2，当前源码唯一** | systolic；实际构建经 `CFG_UARCH` 核对 |
| `CL` | 默认 **16** | 每链乘积数；目标构建待核 |
| `E/EL/NL` | 默认 0；派生 `EL=NL=min(MCOLS, max(1,MCOLS/2))` | MCOLS=4 时示例为 **2 条 epilogue/drain lane** |
| `WG` | HSA 目标 **1** | 自然 MM，A/B 口供数；WG>1 另议 |
| `AB` | WG=1 时 **32 B** | A 口尺度读行；WG>1 时为 128 B |
| `TQ` | slice 在 `TMEM_IMPL=3 && RPL` 时启用 | HSA 历史目标 RPL=1，故按 TQ=1 契约评估，实际构建复核 |
| `DEPTH` | MXU 默认 16；slice 以 `FIFO_DEPTH` 覆盖，默认 128 | **目标 FIFO 深度待冻结**，不得混用两个默认值 |
| `RF_ROWS/RF` | 默认 0，按 `LROW+7` 推导 32 或 64 | 目标结果 FIFO 深度待核；可用参数覆盖，须为 ≥16 的 2 次幂 |
| `IQ/QD` | 默认 IQ=0、QD=2 | 两个命令头 h/n；当前 slice 未传 IQ，综合默认 IQ=0；QD>2 本身不保证多个 MM 可同时进入 issuer |
| `FIFO_STYLE/RF_STYLE` | 默认 `block` | 目标 RAM 映射和布线后资源待核 |

参数定义和端口见 MXU:108-228，slice 的覆盖见 SLICE:45-55、SLICE:713-734。

### 2.3 目标形状的派生示例

【新增设计】以下仅按 `D=128、MCOLS=4、CL=16、E=0、RF_ROWS=0` 推导，不是实测配置：

```text
CLS = min(CL,D/8) = 16
EL = NL = MCOLS/2 = 2
LROW = CLS + MCOLS + 5 = 25
RF = (LROW + 7 <= 32) ? 32 : 64 = 32
G(M) = ceil(M/MCOLS) = ceil(M/4)
```

`G(M)` 是计算/ACT 行组数，不是 DDR 权重读取次数。源码在 `M>MCOLS` 时让后续行组重读 FIFO 中同一行，最后一个行组才释放条目；整行物理 chunk 必须能放入 FIFO（MXU:34-39、MXU:725-778）。

<a id="s3"></a>
## 3. 接口与命令契约

### 3.1 外部接口

| 接口 | 主要信号 | 方向与宽度 | 接受、停顿和完成 |
|---|---|---|---|
| SEQ 命令 | `start/go/cmd/rdy/done` | `cmd_t`；ready/done 各 1 位 | `start` 允许 issuer 预读；`go` 允许 consumer 按序使用；`rdy` 受队列和发射状态限制；`done` 仅在 drain/RMAX/写队列完成后产生 |
| 活动状态 | `computing` | 输出 1 位 | 当前 `pop` 消费一个块，不等于整个 MM 计算完成 |
| 性能观测 | `pf_level/pf_starve/pf_block/pf_u/pf_uv` | FIFO 水位、当前状态和每命令计数 | 用于分解缺数、持有数据但不能 pop 等状态，不代替全停顿归因 |
| ACT RAM | `act_blk/act_blk2/act_hi/act_grp/act_ren` → `act_data/act_scale` | 码 `MCOLS×D×8`，尺度 `MCOLS×64` | PAIR 使用第二块索引；只启用有输出的列；尺度记录含 `{da3..da0,Sa}` |
| DDR A 口 | `a_req/a_addr/a_gnt/a_rvalid/a_rdata` | WG=1 时返回 `AB×8=256` 位 | 尺度行和 Sw 按 tag 返回；请求与 B 独立、各口按序返回 |
| DDR B 口 | `b_req/b_addr/b_gnt/b_rvalid/b_rdata` | 返回 `D×8`，目标 1,024 位 | 自然 MM 权重 chunk；地址使用字索引 |
| 可选 W 口 | `w_req/w_addr/w_gnt/w_bv/w_bd` | WG>1 时 `P=WG×D` B | 本目标 WG=1 不使用；不得按 WG=1 的 B 口语义推断 |
| TMEM | `t_ren/t_raddr/t_rdata`、`t_wen/t_waddr/t_wdata/t_gnt/t_lost` | 每 lane 32 位地址和 32 位数据 | ACC/ASCALE 读、结果/RMAX 写；TQ=0 由 grant 推进，TQ=1 使用读 replay 和写队列 |
| 可选 XPOST | `w_slot/w_one/p_*` | WG>1 专用 | 不属于当前目标，不得用于证明 WG=1 能力 |

接口出处：MXU:158-228；顶层接口约束见 S2:658-664。

### 3.2 MM 命令字段

`cmd_t` 已由 SEQ 将 `w1/w2/w3` 的寄存器相对地址解析为实际地址，`lg` 仅用于 WG>1（PKG:90-105）。

| 字段 | 含义 | 单位/检查 |
|---|---|---|
| `cmd.w1` | 权重码基址 `sa` | DDR 字节地址，按 D 对齐 |
| `cmd.w2` | 权重尺度基址 `ssa`；ASCALE 时按其语义指 TMEM 地址 | 与 `UNIT/RSC/ASCALE` 联合解释 |
| `cmd.w3` | 输出基址 `out` | TMEM 32 位字地址 |
| `cmd.w4[15:0]` | 输出列数 N | 必须非零 |
| `cmd.w4[23:16]` | K 块数 KB | 必须非零；决定行 chunk 和 FIFO 容量 |
| `cmd.w4[31:24]` | 起始 K 块 `k0` | PAIR 必须为偶数 |
| `cmd.w5` | 权重行 stride `rs` | DDR 字节；与格式和对齐联合检查 |
| `cmd.w6[15:0]` | 输出行 stride `ors` | TMEM 字；决定 drain bank 行程 |
| `cmd.w6[23:16]` | ACT 行数 M | `M≤ROWS`；RMAX/ASCALE 另限 `M≤MCOLS` |
| `cmd.w6[31:24]` | ACT 起始块 `ab` | `ab+有效块≤ACT_BLOCKS` |
| `cmd.w7` | 尺度 stride `srs`，或 SPL/HLD 扩展 | 按格式和选配功能解释 |
| `cmd.flags` | `UNIT/ACC/RMAX/ASCALE/WF/PAIR/RSC` 等 | 非法组合必须在产生副作用前拒绝 |

字段译码见 MXU:448-588；Python 独立功能对照见 ISASIM:749-822。

### 3.3 数据流总图

```text
SEQ start
   |
   v
[命令队列 h/n] -- go/release --> [consumer 可消费]
   |
   +--> [issuer：A/B/W 请求、槽位预约、tag]
   |          |
   |          v
   |    [码 FIFO + 尺度 FIFO]
   |          |
   |          +-- 整行就绪 row_in + 格式匹配 + RF credit
   |                         |
   v                         v
[ACT RAM] ----------> [pop / systolic 点积]
                           |
                           v
                    [result FIFO]
                           |
                           v
              [i2f × Sw × Sa' / PAIR 合并]
                           |
              +------------+-------------+
              |                          |
         [普通 drain]             [ACC/ASCALE RMW]
              |                          |
              +------------+-------------+
                           |
                    [RMAX 附加写]
                           |
              [所有结果和写队列排空]
                           |
                          done
```

<a id="s4"></a>
## 4. 执行与数值契约

### 4.1 整数累加与 FP32 epilogue

【源码事实】自然 MM 的基本计算为（MXU:1-15）：

```text
c  = Σ(i∈g) act[j][i] × w[i]                 // D/8 元素组
sh = W − dw(n,k,g) − da[j][k][g/2]           // W8:16，W4F:11，NVFP4:13
acc = ΣkΣg (sh≥0 ? (m(n,k,g)<<sh) : 0) × c   // 48 位精确整数
y  = (i2f(acc) × Sw[n]) × (Sa[j]×2^-W)       // 保留既定 FP32 顺序
```

- `RSC` 的尺度行仅含 Sw；`UNIT` 等效 `Sw=1、dw=0、m=1`，不读取权重尺度行，但 ACT 的 Sa 仍参与计算。
- 一次 MM 内同一 ACT 行跨块使用同一个 Sa；跨量化范围须拆分 MM 并按序累加（S2:644-648）。
- i2f、两次尺度乘法、ACC/ASCALE/RMAX 不得被擅自合并为另一种舍入顺序。
- W4F 的一个 D 字节 chunk 含低/高两个 K 块，普通路径分两次消费，PAIR 一次消费并由两列分别累加（MXU:10-15）。

### 4.2 ACC、ASCALE 与 RMAX

| 功能 | 必须保持的行为 | 完成约束 |
|---|---|---|
| ACC | 读取旧 TMEM 字，执行既有 `(old)+new` 顺序并写回 | 读请求、读数据、fmadd 和最终写全部结束 |
| ASCALE | 要求 `UNIT+ACC`，先读取每行校正因子，再计算 `old×alpha+new` | 因子加载与任何在途写保持顺序；TQ 下读不得越过旧写 |
| RMAX | 输出区外另写每行最大值，地址为 `out+M×ors+j` | 每列候选按序更新；最后一次 RMAX 写获准后才 `mx_done` |

RMAX 的更新使用排序键，同一列每周期只能更新一次；源码对此有仿真断言（MXU:2455-2488、MXU:2560-2566）。ACC/ASCALE 的读改写和 TMEM 输入级见 MXU:2407-2453。

### 4.3 尾部、非法组合和默认回退

- 普通 4-bit 奇数 KB 的最后一个高半块无效；PAIR 的缺失块乘数按 0 处理，不得读取或累加另一 QACT 的内容（MXU:1-15、MXU:869-870）。
- `M>ROWS`、PAIR 超列、RMAX/ASCALE 超 MCOLS、FIFO 放不下整行、非法 WG/GRP 等均须拒绝（MXU:302-346）。
- `N=0` 或 `KB=0` 按现有零总量语义处理，不得产生非预期输出；编译器应先拒绝不需要的非法程序。
- 能力不足或数值参考未冻结时，回退 W8、普通 W4F、M=1 和原 TMEM drain。

<a id="s5"></a>
## 5. FIFO、多行与 PAIR

### 5.1 FIFO 逻辑状态模型

以下是【新增设计】用于评审和验证的逻辑模型，**不是现有 RTL 的显式状态枚举**：

```text
[FREE]
  |  issuer 预约槽位和 A tag
  v
[RESERVED]
  |  A/B/W 各自按序返回，tag 标明数据归属
  v
[FILLING]
  |  chunk 及所需尺度均到齐
  v
[PAIRED]
  |  整行 row_in + go + RF credit
  v
[CONSUMING]
  |  非 replay：按消费释放；replay：最后行组才释放
  v
[FREE]

任意在途状态 -- reset/abort --> [ISOLATED] -- 旧返回排空且不能污染新任务 --> [FREE]
```

【源码事实】现有实现已经具备：

- 发射前预约 chunk 槽位和 A tag，A/B/W 各自按序返回（MXU:629-639、MXU:781-849）。
- `want_iss/go_iss` 同时检查 FIFO 空间、A tag 空间和外部 grant；A/B 地址与请求接受分开处理（MXU:790-865）。
- 行首 `row_in` 要求整行 chunk 和尺度就绪；`pop` 还受 `go`、格式、结果 FIFO 空间和特殊行限制（MXU:725-755）。
- `pf_starve = more && f_count==0`；`pf_block = more && f_count!=0 && !pop`；`computing=pop`（MXU:851-855）。

【新增设计】优化不得破坏“预约不溢出、返回不串槽、行中不停顿、最后消费者释放”四项不变量。

### 5.2 多行：计算组与 DDR 流量分开

| M/模式 | 计算/ACT 行组 G | PAIR 可行性 | DDR 权重读取与容量 |
|---|---|---|---|
| M=1 | 1 | 可检查 | 每个权重行按命令流读一次 |
| M=2 | 1 | `2M=4`，可检查 | 一次权重流服务两行；比较普通与 PAIR |
| M=4 | 1 | 不可 PAIR，回退普通 W4F | 一次权重流服务四行；重点测 ACT/TMEM/drain |
| M>4 且≤ROWS | `ceil(M/4)>1` | 不可 PAIR | 后续组重读 FIFO，不必然重读 DDR；整行必须放入 FIFO |
| RMAX/ASCALE | 另限 M≤4 | 同左 | 超 MCOLS 的功能不得因 ACT_ROWS=16 而误开 |

【源码事实】当前源码的重放路径中，第 0 组 pop 不释放条目，后续组按 `head+k` 读取，最后组才释放（MXU:34-39、MXU:725-778）。因此：

```text
G_compute = ceil(M/MCOLS)            // 计算组数
G_DRAM    = 实际权重行流读次数        // 以 A/B 计数为准；当前重放路径可为 1
禁止直接写 B_DRAM = G_compute × B_weight
```

物理 chunk 数按 W8 为 KB、4-bit 为 `ceil(KB/2)`；普通 4-bit 一个 chunk 两个 advance，PAIR 一个 advance。整行门控和重放均要求该物理行能放入 DEPTH（MXU:308-328、MXU:725-778）。

### 5.3 PAIR 契约

PAIR 仅用于 WG=1 的 4-bit MM：

- `2M≤MCOLS`、偶数 `k0`、尺度和步长对齐、ACT 副本有效。
- 偶数块来自 ACT 行 `j`，奇数块来自复制行 `j+M`。
- 两列分别累加后在 result FIFO 前合并整数结果；合并发生在 FP32 转换之前，因此 PAIR 本身不引入额外 FP32 加法（MXU:2037-2065）。
- M=2 可检查；M=4 回退普通 W4F；WG>1 的 GRP 不使用 PAIR（MXU:10-15、MXU:315-323）。

【待验证】整数和一致不自动证明所有 FP32 路径一致。应分别比较普通/PAIR 的组尺度、48 位累加、i2f、ACC/ASCALE/RMAX 和最终 token，尤其比较“单行 PAIR”与“多行普通 W4F”的真实参考，而不是混用两个基线。现有 `test_pair.py` 已覆盖行选择、DUP 和 epilogue，`test_mx.py` 也覆盖特定整数配置，可作为扩展入口（TESTP:35-85、TESTM:202-240）。

### 5.4 命令重叠

当前 drain 头为 h，pop 头在 h 的全部 chunk 消费后可切到 n。只有 PAIR/pg 相同、PAIR 时 M 相同，且 WG 路径格式兼容时才允许重叠（MXU:591-596、MXU:3250-3256）。

【新增设计】后续优化不得假定任意连续 MM 都可重叠。编译器应记录可重叠对；RTL 断言在格式不兼容时不得提前切换 pop 头，且 h 的 ACC/ASCALE/RMAX 状态不得被 n 改写。

<a id="s6"></a>
## 6. drain、结果 FIFO 与完成

### 6.1 输出 stride 与 drain 行程

【源码事实】`drain_run(ors)` 由输出 stride 和 LANES 的 gcd 决定，并受 NL 限制（MXU:293-300）：

```text
run_raw = LANES / gcd(ors,LANES)
run = min(NL,run_raw)
```

在 LANES=8、NL=2 的示例中：

- `ors=256`：gcd=8，`run=1`，同一输出行的多个结果落同 bank。
- `ors=255`：gcd=1，`run=2`，可使用两条 drain lane。

【新增设计】优先通过输出布局使 drain 不成为瓶颈，再评估增加端口。编译器需同时检查 RMAX 附加区和 ACC 旧值区，不能只优化普通输出 tile。

### 6.2 结果 FIFO 信用

`RF` 按 `RF_ROWS` 或 `LROW+7` 推导；pop 时必须为当前及后续行保留空间，计数 `rows_live` 与 `rows_p`（MXU:243-250、MXU:729-755）。

【待验证】

- FFN 长行、注意力 K=128 短行分别测 RF 水位和 pop block。
- MCOLS=4、CL=16 的示例推导 RF=32，不得把其他构建的 64 直接当目标。
- 调整 RF_ROWS 时同时报告 LUT/BRAM、布线、长流水在途行和整层收益。

### 6.3 TQ=0 与 TQ=1

| 模式 | 推进与写回 | 必须验证 |
|---|---|---|
| TQ=0 | `ea=t_gnt`，TMEM grant 可冻结整个 epilogue | grant 扇出、drain 延迟、结果 FIFO 反压 |
| TQ=1 | 读由 TMEM replay，写经三项队列；`ea` 由队列空间、replay 和读写顺序寄存器产生 | 队列不溢出、读不越过旧写、lost 后只消费一次、写队列排空后才完成 |

TQ=1 的写队列有溢出、读越过写等仿真检查（MXU:2666-2789）。目标若确为 `TMEM_IMPL=3/RPL=1`，E4/多行不得另建一套互相矛盾的 drain 语义。

### 6.4 done 的必要条件

【源码事实】完成并非最后一个 MAC，也不等于 result FIFO 为空。`c_drained` 还要求 RMW、epilogue lane、ACC 读、RMAX 比较等全部排空；`c_fin` 进一步要求 RMAX 完成且 TQ 写队列空，最后才置位 `done`（MXU:2571-2591、MXU:3275-3278）。

【新增设计】任何候选必须保持：

1. 所有有效输出和 RMAX 附加写已提交。
2. ACC/ASCALE 的旧值读和校正因子已消费。
3. result FIFO、drain、RMW 和 TQ 写队列排空。
4. 无旧命令返回或写在新命令后泄漏。
5. `done` 后 SEQ/PS 仍分别执行既有 WR_IDLE 和可见性检查，不能把 MXU done 当作整步 DDR 可读。

### 6.5 两个执行/停顿示例

**示例 A：码和尺度到齐，正常完成**

```text
事件       start   A/B 返回   row_in+go+RF   pop   result FIFO   drain/RMAX   done
           |          |            |          |         |            |          |
命令 C0 -->|          |            |          |         |            |          |
码/尺度 -->|---------->|            |          |         |            |          |
结果       |          |            |          |-------->|            |          |
写回       |          |            |          |         |------------>|          |
完成       |          |            |          |         |            |---------->|
```

具体返回和完成拍数由 DDR、命令形状和实现决定，不使用固定拍数宣称时序。

**示例 B：有 chunk 但缺尺度或 RF 信用，不能 pop**

```text
more=1，f_count>0
缺尺度：s_av=0，或 row_in=0，或 RF credit 不足
=> pop=0，computing=0，pf_block=1，pf_starve=0
=> 保持 FIFO 条目、ACT 状态和命令头；不得部分输出或 done
```

若 `f_count=0` 且 `more=1`，则 `pf_starve=1`；两种状态必须分开统计。

<a id="s7"></a>
## 7. 优化设计与研究内容

### 7.1 候选架构矩阵

| 候选 | 内容 | 潜在收益 | 主要代价/风险 | 决策 |
|---|---|---|---|---|
| A：兼容复用 | 当前 systolic、MCOLS=4、现有 FIFO；编译调度、M=2/4、合法 PAIR、stride 优化 | 无新阵列即可降低权重流和写回冲突 | 多行容量、PAIR 数值和实际 DDR 计数不达标 | **当前首先开展** |
| B：供数/写回协同 | 当前/下一 tile 双缓冲、信用优化、结果 FIFO 和 drain 调度、条件性 drain→QUANT | 减少缺数和写回停顿，保持现有阵列 | BRAM、控制、跨单元回压和验证 | **P0/P1 后择优** |
| C：架构重构 | DSP 打包、MCOLS=8、WG>1、PL DDR 双源 | 计算受限后提高阵列或系统上限 | ACT/TMEM 宽度、布线、数值、MIG 和系统复杂度 | **当前暂缓** |

IMPL=2 已是当前源码基础，不列为新的备选实现。任何“切换 systolic”工作应改为“在现有 systolic 上优化 FIFO、命令重叠或 drain”。

### 7.2 供数优化

1. **A/B 配对和信用**：先减少尺度迟到、错误预约和无效占用；码和尺度分账。
2. **当前 MM 内预取**：按真实返回长尾选择在途数和 FIFO 深度，先不跨下一条 MM。
3. **双缓冲**：比较浅 FIFO、行级缓冲和完整 tile 双缓冲；记录 BRAM 和切换功耗。
4. **长 burst 单列**：改变事务粒度须重审双 HP 条带、4 KiB、返回归属和错误恢复，不能由 FIFO 深化推导（S2:833-843）。
5. **跨 MM 预取**：只有当前 MM 内仍无法隐藏等待时，才定义描述符、WAITC、epoch 和旧返回隔离。

FP4 双页示例的 70,144 B、16 块 BRAM36 仅为容量下界，物理示例为 24/32 块，必须重新映射（ANALYSIS:195-204）。

### 7.3 drain 与旁路优化

- 优先调整 `ors`、临时区生命周期和 RMAX/ACC 布局。
- 按实际 RF 水位调整结果 FIFO，不将 FIFO 水位下降本身当收益。
- 研究 drain→QUANT 时，要求临时值没有其他 FP32 消费者，标签携带行/块/尺度，慢 QUANT 下不丢结果。
- 若保留原 TMEM 写语义，旁路只省读；若省略写回，需另定 ISA/能力位和 WAITC，并保留旧 lowering。
- 其他模型的 quantize-on-drain 结果只作研究方向，不作为 LFM3 收益证据（TMEM_DOC:615-660）。

### 7.4 DSP 打包与流水

【源码事实】现有 DSP PE 使用 `USE_SIMD="ONE48"`，PK 模式可计算 `act×(wlo+whi×2^16)`，并由首 PE 加 `2^15` 供后续分段解包（DSP:1-62）。【新增设计】研究时必须验证：

- FP4 ±12 的符号扩展和低段偏置；每 16 元素组解包。
- 两个输出行分别做组尺度、48 位累加和 FP32 尾处理。
- 不以 Python 整数公式代替 DSP 原语、ACT/TMEM 带宽和布线评估。
- 区分提高吞吐与等吞吐节省 DSP；Decode 供数主导时不优先。

候选流水切分仅限权重解码/组尺度、FP32 epilogue、drain 地址和写队列。插拍需同步传递行、块、尺度、RMAX/ACC 状态和 valid/credit；没有当前 LFM3 时序报告前不指定关键路径。

### 7.5 MCOLS、WG 与 PL DDR

- 当前 `otpu_mxu` 仅允许 WG=1 或 `WG=MCOLS=8`（MXU:279-281）；WG>1 时 A 口 AB=128，slice 另要求 `WG=NCH、D=CB`（MXU:284-285、SLICE:287-291）。因此当前代码中的合法 grouped 组合实际为 `WG=MCOLS=NCH=8、D=CB=AB=128、P=1024 B`。
- HSA 目标 `MCOLS=4、D=128、CB=64`，不能通过简单开关启用 WG>1；MCOLS=8 还需重审 ACT 宽度、结果 FIFO 和 drain。
- PL DDR 当前无 MIG，属于系统级新控制器、装载和双源合流项目，不得计入 MXU 局部优化的既定收益（S2:833-843）。

### 7.6 算法—MXU 协同

| 方向 | 实验 | MXU 侧采用条件 |
|---|---|---|
| 逐矩阵 W4F | 单矩阵替换→整网组合，敏感矩阵恢复 W8 | 质量通过且实际权重读量/整层时间下降 |
| FFN 块剪枝 | 7,680→6,912→6,144，保持 Gate/Up/Down 通道对应 | 真正减少完整块、循环和读量，而非尾块填充抵消 |
| LM Head 权重 | 全词表 W4F 或分段 W8/W4F | 128,000 行无遗漏/重复，质量和实际读量合格 |
| LM Head 输出 | 全量 logits、块 Top-1＋PS 归并、设备贪心 | 全局 ID 一致且回传下降；不得误算为权重下降 |

FFN 与 LM Head 合计占现有混合精度单步逻辑 DDR 读取量的 82.7%，应优先于非热点微架构改造（ALG:15-20）。

<a id="s8"></a>
## 8. 性能模型与观测口径

### 8.1 流量、Roofline 与时间下界

对每条 MM：

```text
MAC = M×N×K
G_compute = ceil(M/MCOLS)
G_DRAM = 实际权重行流读次数（不能由 G_compute 推定）

B_DDR = G_DRAM×(B_code+B_scale+B_align+B_replay)
        + B_KV + B_state + B_out
B_TMEM,write = 4MN B；RMAX 附加写、ACC/ASCALE 旧值读另计

P_peak = D×MCOLS×f_core       // 理想 MAC/s，不是实测
P_eff = 实测有效 MAC/s
I = MAC/B_DDR
I_ridge = P_eff/β_eff
```

- `I<I_ridge`：偏向供数受限，先优化 FIFO/DDR。
- `I>I_ridge`：才可能偏向计算受限，再评估 PAIR/DSP/MCOLS。
- 多行降低流量后必须重新计算，瓶颈可能转向 ACT、drain 或 VPU。

可重叠部分的时间下界：

\[
T_{LB}=\max\left(\frac{B_{DDR}}{\beta_{eff}},\frac{MAC}{P_{eff}},T_{ACT},T_{drain}\right)
\]

完整预测另加未隐藏的 A/B 缺数、ACT、TMEM、SEQ 和 Host 停顿。各停顿计数须互斥，不能重复相加或重复扣减。

### 8.2 FIFO 与格式收益

FIFO 行数初估：

\[
N_{FIFO}\geq \left\lceil\frac{BW_{consume}\times L_{tail}}{B_{line}}\right\rceil
\]

双缓冲另按 `2×(Bcode+Bscale)` 计算。应以实测 P95/P99 返回间隙和物理 RAM 映射修正。

混合 FP4 纯搬运提速的必要条件：

\[
\frac{B_{FP4}}{BW_{FP4}}<\frac{B_{INT8}}{BW_{INT8}}
\quad\Rightarrow\quad
BW_{FP4}>0.6000064\times BW_{INT8}
\]

两种带宽各按本格式有效字节计算；历史 FP4 带宽数据不构成 LFM3 保证（AUDIT:63-74）。

频率变化后的加速比：

\[
G=\frac{C_{old}}{C_{new}}\times\frac{f_{new}}{f_{old}}
\]

### 8.3 计数器与停顿分类

| 类别 | 至少记录 | 注意事项 |
|---|---|---|
| DDR | A/B 请求、返回、码/尺度有效 B、总线 beat、首返回、响应间隙 | 有效字节、总线字节和 HP beat 分列 |
| FIFO | `pf_level/pf_starve/pf_block`、A tag、行就绪、槽位复用 | 水位变化本身不是性能收益 |
| ACT | `act_ren/pop`、ACT 未发布、DUP/PAIR、活块和在途读者 | 逻辑活块不等于物理可缩容量 |
| 计算 | `computing`、有效 MAC、空泡、G_compute | `MXU_MAC` 不直接等于所有有效乘积 |
| drain | result FIFO、drain_go、t_gnt/t_lost、RMW、RMAX、TQ 队列 | 区分普通写、ACC 读和 RMAX 附加写 |
| 控制 | start/go/urel、rdy/done、pn、格式不兼容停顿 | 不把 start 当消费、done 当 DDR 可读 |
| 系统 | TMEM deny/replay、DMA/QST、Host、整层/整网时间、J/token | 端到端采用判据，不用局部周期替代 |

`DRAM_WAIT≈0` 仍可能缺数；`MXU_STARVE` 不含计算/drain。可辅以 `MXU_BUSY−MXU_MAC−MXU_STARVE` 估算操作数、TMEM 和 drain 时间，但须按实际 MXU_IMPL 校准（OBS:99-121）。`pf_block/mb` 只表示“有 chunk 但未 pop”，可能来自尺度未到、整行未齐、RF 满或特殊 pacing，不能单独归因于 TMEM；原型观测需补充尺度等待、partial-row、RF-full、TQ-full 等分项。

调用 `compiler.slow_drains()` 时必须显式传实际 E；其默认 `lanes=cfg.MCOLS` 可能高估 drain 能力，不能代替当前 `EL/NL` 和 ors 的检查（COMP:2913-2945）。

<a id="s9"></a>
## 9. 功能模型、验证与准入

### 9.1 独立功能模型与 Golden Trace

【新增设计】独立模型至少分为两层：

1. **数值 Golden**：独立解析命令、量化码/尺度，逐组计算整数和、48 位 acc、FP32 epilogue、ACC/ASCALE/RMAX。
2. **事务 Golden**：按 start/go、A/B 返回、FIFO 信用、ACT、drain 和 TQ 事件推进，不调用 DUT 内部结果生成期望。

Trace 字段：`build/config、PC、cmd、M/N/KB/k0/WF/PAIR、G_compute/G_DRAM、A/B tag、FIFO 水位、pop、RF、ACT、drain、t_lost、done`。失配报告首个 `PC、row、K 块、输出列、地址、期望、实际`。

功能 ISA 与性能模型分离；`isasim.Machine.run()` 的步数不是 FPGA 周期（ISASIM:1349-1369）。`Config` 未表达 MXU FIFO_DEPTH，功能 ISA 不能独立证明 replay 行的 `chunks≤DEPTH`；浅 FIFO/长 K 必须另做 RTL 容量检查。大量合法性 `$fatal` 位于 `ifndef SYNTHESIS`，综合硬件不能依赖其拦截非法程序，编译器、ISA 和主机必须在 LOAD/RUN 前拒绝（MXU:302-347）。

### 9.2 验证矩阵

| 类别 | 覆盖 | 通过条件 |
|---|---|---|
| 基本形状 | `N=768,K=2048`、`N=2048,K=768`、`N=8192/5120,K=2048`，M=1/2/4 | 同格式逐输出 word 一致，尺度与行对应正确 |
| 多行/重放 | M>4、尾组、整行 FIFO 边界、G_compute 与 G_DRAM 分离 | FIFO 不重读 DDR 的计数符合实现；无串槽/提前释放 |
| PAIR | M=1/2、偶/奇 KB、k0、DUP、尺度对齐、非法 M=4 | 合法结果与参考一致，非法在副作用前拒绝 |
| epilogue | RSC、UNIT、ACC、ASCALE、RMAX 及其组合 | 旧值、校正因子、最大值和写地址正确，done 不提前 |
| FIFO/供数 | A/B 独立延迟、尺度迟到、槽位满、行首未齐、旧返回 | 不溢出、不串槽、行中不停顿、旧返回隔离 |
| drain/RF | ors 多值、RF 信用、TMEM deny/replay、ACC 读阻塞 | 无重复/遗漏写，run 与公式一致，队列最终排空 |
| 复位/取消 | 预取未返回、计算中、drain/RMAX 中、TQ 队列非空 | 无旧写/旧完成进入新任务，重跑可复现 |
| 整网 | 三类层、24 层、连续 Decode、Prefill、必要时的多行 Verify | 输出和有效状态一致，端到端指标单独报告 |

现有 `test_pair.py`、`test_mx.py`、`test_observability.py`、`test_compiler.py` 和 `rtl/exp/mx_mxu` 可复用为入口，但不等于 LFM3 已验收（TESTP:1-128、TESTM:202-240、TESTO:289-299、TESTC:31-52）。

### 9.3 关键断言

1. 预约槽位数不超过 DEPTH，A/B 返回只写其 tag 对应条目。
2. 行首未满足 row_in/RF/go 时无 pop；开始后的同一行不得中途停顿。
3. replay 条目在最后行组前不得释放；`f_rd/s_rd` 与行内块索引一致。
4. PAIR 只用于合法 4-bit/M/k0，奇数尾不累加无效半块。
5. ACC/ASCALE 读不得越过旧写；RMAX 每列每周期至多更新一次。
6. TQ 写队列不溢出，lost 后不得重复消费；`done` 前所有结果和写队列排空。
7. 格式不兼容命令不得提前 pn；reset/abort 后无旧返回或写污染新任务。

### 9.4 Go/No-Go 与回退

**功能 no-go**

- 同格式、同舍入顺序的输出或有效状态不一致。
- 非法 PAIR、FIFO 串槽/溢出、提前释放、重复写或旧返回污染。
- 多行超 ACT/TMEM/IMEM/DDR，或实际 DDR 读量与模型不符且无法解释。
- `done` 早于结果/RMAX/写队列排空。

**性能采用建议**

- 同精度、同输出轨迹下，建议以端到端 P50 改善约 10% 且超过重复测量波动作为初步筛选线；P95 和能量门槛先冻结。
- 多行必须实测权重读量下降；FIFO 水位、局部 MAC 或逻辑字节改善但整层/整网不改善时不采用。
- 回退顺序：`M=4→M=2→M=1`；候选 FIFO→当前需求读取；旁路→普通 TMEM；激进架构→`WG=1、MCOLS=4`。

PPA 按同一构建分别报告固定频率周期和各实现实际频率下的时间，检查 setup、hold、脉宽、未约束路径和持续稳定性（ANALYSIS:400-415）。

<a id="s10"></a>
## 10. 待冻结项与默认回退

| 编号 | 待冻结决策 | 当前建议 | 默认回退 |
|---|---|---|---|
| T1 | 实际 MXU_IMPL、D/MCOLS/ROWS/CL/E/TQ/DEPTH/RF | 读 CFG_UARCH/CAPS 和实际构建 | 不根据模块或其他板卡默认值推断 |
| T2 | W4F/PAIR 数值基线 | M=2 独立验证；M=4 普通 W4F | W8 或普通 W4F、单行 |
| T3 | FIFO 槽位、深度、预取距离和 BRAM 预算 | 先当前 MM，按返回长尾定 | 当前需求读取和原 FIFO |
| T4 | M=2/4 程序、ACT/TMEM/IMEM 峰值 | 全量试编和 WAITC 扫描 | 降 M 或缩小 tile |
| T5 | 结果 FIFO、RF_STYLE 和命令重叠范围 | 保留格式兼容限制 | 不重叠或恢复原 RF |
| T6 | drain stride、RMAX/ACC 布局 | 先编译器优化 | 原 TMEM drain |
| T7 | drain→QUANT 的数据所有权和原写语义 | 先保留 TMEM 写，验证只读节省 | 普通 TMEM→QUANT |
| T8 | 流水切分和目标频率 | 由实际时序报告决定 | 原流水和时钟约束 |
| T9 | DSP 打包、MCOLS=8、WG>1 | 计算饱和后分别立项 | `WG=1、MCOLS=4` |
| T10 | PL DDR 和双源供数 | MIG/合流证据先于 MXU 改造 | PS DDR 双 HP |
| T11 | 性能/P95/能量和稳定性门槛 | 约 10% P50 建议线，其余预冻结 | 未达门槛不启用候选 |

<a id="config"></a>
## 11. 宏定义与参数设计

**调度边界**　B 可以独立设置 `ISSUE_MODE`。0 逐条提交，1 由记分牌、2 由 WAITC 检查依赖。三档均保留 start/go 分离，按序释放最老待放行命令。并发时须另测 ACT 覆盖、ACC 旧值读取与末笔 drain 的可见性。切换模式不改变 MXU_QD、FIFO_DEPTH、阵列或权重格式。

**§10 的 T1–T11 由本章给出试验起点。** 固定版 `MXU_IMPL=2` 是已有脉动阵列。优先在这一实现上调供数、行复用和写回。`WG` 改变通道组织，`PAIR` 改变单条 MM 的块消费，DSP 打包改变乘法映射，三者分别记录。

**配置入口**　见[架构 §8](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#config)。拟用 `HSA_MXU_VARIANT` 静态选择 0 原核、1 裁剪核、2 试验核。宏只按 §8.2 隔离环境和观测逻辑。下列“拟”项均为待实现设计，扫描值不代表已经通过验证。

### 11.1 参数传递与派生约束

| [slice](../../third_party/opentpu/rtl/top/otpu_slice.sv) L713–719 → [MXU](../../third_party/opentpu/rtl/mxu/otpu_mxu.sv) | 类型及试验值 | 传递与静态检查 |
|---|---|---|
| `MXU_IMPL/D/MCOLS/ACT_ROWS` → `IMPL/D/MCOLS/ROWS` | 上游 2/128/4/16 | 固定版仅支持 2。MCOLS≤ROWS≤255。集成 ACT RAM 后 ROWS 还须整除分组，即 ROWS mod MCOLS=0。`ULANES/LANES` → `LANES/TLANES` 为 8/8，TLANES≥LANES。AW→DAW |
| `MXU_CL/MXU_E` → `CL/E` | 上游 16/0，历史壳 E=4 另列 | CLS=min(CL,D/8)，D 为 16 的倍数，CLS 正且整除 D/8，CPG=(D/8)/CLS 取 1 或 2。E=0 自动取 max(1,MCOLS/2)，正值限幅至 MCOLS。EL=NL≤LANES。两组分别为 2 和 4 路 |
| `FIFO_DEPTH/MXU_QD` → `DEPTH/QD` | 上游目标 1024/2，叶默认 16/2 | 每槽按物理 chunk。常规 W8 每行 KB，四位 ceil(KB/2)，M>MCOLS 时整行须能重放。QD=2…7，IQ 默认 0，不能把队列容量直接计成并行度 |
| `MXU_RF_ROWS/MXU_RF_STYLE/MXU_FIFO_STYLE` | 上游 0/block/block | LROW=CLS+MCOLS+5=25。RF_ROWS=0 时 LROW+7≤32 选 32 否则 64，自定须为≥16 的 2 次幂。RF 存结果，不能借作权重槽 |
| `TMEM_IMPL/TMEM_RPL` → `MXU_TQ` → `TQ` | 派生 1 | 两项分别为 3 和 1 时成立。写队列、累加旧值读重放和最后提交按 §6 单独核对，禁止孤立改 TQ |
| `WG/NCH/CB` → `WG/AB` | 上游 1/2/64 B → 1/32 B | 固定版分组仅允许 WG=MCOLS=NCH=8、D=CB=AB=128 B、CPG=1。P=1024 B，禁 PAIR。M>1 分组重放按 KB 校验 DEPTH |
| `MXU_AASK/MXU_BRAW/MXU_WASK` | 上游 1/1/1 | 分别约束分组 ACT 读、原始尺度路径和特定权重 RAM 读。WG=1 不因此自动获得链级复用 |
| `MXU_PUMP/KT/MXU_SPL` | 上游 0/0/0 | 保留给分组路线。泵送须 WG>1、D=128、CL≥16、BRAW 和合规快时钟。KT 尾布局、SPL 合项需新程序与权重对照 |

`SYNTHESIS` 仅按源文件隔离仿真和器件路径。PE 的 `PK` 在 MXU L1811 由 `WG>1` 派生。若试验 WG=1 下的共享激活打包，必须另做成对供权、分段解包及各自尺度处理，不能强接原 PK。

### 11.2 优化选项及联动

| 对应方向 | 配置项与取值（首项为起点） | 生效条件、改动边界与代价 |
|---|---|---|
| §7.1–2 供数 | 上游 FIFO_DEPTH 1024/512/256/128，拟 `WEIGHT_BUF={fifo,row,tile2}` | A/B 到齐才可消费。复用 DMA 的 PREFETCH_SLOTS、AHEAD_CHUNKS 和 PF_ROWS，避免对同一页重复预算。下一 MM 未获 release 不提交结果 |
| §7.3 写回 | 上游 MXU_E 0/2/4、MXU_RF_ROWS 0/16/32/64。拟编译 `DRAIN_LAYOUT={original,compact,bank_aware}` | E=0 和 2 在 MCOLS=4 等效。先调 ors、ACC/RMAX 分配，再扫信用。`Q_SOURCE=mxu` 时保留可见写，后继 QUANT 慢停须锁住标签 |
| §7.4 打包 | 拟 `DSP_PACK={off,shared_a,shared_w}`、`MX_CUT={none,decode,scale,epi,drain}` | off 保留当前 PE。共享激活先测 FP4 ±12、16 位间距、低段偏置和 16 项解包，共享权重只测多行。插拍同时延迟行号、尺度、掩码与信用 |
| §7.5 扩阵 | 上游 MCOLS 4/8，WG 1/8，拟 MEM_ROUTE 沿用 DMA | 先保持 WG=1 单改列数，复核 ACT、RF、TMEM。分组或独立 DDR 另建系统配置，不进入当前双 HP 增量测试 |
| §5、§7.6 精度与行数 | 拟编译 `WEIGHT_MODE={W8,mixed}`、`PAIR_POLICY={off,legal}`、`PREFILL_M={1,2,4}` | WF 逐矩阵编码。PAIR 只发给合法四位命令，WG=1、k0 偶、ACT 具备成对行、尺度基址和行距 8 B 对齐且 2M≤MCOLS。M=4 在四列上退普通 W4F。A8 不随权重降位 |
| §7.6 模型协同 | 拟 `FFN_WIDTH={7680,6912,6144}`、`HEAD_MODE={full,block_top1,greedy}` | 剪枝重建对应 Gate/Up/Down 与精度基准。分段词表逐行覆盖 128000 个 ID，输出减少不代表权重读取下降 |

### 11.3 最小配置回归

| 试验 | 仅改变的配置 | 观测、准入与回退 |
|---|---|---|
| M0 确认起点 | 同一 MM 单改 MXU_E=0/4 | 对照历史配置和 §2.3 推导，读展开值、RF 水位、有效 drain 与写回停顿。未证明收益保留父配置 |
| M1 复用 | 2048→6144，M=1/2/4，按格式扫 PAIR | 比 A/B 请求、物理 chunk、ACT 地址、结果位及尾块。非法 M=4 PAIR 在发射前拒绝。失败退单行普通模式 |
| M2 供数或计算 | 先只缩 FIFO，再独立开打包 | 强制尺度晚到和 TQ 长停，核最后一次写与 done。等待主导时优先供数。仅在等吞吐省资源或整层实际提速且时序通过时保留打包 |

---

## 参考文件与源码位置

| 代号 | 文件 |
|---|---|
| S2 | [LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md) |
| ANALYSIS | [LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md](LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md) |
| AUDIT | [LFM3-Omni-2B_ZCU102架构与优化方案评审.md](LFM3-Omni-2B_ZCU102架构与优化方案评审.md) |
| ALG | [HSA-Omni-ACC-v1_算法调优与研究方向.md](HSA-Omni-ACC-v1_算法调优与研究方向.md) |
| MXU | [otpu_mxu.sv](../../third_party/opentpu/rtl/mxu/otpu_mxu.sv) |
| SLICE | [otpu_slice.sv](../../third_party/opentpu/rtl/top/otpu_slice.sv) |
| PKG | [otpu_pkg.sv](../../third_party/opentpu/rtl/top/otpu_pkg.sv) |
| DSP | [otpu_tech_dsp.sv](../../third_party/opentpu/rtl/tech/xilinxus/otpu_tech_dsp.sv) |
| ISASIM | [isasim.py](../../third_party/opentpu/opentpu/isasim.py) |
| OBS | [observability.md](../../third_party/opentpu/docs/observability.md) |
| TMEM_DOC | [tmem_nocopy.md](../../third_party/opentpu/docs/tmem_nocopy.md) |
| TESTP | [test_pair.py](../../third_party/opentpu/tests/test_pair.py) |
| TESTM | [test_mx.py](../../third_party/opentpu/tests/test_mx.py) |
| TESTO | [test_observability.py](../../third_party/opentpu/tests/test_observability.py) |
| TESTC | [test_compiler.py](../../third_party/opentpu/tests/test_compiler.py) |

**本稿为可评审设计讨论稿，需对 §10 的实质选择逐项确认后才能成为实现冻结版。**

## B 首轮接口冻结（2026-12-29 Profile B-v2 修订）

> 建议统一采用 **Profile B-v2（64K TMEM / 64K IMEM / 双 HP）**，以 **`ISSUE_MODE=0` + W8** 作首次功能联调，园区演示切 **`ISSUE_MODE=1/2` + `mixed-attn` FP4 + `R=4` 多行 Prefill + 选择性子词表 LM Head（70/512 行）**。

以[公共接口冻结 P0](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract)与[园区演示四端对齐 Spec](HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)为准。以下约束优先于上游对照和候选方案：

- **2026-12-29 园区演示对齐与 PR #22 衔接**：保持 `D=128, MCOLS=4, WG=1, ACT_ROWS=16, TMEM_WORDS=65536, HP_COUNT=2`。PR #22 已在 `main` 合入 W8 计算阵列 R1–R8（详见下文 §12 与[第二轮评估](HSA-Omni-ACC-v1_MXU计算阵列优化与PPA评估.md)，R8 较 R3 周期降 84.40%）；园区演示强依赖 **W4F（`MM.WF=2`，支撑 PR #18 选定的 `mixed-attn` / `sensitivity-mixed`）** 与 **多行 Prefill（`M=2/4`）**，LM Head 直接通过现有 `MM → ST` 计算 70 行（补齐对齐）或 512 行紧凑词表，无需新指令。
- **FRZ-003/004/005/006/009**：先 start 后单拍 go。仅无冲突静态权重可提前请求，码与尺度独立预留槽并按块配对。ACT 有效读、动态 KV、ACC 和写回等 go。`mx_lost` 冻结读标签直至恢复，末笔 drain、RMAX 及写队列全部提交后 done。优先以 `VARIANT=0` 接入上游 W8+W4F 完整 MXU 尽快上板打通园区闭环，再于已合入的自研 `VARIANT=1/2` 阵列上补齐 W4F 解码与多行回归。用推迟 go、先码后尺度和反序到达验证。

<a id="mxu-w8-status"></a>
## 12. W8 首轮实现与验证边界（2026-12-26）

[RTL 开发入口](../../rtl/mxu/README.md) · [回归、资源与时序](../../tests/mxu/README.md) · [官方乘法 IP](../../rtl/mxu/ip/README.md)

首轮采用 B、ISSUE_MODE=0、D=128、WG=1、MCOLS=4。独立例化 `hsa_mxu` 时选择 `PROFILE=2, HSA_SCAFFOLD=0`。公共信号没有变化。§2、§11 中上游脉动阵列的深度和并行度用于 R0 对照，不能当作当前实现的展开值。

| 功能 | 当前实现与验收要求 |
|---|---|
| 命令与可见性 | start 后等待 go，暂不提前发静态请求。TQ=1 时读成功只看 !mx_lost，写按 G3 授权，读丢失期间保持标签。末次提交含 RMAX 的下一拍才 done。错误与 done 同拍。前端复位必须隔离旧响应 |
| 供数 | 每次为一个输出列先保留整行空间。A 请求 Sw 和 dw 覆盖的 32 B 行，B 每块 128 B。有效码槽 128 个，M>4 分组复用。还没有跨行预取 |
| 数值 | 4 列×16 个带符号 8 位乘法，48 位累加，沿用 FP32 舍入顺序。支持普通 W8、UNIT、ACC、ASCALE 和 RMAX、RSC 的合法组合。ASCALE 依赖 UNIT+ACC。ASCALE/RMAX 限 M≤4。拒绝非 W8、PAIR、KT、SPL、多行输出重叠等不支持组合 |
| 选择 | R1 为 VARIANT=1。R2 使用同一控制配合宏 `HSA_MXU_USE_VIVADO_IP` 选择真实 mult_gen 12.0。R3 为 VARIANT=2，前移下一 K 块读取，避免非末块等待。关闭 IP 需取消宏定义，禁用算法优化则回到 1 |
| 证据 | 14 条 p16 真实 MM 全列与 3 个合成小样在 R0/R1/R3 通过。14 条非加权累计 R3 比 R1 节省 33.7% 周期，仍为 R0 的 12.78 倍。XSim 真 IP 覆盖 3 合成和 12 条裁列样例。实际模型输入来自 64K ISA，模块测试重映射地址 |
| 签核条件 | 三套 100 MHz OOC 布线内部最差保持为正，但边界 WHS 均为 −0.078 ns。接真实 TMEM、ACT、前端和时钟后复验。2 GiB 逻辑上限未解决 Shell 实际窗口与 B 版 32K 整网分配问题。未做整网 RTL 或上板 |

进入下一轮时以 R1 和 R0 同时对照。先解决单行分时点积利用率，随后测双缓冲供数，再拆分后处理与写回。每次只改变一项，并保留同一批 W8 输入、地址记分板和同约束实现报告。发行前仍需按 §9 完成集成回归。


## 附录 · 第二轮 W8 计算阵列实现约束（2026-12-26）

首轮记录的“尚未跨行预取”适用于 R1～R3。第二轮扩展 [hsa_mxu](../../rtl/mxu/hsa_mxu.sv) 实例参数，保持 B、ISSUE_MODE=0、W8、WG=1。仅单条命令内部并行。所有参数均为综合期整数，空壳默认值、外部端口、指令格式和权重文件不变。实现选择、消融与失败记录见[第二轮评估](HSA-Omni-ACC-v1_MXU计算阵列优化与PPA评估.md)。

| 参数与默认 | 合法选择与作用 | 必须保持的行为 |
|---|---|---|
| `K_PAR=16` | 每物理列 16/32/64/128 个 W8 乘法，切片数 K_PAR/16 | 每 16 项使用对应 da 和 dw。部分和按模 2⁴⁸ 相加，只在最终和上做原有 FP32 转换 |
| `FOLD_M1=0` | 1 时要求 K_PAR≤32。仅 M=1 使用 4 列分 K | ACT 只请求行 0，K 段不得重复。M>1 仍按四行分组，屏蔽末组无效行 |
| `FAST_K=0` | 1 要求 VARIANT=2。首拍直取，末拍发下一读 | ACT 与权重同拍返回，da、dw、首末标记同拍使用。接口变延迟时关闭 |
| `STREAM_ROWS=0` | 1 时单行末次点积采样后可准备下一输出列 | 保存当前 Sw，M>1 在末组前禁用。无下一列时不越界发请求 |
| `EPI_OVERLAP=0` | 1 要求 STREAM_ROWS=1。仅单行且无 RMAX | 锁住旧列的地址与尺度。可与下一点积并行。仅一次有效写，拒写不换槽，末写授权后才能 done |
| `ROW_PINGPONG=0` | 1 要求 STREAM_ROWS=1。单行两槽异步进度，同一时钟 | 首读后预填另一槽。A/B 按源有序且全部响应后，才发布槽号和尺度地址低位。复位时与访存前端同时作废旧请求 |

**集成门槛。** R8 取 32、其余五项取 1。R8L 仅改为 16。先检查延迟契约、授权重放、复位清空和 ACC 旧值，随后接真实 TMEM、ACT 与 A/B。比较同样例下的占用、周期与物理读字节。确认所有建立和保持检查通过后再变更默认配置。两槽是 MXU 内部缓存，禁止同时将它解释为外部带标签预取、跨指令多在途或任意 M 的重叠。
