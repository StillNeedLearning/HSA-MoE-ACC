# MXU 开发入口 · HSA-Omni-ACC-v1

适用于 **B、ISSUE_MODE=0、W8、WG=1**。本目录已经有可独立运行的矩阵单元。系统顶层仍默认选择框架，其他计算单元由各模块负责人独立接入。不要用全局关闭空壳的方式启动系统。

- [MXU 模块 Spec](../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_MXU模块设计Spec.md) 定义设计目标。[架构 v2 P0 合同](../../docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract) 定义公共协议。
- [验证入口与结果](../../tests/mxu/README.md) 包括真实 W8 指令回放、回压、时序、失败项及对照命令。[Vivado IP](ip/README.md) 给出生成与仿真步骤。
- 开发基线为 HSA 提交 `845af228f8fac0b84465b2ef173ba4cef95f693b`。导入的 [OpenTPU](../../third_party/opentpu/) 文件树与 `d84db55712aba0d40811d7762cb052f05d55b7e5` 一致。沿用 [otpu_fp](../../third_party/opentpu/rtl/vpu/otpu_fp.sv) 浮点函数，保持上游目录只读。

## 选择一条路径

| 代号 | 模块选择 | 乘法器 | 用途 |
|---|---|---|---|
| 框架 | `HSA_SCAFFOLD=1` | 不例化 | 只展开公共接口，禁止应答 |
| R0 | [独立对照脚本](../../tests/mxu/reference/run_r0.py) | OpenTPU generic | 上游脉动阵列参照。正式 wrapper 的 VARIANT=0 仍拒绝非框架构建 |
| R1 | `PROFILE=2, HSA_SCAFFOLD=0, VARIANT=1` | SV 有符号乘法 | 功能联调基线，逐 K 块排空 |
| R2 | R1 加 `HSA_MXU_USE_VIVADO_IP` | mult_gen 12.0 | 与 R1 同一发射顺序，改变乘法器资源映射 |
| R3 | R1 改 `VARIANT=2` | 默认 SV，也可选 IP | K 块间提前取数，保留最后一个块的完成屏障 |

`VARIANT` 默认继承 `C.HSA_MXU_VARIANT`。局部覆盖只用于单模块对照。系统通过统一配置传入，端口不变。关闭 IP 要取消宏定义，定义成 0 仍会启用。宏只切换 8×8 整数乘法。`SYNTHESIS` 只隔离仿真断言。文件列表见 [hsa_mxu.f](../filelists/hsa_mxu.f)。

## 第二轮 · W8 点积并行与列间重叠

[周期、资源、时序和功耗对照](../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_MXU计算阵列优化与PPA评估.md)。保留 R1/R3 的默认行为。R8 与 R8L 为模块级实验，使用同一指令、外部端口和时钟。将下表参数在 `hsa_mxu` 实例上显式传入，`PROFILE=2、HSA_SCAFFOLD=0、VARIANT=2`。不改变全局配置。

| 组合 | K_PAR | FOLD_M1 | FAST_K | STREAM_ROWS | EPI_OVERLAP | ROW_PINGPONG |
|---|---:|---:|---:|---:|---:|---:|
| R3 | 16 | 0 | 0 | 0 | 0 | 0 |
| R4 | 32 | 0 | 0 | 0 | 0 | 0 |
| R5 / R6 | 16 / 32 | 1 | 1 | 1 | 0 | 0 |
| R7L / R7 | 16 / 32 | 1 | 1 | 1 | 1 | 0 |
| R8L / R8 | 16 / 32 | 1 | 1 | 1 | 1 | 1 |

- **点积**。每物理列有 `K_PAR/16` 个 [dot16](hsa_mxu_dot16.sv)。单行时将 K 维分给四列，多行时仍由四列处理四行。整数域完成末级归并，保持 FP32 缩放顺序。
- **供数**。`FAST_K` 在当前块末拍发下一读，要求 ACT 和权重 RAM 都在下一拍返回。单行最早可在发射完当前列后复用同一槽。双槽提前到当前列首块读时填另一槽。A/B 都到齐才读。多行始终保留权重，直到所有行组都已使用。
- **输出**。单行且无 RMAX 时，后台结果槽从 SCALE 占用至 TMEM 写授权。拒写时保持数据和地址。下一列可计算，不能越过 SELECT_ROW 读取旧值或覆盖输出槽。复位同时清控制有效位和前端旧响应。
- **选择**。先用 R8 对照真实供数，再决定是否缩到 R8L。要试 DSP 乘法，独立开启 `HSA_MXU_USE_VIVADO_IP`。快读、双槽及重叠与外部预取协议无关，`PREFETCH_SLOTS` 仍为 0。

## 开发边界

