# HSA-Omni-ACC-v1｜ZCU102 园区演示（campus-sim）四端对齐总 Spec

**冻结修订稿 · 2026-12-29 · 适用分支基线 `origin/main@35622e98`（PR #16–#20、#22 已合并，PR #21 Open）**

**机读配置唯一来源**：[configs/hsa-omni-b-campus.json](../../configs/hsa-omni-b-campus.json) · **Agent 协作红线**：[AGENTS.md](../../AGENTS.md)

> **文档效力声明**：本文档旨在统一 **PC 网页端（`campus-sim`）、编译器/打包器、模拟器/验证、FPGA 工程（RTL + Shell + 板级）** 四端的接口、容量、精度与性能目标，并正式修订原 Profile B 冻结参数（下文简称 **Profile B-v2**）。当本目录历史评审稿中的 32K TMEM、单 HP、BF16 状态或 128 上下文口径与本文冲突时，**以本文及 `架构设计Spec_v2` 的 P0 修订节为准**。

---

## 1. 对齐背景：为什么必须升级 Profile B 并统一四端

此前团队在 `docs/HSA-Omni-ACC-v1/` 形成的多份文档与主干最新 PR 之间存在四组核心错位，若不对齐将导致无法在 ZCU102 上跑出可用的 `campus-sim` 园区网页演示：

1. **硬件容量与实板带宽错位**：
   - 旧 Profile B 冻结了 **`32K TMEM` + `32K IMEM (4,096 条)` + `单 HP` + `ISSUE_MODE=0` + `W8`**。
   - 然而 `campus-sim` TB-240 实测输入中位 **445 token**、最长 **482 token**、输入+输出最长 **599 token**（预留 256 输出需 **738~1024 上下文**）。
   - 在旧 100 MHz 双 HP OpenTPU 实板对照中（PR #16，[实测报告](../zcu102-lfm3-omni-2b-isa-and-subvocab.md)），即便已使用 388-token 前缀复用 + `mixed-subvocab`（818 MiB），逐行串行 Prefill 的 `warm TTFT` 仍高达 **27.08 s**、Decode 仅 **2.083 tok/s**；若退回单 HP + W8 + 无前缀复用 + 无多行 Prefill，单次 445-token 派单延迟将恶化至 **180~300 秒**，完全不可演示。
   - 与此同时，ZCU102（`XCZU9EG`）共有 **912 个 BRAM Tile**，历史双 HP 完整版（含 64K TMEM 64 块）仅用 **322 / 912（35.3%）**，将 TMEM 扩至 64K（仅多 32 块 RAMB36）且将 IMEM 扩至 64K 字 / 8,192 条（仅多 ~38 块 RAMB36）资源极其充裕，却能彻底消除 32K 越界、4,096 条指令悬崖与多行 Prefill 阻塞。
2. **主干已合并成果需要吸纳**：
   - **PR #16（Shell + LFM3 子词表基线）**：`rtl/shell/hsa_zcu102_shell.sv`（`ID=0x48534131`）已原生参数化 `HP_COUNT∈{1,2}` 与多在途 `VARIANT=2`（4 笔在途，仿真提速 ~3.9×）；`boards/zcu102/lfm3_opentpu_baseline.py` 已在旧 OpenTPU 上跑通 1024 KV、256 滑窗、385-token/512 行子词表与 944 步真板 0-bit diff。
   - **PR #18（量化敏感性）**：[P0-1 报告](../lfm3-p0-1-quant-sensitivity.md) 证实 `all-fp4` 在低电量题 TB-021 会误派无人机，而 `mixed-attn`（注意力与门控 W8、其余 W4F，843 MB）和 `sensitivity-mixed`（24 敏感矩阵 W8，907 MB）在 12 题上均追平 BF16（10/12）。
   - **PR #19（TMEM）、PR #20（VPU）与 PR #22（MXU W8）**：`rtl/tmem/hsa_tmem_base.sv` 与 `rtl/vpu/hsa_vpu_check.sv` 已实现并全部以 `C.TMEM_WORDS` 参数化，平滑支持 64K 扩容；PR #22 已合入 W8 MXU R1–R8 并行实现（R8 较 R3 理想周期降 84.40%，下一步需补齐 W4F 支撑 `mixed-attn` 演示）。
   - **剩余缺口**：`hsa_dma.sv` 仍缺 `FRZ-001` `wr_idle_i`；`SEQ/DMA` 与 `QUANT/ACT`（PR #21 审阅中）在 `main` 上仍为空壳；`host/inference_backend.py` 的 `ZCU102HttpBackend` 尚未接入 `campus-sim` 的 `fixed-gbnf` 扩展。

---

## 2. 八项冻结对齐决议（D1–D8）

| 编号 | 对齐主题 | 冻结规范（Profile B-v2 · 2026-12-29） | 变更影响范围 |
|---|---|---|---|
| **D1** | FPGA 硬件基线 | Profile B 升级为 **`TMEM_WORDS=65536`（256 KiB）+ `HP_COUNT=2`（双 128-bit HP，280 MHz 目标起步）**；保留 `S=1, D=128, MCOLS=4, LANES=ULANES=8, WG=1, ACT_ROWS=16, ACT_BLOCKS=128`，继续裁剪 `COLL`、`DSTEP/STREAM`(SE)、`WAITW`、`ICACHE`、`CHAIN`、`QONCE/LDA`。调度先以 `ISSUE_MODE=0` 调通功能，演示切 `ISSUE_MODE=1/2` | `configs/`、`rtl/pkg/hsa_config_pkg.sv`、`hsa_contract.sv`、`hsa_config_probe.sv`、TMEM/VPU 单测边界 |
| **D2** | IMEM 与编译器主线 | Profile B `IMEM_WORDS` 升级为 **`65,536` 字（8,192 条指令，13-bit PC 物理索引）**；编译器主线强制纳入 **1024 上下文（含 256 滑窗环回）+ E1 程序常驻 + E3 多行 Prefill（`R=2/4`）+ 静态前缀快照复用**，保持 `ICACHE=0, CHAIN=0` | `hsa_config_pkg.sv`、SEQ/IMEM、Loader、`hsa_shell_runtime.py`（`max_instructions=8192`）、编译器 |
| **D3** | 数据格式、精度与 LM Head ABI | 状态统一为 **INT8 KV（`QST`）+ FP32 尺度 + FP32 卷积历史**（废止未定义的 BF16 状态）。功能联调用 **W8A8 + 128K 全词表**；园区演示用 **混合 FP4（`mixed-attn` 优先，`sensitivity-mixed` 备选）+ 选择性子词表 LM Head（`MM → ST`）+ PS 侧逐步 GBNF 掩码与 argmax**，**不恢复 `RLD/COLL`**。子词表支持清单驱动的 `selective_70`（`carrier-source.gbnf` 70 ID，280 B 有效输出）与 `subvocab_512`（PR #16 已验 `complete_gbnf` 385 ID 补零 512 行，1.01 MiB） | 打包器、编译器、MXU（补 W4F）、PS 驱动、IF-01 后端 |
| **D4** | FPGA 上板路线 | **先打通再替换**：① 先修 `FRZ-001`（DMA `wr_idle_i`）与 Profile B-v2 配置包；② 在未自研单元通过 `VARIANT=0` 接入上游成熟 OpenTPU RTL，配双 HP ZCU102 Shell 尽快生成位流打通 `campus-sim` 闭环；③ 逐模块替换为自研裁剪 `VARIANT=1`（已有 Shell/TMEM/VPU 与 PR #22 MXU W8，继续补齐 MXU W4F 并推进 SEQ/DMA/QUANT）并做同波形回归 | `rtl/`、`boards/zcu102/`、全模块回归测试 |
| **D5** | PC 网页 ↔ PS 分工 | **两阶段演进**：阶段一（联调期）采用 `PC 驱动 + PS ddr_proxy / hsa_shell_runtime`，在 PC 封装为标准 IF-01（`fixed-gbnf`）HTTP 后端接入 `campus-sim`；阶段二（演示定版）将 **70-token 迷你嵌入表（560 KiB）+ GBNF 掩码状态机 + 314/388-token 前缀快照恢复 + Decode 循环** 下沉至 ZCU102 PS Linux 守护进程，单次派单仅一次网络往返并回传实时硬件遥测 | `host/inference_backend.py`、`host/` PS 守护进程、`campus-sim/`、`web/agent/` |
| **D6** | 模拟器与三层验证 | ① **层 1（算法精度）**：PC GPU PyTorch 精确伪量化跑完 TB-240 240 题并锁定唯一权重 SHA-256（`76c0ec2c...`）；② **层 2（功能 Golden）**：Python `isasim` 扩展 HSA 契约检查器，跑精选边界题（含 `p=0/6/7/15/16/255/256/257/482`、前缀恢复、子词表 Head）；③ **层 3（协议与时序）**：Verilator 跑单层/整核回归，覆盖 `FRZ-001` 延迟响应与 `ISSUE_MODE=0/1/2` 并发等价 | `tools/`、`tests/` |
| **D7** | 园区演示分期 | **Demo v1**：原版权重 + 文本三场景（园区巡检 / 物流取送 / 多轮取消）+ 网页实时展示 FPGA 遥测，在 dry-run 与 Gazebo 跑通；**Demo v2**：叠加 PC 视觉编码的图像闭环、文件语音输入与 R2 微调重打包权重 | `campus-sim/`、系统联调验收 |
| **D8** | 代码与配置收敛 | 统一收拢入本仓库：`configs/`（机读清单）、`tools/`（编译器/量化/契约检查）、`host/`（PS/PC 驱动与 IF-01 代理）、`boards/zcu102/`（双 HP Vivado BD/Tcl/约束/运行时）；`campus-sim` 通过标准 HTTP IF-01 接入 | 全仓目录治理与 CI 检查 |