| 文件 | 输入和输出 | 后续改动的验证重点 |
|---|---|---|
| [hsa_mxu.sv](hsa_mxu.sv) | 冻结的 SEQ、ACT、A/B、TMEM、perf 接口 | 框架与功能选择、参数拒绝、预取和直通端口保持无效 |
| [hsa_mxu_w8.sv](hsa_mxu_w8.sv) | 解码后 cmd、go → ACT 读、旧值读、结果提交和退休 | 只接收一个任务，顺序错误断言，异常命令不产生外部访问 |
| [hsa_mxu_weight_row.sv](hsa_mxu_weight_row.sv) | 码基址和尺度基址 → 每块 1024 位 W8、Sw、dw | 独立请求与按序返回，错峰响应、跨尺度行、重复用行 |
| [hsa_mxu_dot16.sv](hsa_mxu_dot16.sv) | 16 对 A8/W8 与 da、dw → 48 位部分和 | 同时四列，每列每拍 16 项，首组覆盖旧累加，末组标签与结果对齐 |
| [hsa_mxu_epilogue.sv](hsa_mxu_epilogue.sv) | 累加值、Sw、Sa、old、alpha → FP32 输出 | 共享单笔流水，保持控制与输入至 valid，舍入次序不变 |
| [hsa_mxu_mul_wrapper.sv](ip/hsa_mxu_mul_wrapper.sv) | Signed 8×8 → Signed 16 | 一级寄存，CE 停顿时保持。纯 SV 与真实 IP 同时序 |

### 命令和地址

`start && rdy` 锁存解码命令，后续单拍 `go` 才允许检查和访存。本实现不抢跑静态权重。配置或地址错误在退休拍给出 `ERR_CONFIG` 或 `ERR_RANGE`，不写回。符号及寻址以 [ISA 包](../pkg/hsa_isa_pkg.sv)、[cmd_t](../pkg/hsa_types_pkg.sv) 和 [上游 Slice._mm](../../third_party/opentpu/opentpu/isasim.py) 为准。

| 字段 | 本实现解释 |
|---|---|
| w1、w5 | DDR 码基址与行步长，字节，128 B 对齐。输出列 n 的第 k 块从 `w1+n*w5+128*k` 开始。A、B 总线输出均换算为 32 位字地址 |
| w2、w7 | 普通模式为 DDR 尺度基址及行步长，4 B 对齐。Sw 取首 4 B，dw 取 `4+k0+k` 处 1 B。RSC 只读 Sw，UNIT 不读尺度。ASCALE 改把 w2 当作 TMEM 字地址 |
| w3、w6 | 输出基址、`{ab[7:0],M[7:0],ors[15:0]}`。输出字地址 `w3+m*ors+n`，行最大值 `w3+M*ors+m` |
| w4 | `{k0[7:0],KB[7:0],N[15:0]}`。k0 只偏移 dw，ACT 读 ab+k。B 码基址由软件先计入偏移 |
| flags | UNIT、ACC、RMAX、ASCALE、RSC。ASCALE 依赖 UNIT 和 ACC。带 ASCALE 或 RMAX 时 M≤4。PAIR、分组、非 W8、KT、SPL 未开放 |

首版固定 D=128、MCOLS=4、LANES=ULANES=8、ACT 16×128，1≤M≤16，1≤KB≤128−ab，N>0。多行或 RMAX 要求 ors≥N。检查 TMEM 容量、32 位地址扩展及 2 GiB **逻辑上界**。真实 DDR 窗口仍由加载器和 Shell 限制。软件需验证实际分配区、尺度行长、同一行 Sa 一致、alpha 与结果布局、ACC 与外部依赖。不要将逻辑上界当作已保留的物理空间。

### 时序和数值

1. 每个输出列独占一行缓冲，先预留 KB 个码槽，再发出 A、B。`req && gnt` 才增加发出量，两路各自有序，`rvalid` 不可回压。码槽深度 `min(FIFO_DEPTH,128)`，当前 128×128 B=16 KiB，另有最多 6×32 B 尺度行。并未使用 1024 个有效块的跨行 FIFO。`pf_level` 表示当前行已接收块数，整行复用期间不逐块释放。`pf_starve` 包含填行收尾等待，`pf_blocked` 计请求未授权。
2. 每四行一组复用同一份权重。ACT 由上游保证可见性，t 发有效读，t+1 采样。先后处理 8 组，每两组共用一个 da。每组 16 个带符号乘积求和，按 `16−da−dw` 左移，负移位贡献为零，再按顺序加到 48 位有符号整数。R3 在上一块末组发射后立即读下一块，末组仅对最后一个块触发完成。累加顺序不变。
3. 后处理独占一条流水。48 位转 FP32 最近偶数舍入。令 `fp` 表示上游每次浮点操作的舍入，依次计算 `y=fp(fp(fp(sum)×Sw)×fp(Sa×2^-16))`。ACC 再加旧值，ASCALE 先单独舍入 `old×alpha`。RMAX 比较最终输出。验证范围是金模和测试向量覆盖的数值域。
4. B 版 TQ 读由 `!mx_lost` 决定成功，保持同一标签直到成功，下一拍采样。G3 写由 `mxu_gnt` 决定，未获授权时保持数据、地址及掩码。单槽串行写，最后一笔含 RMAX 提交后的下一拍 `done` 与错误码同拍。复位清控制和有效位，前端须同时隔离未完成的旧响应，已提交写不会回滚。
5. `mxu_perf` 复位清零。busy 为非 IDLE、非 RETIRE 的拍数，stall 为等待 go、填行、读未成功、写未授权各事件的并集，commits 每次实际写提交加一。仿真表格按 start 至 done 含首尾计数，不能直接将 busy 当成该值。

当前实现按 4×16 分时计算，保留接口几何，不具有上游脉动阵列的全宽吞吐。上游 MXU_IMPL、E、CL、QD 等参数只描述上游对照，不能用于推断本实现的 PE 数量和延迟。未实现 W4F、PAIR、DSP 打包、双泵、跨行预取、结果直通和板级错误恢复。