---

## 3. 四端对齐接口与改造细则

### 3.1 FPGA 工程（RTL + Shell + ZCU102 BD）

#### 3.1.1 立即执行的 P0 硬件基线对齐项
| 序号 | 改动文件 | 具体改动要求 | 验收判据 |
|---|---|---|---|
| **HW-1** | `rtl/pkg/hsa_config_pkg.sv`、`rtl/interfaces/hsa_contract.sv`、`rtl/scripts/hsa_config_probe.sv` | 更新 Profile B 预设与冻结契约：`B_TMEM_WORDS=65536`、`B_IMEM_WORDS=65536`、`B_HP_COUNT=2`；更新探针 23/24（拒绝 B 版缩容或超界，允许合法 64K/64K/双 HP） | `check_rtl.ps1` 全套正向/负向检查通过 |
| **HW-2** | `rtl/dma/hsa_dma.sv`、`rtl/top/hsa_core.sv`、`rtl/dma/hsa_mem_frontend.sv` | 落地 **FRZ-001**：在 `hsa_dma` 增加 `wr_idle_i` 输入，由 `hsa_core` 将 `u_mem_frontend.sw_wr_idle` 同网接给 DMA 与 QUANT | 末笔 ST/QST 后压住 AXI B 响应 20 拍，期间绝不提前 `done` |
| **HW-3** | `tests/tmem/tmem_b.cpp`、`tests/vpu/tb_checks.sv` | 将已合并的 TMEM（PR #19）与 VPU（PR #20）越界反例从 `32768` 同步为 `65536`；复核 `hsa_vpu_check.sv` 的 `WORDS=C.TMEM_WORDS` 与 E1 所需的 `MIN/RMAX` 能力开关 | TMEM 12 组 + VPU 向量/边界回归全过 |
| **HW-4** | `rtl/shell/hsa_zcu102_shell.sv`、`boards/zcu102/build_hsa_shell.tcl` | ① 启用 `VARIANT=2`（`MAX_OUTSTANDING=4`）双 HP 桥接；② 同步时钟转异步 280 MHz HP 时在 BD 补齐 AXI Clock Converter / 异步 FIFO 与 CDC 约束；③ 明确 DDR 映射窗口：1 GiB 低窗（`0x20000000`，够装 818 MiB 混合 FP4）或 2 GiB 高窗（`0x8_0000_0000`，同时兼容 1.75 GiB W8 联调） | Verilator 5 场景 + Vivado 布局布线 WNS/WHS/脉宽全部为正 |
| **HW-5** | `rtl/seq/`、`rtl/quant/`、`rtl/dma/`、`rtl/mxu/` | 先为尚未完成 `VARIANT=1`（或 W4F）的模块补齐 `VARIANT=0` 上游 OpenTPU 包装层（含 `ISSUE_MODE=0` 串行锁），尽快出首次完整 ZCU102 Bitstream；随后逐模块替换为自研 `VARIANT=1`（MXU 在已合入 PR #22 的 W8 R1–R8 基线上补齐 W4F 解码与块缩放，QUANT 跟进 PR #21 合入） | 先 `VARIANT=0` 真板跑通 944 步 0-bit diff，再逐模块替换无回退 |

#### 3.1.2 ZCU102 BRAM 资源核对（Profile B-v2）
- 器件总计 **912 个 RAMB36 等效 Tile**。
- 64K TMEM（`IMPL=3, NSB=2, TDP`）占 **64 块**；64K 字 IMEM（8,192 条指令 + 模式 2 WAITC）占 **~76 块**（模式 0/1 仅 60 块）；`16×128` ACT RAM 占 **68 块**；MXU FIFO/行缓冲占 **~48 块**；QUANT/DMA/其他占 **~100 块**。
- 整机 BRAM 估算约 **356 / 912（~39%）**，仍余 **> 550 块 BRAM** 用于后续权重双缓冲与热状态缓存。

---

### 3.2 编译器与权重打包器（`tools/` + `boards/zcu102/`）

1. **统一配置读取与检查**：迁移并整合 LFM3 编译适配（合并原 `_spec_work/lfm3_omni_isa` 与 `boards/zcu102/lfm3_opentpu_baseline.py` 能力），以 `configs/hsa-omni-b-campus.json` 为唯一目标输入，针对 `MCOLS=4, ACT_ROWS=16, D=128, TMEM=65536, IMEM=65536` 生成可执行程序。
2. **1024 上下文与 256 滑窗**：沿用 PR #16 已验证的全局部分 RoPE（64 频率后 32 置零）与滑窗全频率 RoPE，在 `pos ≥ 256` 严格执行滑窗淘汰（物理环回或分段掩码），不静默裁掉全局前缀。
3. **E1 程序常驻 + E3 多行 Prefill**：
   - 编译两套核心常驻映像：**多行 Prefill 程序（`R=4`，配尾块 `R=2/1`）** 与 **单行 Decode 常驻程序**，通过 `ARG0–ARG7` 动态传入位置、KV 偏移、卷积环游标及掩码偏移，彻底消除逐位置 `LOAD`。
   - 依据 `ISSUE_MODE` 决定是否伴生 WAITC 表（模式 0/1 禁装 WAITC；模式 2 必须对全参数域证明 `WC_WIN=16` 安全）。
4. **混合精度与双档子词表打包**：
   - `w8_full`：全 W8 主干 + 128K W8 LM Head（用于首次逐位功能联调）。
   - `mixed_attn_subvocab`（默认演示档）：依据 PR #18 P0-1 结论，注意力与逐头门控保 W8、FFN 与短卷积投影用 W4F；LM Head 按语法清单打包为 **`selective_70`**（`carrier-source.gbnf` 70 行，补齐对齐至 128 行，权重码 ~256 KiB，有效输出 280 B）或 **`subvocab_512`**（`complete_gbnf` 385 行补齐 512 行，1.01 MiB），并输出双向 ID 映射表与 SHA-256 摘要。
   - 预留 `sensitivity_mixed_subvocab`（24 敏感矩阵 W8）作为精度回退档。
5. **静态前缀快照协议**：固定 `carrier-source` 314-token（及 `B-neutral` 388-token）共享前缀的 DDR 只读快照布局（11 层 INT8 KV + 尺度 + 13 层 FP32 短卷积环槽与游标，共约 5~6 MiB），保证后缀写入与快照区物理隔离。

---

### 3.3 模拟器与三层验证闭环（`tools/` + `tests/`）

| 层级 | 工具入口 | 验证职责 | 准入门槛 |
|---|---|---|---|
| **Tier-1：算法与精度** | PC GPU PyTorch 精确伪量化（`tools/lfm3_p0_1_sensitivity.py` 扩展） | 在全量 TB-240 240 题上验证 `mixed-attn` / `sensitivity-mixed` + `selective_70` / `subvocab_512` + 314 前缀复用的意图匹配率、TB-021 分差与拒答错放率 | 相对 BF16 整卷与关键状态题无退化，锁定唯一模型 `safetensors` SHA-256 |
| **Tier-2：ISA 与 HSA 契约** | Python `isasim` + 新增 HSA 契约检查器（`tools/`） | 强制校验 `B_W8_OP_MASK/VOP_MASK`（含 E1 `MIN/RMAX`、W4F）、64K TMEM / 64K IMEM 严格不越界、`MXU FIFO_DEPTH` 重放容量、DDR 窗口边界；跑精选代表步（`p=0/6/7/15/16/255/256/257/482`、314 前缀恢复、`R=4` 与 `R=1` 等价、子词表 vs 128K 对应行逐位比对） | 同格式 **0-bit diff**；非法程序/越界 100% 在编译与装载前拦截 |
| **Tier-3：RTL 协议与时序** | Verilator 5.020 + Vivado 2018.3 | 单元回归（Shell/TMEM/VPU/MXU/SEQ/DMA/QUANT）+ 单层卷积/全注意力/滑窗注意力联合仿真；必测 **`FRZ-001`（延迟 B 响应 20 拍）**、`FRZ-006`（ACT 发布间隔）、`FRZ-008`（在途停止/旧读丢弃）与 **`ISSUE_MODE=0/1/2` 并发提交等价** | 断言零触发、三种调度最终状态与内存逐字节一致、布线后时序全正 |

---

### 3.4 PC 网页端、IF-01 与 ZCU102 PS 后端（`host/` + `campus-sim/` + `web/`）

1. **IF-01 扩展契约对齐（修补 `host/inference_backend.py` 缺口）**：
   - 为 `ZCU102HttpBackend`（及对应板端/本地 HTTP 服务）新增对 `campus-sim/docs/if-01.md` 约定的支持：
     - `BackendCapabilities` 声明 `json_schema_mode="fixed-gbnf"`、暴露 `carrier_preset_sha256`、`subvocab_mode`（`selective_70` / `subvocab_512` / `full_128k`）与 `build_id`。
     - `GenerateResponse.backend_metrics` 必填真实 `finish_reason`（`stop` / `length` / `error`），并透传板端实测遥测：`profile`、`precision`、`prefix_hit`、`prefix_restore_ms`、`ttft_ms`、`decode_tok_s`、`pl_cycles`、`ddr_read_gb`、`lm_head_rows`、`evidence`（`board` / `isa-pc` / `mock`）。
     - 语法预置摘要不匹配、长度截断或板端报 `ERROR/AXI_ERR` 时，整单返回失败，**禁止静默降级至 PC 或 Mock**。
2. **两阶段运行时演进**：
   - **Stage 1（联调期）**：复用 `boards/zcu102/hsa_shell_runtime.py`（升级 `max_instructions=8192` 并适配双 HP 窗口）或 PC 代理脚本，通过以太网逐 token 驱动 ZCU102，在 PC 端暴露标准 IF-01 HTTP 接口，直接对接 `campus-sim` 控制台完成 `/api/preview` 与三场景闭环验证。
   - **Stage 2（演示定版）**：在 ZCU102 PS Linux 部署轻量常驻推理服务（参考 `web/agent/qwen3_agent_service.py` 架构）：
     - 内存中仅常驻 **70-token 迷你嵌入表（`70 × 8 KiB = 560 KiB`）**（或 385-token ~3 MiB）与编译好的 GBNF 状态机；
     - PC 仅在每次派单开始时一次性上传后缀嵌入行（~131 行 BF16 仅 ~524 KiB，千兆网口 < 5 ms）；
     - PS 独立完成：314-token 前缀快照复制 → 触发 PL `R=4` 多行 Prefill → 循环触发 PL 单步 Decode（回读 280 B logits）→ PS 逐拍 GBNF 掩码与 argmax → 查 560 KiB 迷你嵌入表进入下一步，直至 EOS；
     - 最终一次 HTTP 响应返回完整结构化计划原文 + 8 路 Shell `perf` 硬件快照，由 `campus-v2` 网页实时渲染。

---

## 4. 园区演示端到端性能与里程碑预算

以 `carrier-source` 中位输入 **445 token**（314 静态前缀复用 + 131 后缀）与结构化派单输出 **30~40 token** 为标尺，对比实板现状与对齐后的 Demo v1 目标：

| 指标 | 旧 100 MHz 双 HP OpenTPU 实测（PR #16，`mixed-subvocab`，`R=1`） | 旧 Profile B（单 HP + W8 + 无复用 + `R=1` 估算） | **对齐后 Profile B-v2 目标（双 HP 280 MHz + `mixed-attn` + 前缀复用 + `R=4` + 70 行头 + 并发调度）** |
|---|---|---|---|
| 后缀 Prefill 矩阵读量 | ~43 GB（50 token 实测 / 131 token 约 ~110 GB） | ~659 GB（445 token 全量 W8） | **~25.5 ~ 27.6 GB**（131 token ÷ 4 × ~0.78–0.84 GB） |
| Warm TTFT（含前缀恢复） | 27.08 s（50 token 后缀） | ~180 ~ 300 s | **~3.5 ~ 5.0 s**（按双 HP 实测 ~6–7 GB/s 计） |
| Decode 速率（结构化输出） | 2.083 tok/s | ~1.3 ~ 2.0 tok/s | **~7.5 ~ 9.0 tok/s**（单步 ~0.78–0.84 GB） |
| 单次完整园区派单耗时（40 tok） | ~46 s | > 200 s | **~8 ~ 10 s**（满足现场交互演示） |

> 注：右列为基于双 HP 280 MHz 理论上限 8.96 GB/s（实测有效带宽按历史 6~7 GB/s 估算）的设计预算，**非真板实测值**，需在里程碑 M3 实板测量并回填。

### 里程碑推进顺序
- **M0（配置与红线冻结）**：`configs/hsa-omni-b-campus.json`、`AGENTS.md`、全套 Spec 与 `hsa_config_pkg.sv` / `hsa_contract.sv` / `FRZ-001` 完成同步，结构回归全绿。
- **M1（算法与编译器就绪）**：Tier-1 确认 `mixed-attn` + `selective_70` / `subvocab_512` 在 TB-240 达标；编译器完成 `MCOLS=4`、1024 上下文/256 滑窗、E1 常驻与 `R=4` 多行编译，通过 Tier-2 HSA 契约检查。
- **M2（`VARIANT=0` 位流打通闭环）**：集成 `VARIANT=0` 包装核 + 双 HP Shell 生成 ZCU102 Bitstream，先用 Stage 1 PC 代理跑通 `campus-sim` 预览与文本三场景（`ISSUE_MODE=0 → 2`）。
- **M3（PS 下沉与 `VARIANT=1` 替换）**：PS Linux 守护进程接管 70-token Decode 循环与前缀快照；逐模块将 `VARIANT=0` 替换为自研裁剪 `VARIANT=1`（SEQ/DMA/QUANT/MXU/TMEM/VPU/Shell），完成 `campus-v2` 网页端实时 FPGA 遥测 Demo v1 验收。
- **M4（Demo v2 扩展）**：在 Demo v1 稳定基线上接入图像闭环（PC 视觉编码）、语音输入与 R2 微调重打包权重。
