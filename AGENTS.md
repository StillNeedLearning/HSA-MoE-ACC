# AGENTS.md — HSA-MoE-ACC / HSA-Omni-ACC-v1 多端协同开发规范

本文件面向在本仓库协作的全部 AI Coding Agent 与开发人员，固化 **ZCU102 完整网页端 `campus-sim` 园区演示** 的四端（PC 网页/主机、编译器/打包器、模拟器/验证、FPGA/RTL/板级）对齐基线、当前主干代码状态与防漂移红线。

> **唯一事实源（Single Source of Truth）**
> - 机读配置清单：[configs/hsa-omni-b-campus.json](configs/hsa-omni-b-campus.json)
> - 四端对齐总规范：[docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)
> - 接口冻结契约（含 2026-12-29 B-v2 修订）：[docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md](docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract)
> - 仓库协作与保密规范：[README.md](README.md)（公开开源仓库，严禁提交任何敏感/涉密信息、密钥、凭据或大模型/位流二进制）

---

## 1. 最终演示目标与分期边界

本项目的核心落地目标是在 **AMD ZCU102（PS + PL）** 上运行真实 **LFM3-Omni-2B** 权重，端到端驱动 **`campus-sim` 园区双机（无人机 + 无人车）网页演示控制台**：

| 阶段 | 必验范围 | 明确推迟（非本阶段阻塞） |
|---|---|---|
| **Demo v1（当前主线）** | 原版模型权重 + **文本三场景**（园区巡检双机并发、物流取送状态感知、多轮指代与任务取消）+ `campus-v2` 网页实时展示 FPGA 遥测（`ttft_ms`、`decode_tok_s`、`pl_cycles`、`ddr_read_gb`、`prefix_hit`、`lm_head_rows`），在 dry-run 与 Gazebo 跑通 | 图像闭环（PC 视觉塔编码与相机 MCP）、语音指令输入、语音深度解码/Codec、R2 LoRA 微调重打包权重、独立 PL DDR（512 MiB MIG）、推测解码 E4 |
| **Demo v2（后续增量）** | 在 Demo v1 稳定链路之上叠加 PC 视觉编码的图像闭环（视觉 token 计入 1024 上下文）、文件语音输入与 R2 微调重打包权重 | 实时流式麦克风、全模态编码器下沉 PL、真机外设控制 |

---

## 2. 已冻结的八项跨端对齐决策（Profile B-v2 · 2026-12-29）

所有模块在设计与改代码前必须遵守以下冻结决议；**若旧 Spec 正文与本表冲突，一律以本表和四端对齐 Spec 为准**：

1. **硬件规格（Profile B-v2）**：将原 Profile B 从 `32K TMEM / 32K IMEM / 单 HP` 升级为 **`TMEM_WORDS=65536`（256 KiB）+ `IMEM_WORDS=65536`（8,192 条指令）+ `HP_COUNT=2`（双 128-bit HP，280 MHz 目标起步）**。保留单 slice（`S=1`）、`D=128`、`MCOLS=4`、`LANES=ULANES=8`、`WG=1`、`ACT_ROWS=16`、`ACT_BLOCKS=128`，继续裁剪 `COLL`、`DSTEP/STREAM`（SE）、`WAITW`、`ICACHE`、`HALT CHAIN`、`QONCE/LDA`。
2. **调度递进**：`ISSUE_MODE` 独立于实现版本 `HSA_<MOD>_VARIANT`；首次功能联调默认 **`ISSUE_MODE=0`（单在途串行）**，园区演示阶段切换至 **`ISSUE_MODE=1/2`（并发记分牌或 WAITC，每单元 1 笔、最多 4 单元并发）**。
3. **编译器主线**：直接纳入 **1024 上下文（含 5 层 256 滑窗物理环回/分段掩码）+ E1 程序常驻 + E3 多行 Prefill（`R=2/4`）+ 静态前缀快照复用（`carrier-source` 314 token / `B-neutral` 388 token）**，不引入 `ICACHE/CHAIN`。
4. **数据精度与状态格式**：
   - **KV 与卷积状态**：统一沿用 **INT8 KV（`QST`）+ FP32 尺度 + FP32 短卷积历史**，**放弃顶层旧稿中未定义的 BF16 状态格式**。
   - **权重精度**：首次功能逐位联调使用 **W8A8**；园区演示默认采用 **混合 FP4**（依据 PR #18 P0-1 实测，优先采用 `mixed-attn`：注意力与逐头门控 W8、其余主干 W4F，或 `sensitivity-mixed` 24 敏感矩阵 W8，避免 `all-fp4` 在低电量题 TB-021 误派单）。
   - **模型校验**：全端统一绑定 `model.safetensors` SHA-256 `76c0ec2c3e27832fb19f886d5eb0afe37f03c5c32c4a796a7ce08cef119d2763`（4,333,941,640 B）。
5. **LM Head 与语法约束 ABI**：
   - 功能联调与开放域调试保留 **128,000 行 W8 全词表（`full_128k`）** `MM → ST` 输出。
   - 园区受限解码采用 **选择性子词表 LM Head（`MM → ST`）+ PS 侧逐步 GBNF 掩码与 argmax**，**无需恢复被 B 版裁掉的 `COLL/RLD` 路径**。支持两档清单驱动的紧凑词表：`selective_70`（`carrier-source.gbnf` 70 个合法 ID，有效输出 280 B）与 `subvocab_512`（PR #16 已验证的 `complete_gbnf` 385 ID 补零至 512 行，1.01 MiB）。
6. **FPGA 上板节奏（先打通再替换）**：先修复 `FRZ-001`（DMA `wr_idle_i`）并同步 Profile B-v2 配置包/契约，用 `VARIANT=0` 包装上游成熟 OpenTPU RTL + 双 HP ZCU102 Shell 尽快生成位流跑通 `campus-sim` 闭环；随后按模块逐一替换为自研裁剪 `VARIANT=1` 并做同激励逐拍回归。
7. **PC ↔ ZCU102 PS 两阶段演进**：
   - **阶段一（联调期）**：PC 驱动 + PS `ddr_proxy` / `hsa_shell_runtime`，在 PC 侧封装为标准 IF-01（`fixed-gbnf`）HTTP 服务接入 `campus-sim`。
   - **阶段二（演示定版）**：将 **70-token 迷你嵌入表（仅 560 KiB，无需 500 MiB 全量嵌入表驻留 PS DDR）+ GBNF 状态机 + 前缀快照恢复 + Decode 循环** 下沉至 ZCU102 PS Linux 守护进程，单次派单仅需一次 PC↔PS 网络往返。
8. **三层验证体系**：① PC GPU PyTorch 精确伪量化跑 TB-240 全卷 240 题验证任务准确率；② Python `isasim` + HSA 契约检查器跑精选边界题（含 `p=0/6/7/15/16/255/256/257/482`、前缀恢复、子词表 Head）作逐位 Golden；③ Verilator RTL 仿真验证协议、`FRZ-001` 写排空延迟与 `ISSUE_MODE=0/1/2` 并发等价。

---

## 3. 当前主干代码现实基线（截至 `origin/main@35622e98`）

Agent 改动任何模块前必须先核对以下已合并事实，**禁止重复造轮子或基于过期假设改动**：

| 模块 / 子系统 | 仓库位置 | 当前状态 | 面向 Profile B-v2 的待对齐项 |
|---|---|---|---|
| **ZCU102 Shell** | `rtl/shell/hsa_zcu102_shell.sv`, `boards/zcu102/hsa_shell_runtime.py`, `docs/hsa-zcu102-shell-design.md` | PR #16 已实现 `VARIANT=1`（单在途）与 `VARIANT=2`（`MAX_OUTSTANDING=4`），`ID=0x48534131`，已支持 `HP_COUNT∈{1,2}` 与 8 路 perf 快照 | ① 当前为 `COMMON_CLOCK=1`，双 HP 280 MHz 与核域异步需在 BD 加 AXI Clock Converter / 异步 FIFO；② 默认窗口 1 GiB（`0x20000000`），W8 1.75 GiB 镜像需切 2 GiB 高窗或仅在 1 GiB 内跑混合 FP4（818 MiB）；③ `hsa_shell_runtime.py` 的 `max_instructions` 需从 `4096` 同步支持 `8192` |
| **TMEM** | `rtl/tmem/hsa_tmem_base.sv`, `rtl/tmem/derived/hsa_tmem_ram_b.sv`, `tests/tmem/` | PR #19 已实现 Profile B 单副本 TMEM，已参数化 `C.TMEM_WORDS` | 将 `B_TMEM_WORDS` 升至 `65536` 后，更新 `tests/tmem/tmem_b.cpp` 越界测试边界（`32768 → 65536`）并复跑回归 |
| **VPU** | `rtl/vpu/hsa_vpu.sv`, `rtl/vpu/hsa_vpu_check.sv`, `tests/vpu/` | PR #20 已实现 Profile B VPU（12 基础功能 + 可选 `ARGMAX/RMAX`），`WORDS` 参数化 | 复核 `hsa_vpu_check.sv` 的 `WORDS` 传入 `C.TMEM_WORDS=65536` 与 E1 所需的 `MIN/RMAX` 开关，更新越界测试向量 |
| **MXU** | `rtl/mxu/hsa_mxu.sv`, `rtl/mxu/hsa_mxu_w8.sv`, `tests/mxu/`, `docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_MXU计算阵列优化与PPA评估.md` | **PR #22 已合入 `main`**：实现 Profile B W8 计算阵列 R1–R8（含并行点积、权重双缓冲与写回重叠，R8 14 条 p16 周期较 R3 降 84.40%） | 在已合入 W8 基线上优先补齐 **W4F（`MM.WF=2`）解码与块缩放** 以支撑 `mixed-attn` 演示，并验证 `R=4` 多行与真实 TMEM/ACT/前端集成 |
| **SEQ / IMEM** | `rtl/seq/hsa_seq.sv` | 仍为 `HSA_SCAFFOLD=1` 空壳 | 先通过 `VARIANT=0` 包装上游 `otpu_seq`（含 `ISSUE_MODE=0` 封装），再实现 `VARIANT=1`（支持 8,192 条 IMEM、`ISSUE_MODE=0/1/2`、动态 `LOOP`、`MIN/RMAX` 放行） |
| **QUANT / ACT RAM** | `rtl/quant/hsa_quant.sv`, `rtl/quant/hsa_actram.sv` | `main` 仍为 `HSA_SCAFFOLD=1` 空壳（远程 PR #21 为 Open 状态） | 跟进 PR #21 合入或先接 `VARIANT=0` 打通 `QACT` 与 `QST`（INT8 KV），严格满足 `FRZ-006` 发布时序（t+4 放行） |
| **DMA / 访存前端** | `rtl/dma/hsa_dma.sv`, `rtl/dma/hsa_mem_frontend.sv`, `rtl/top/hsa_core.sv` | 仍为 `HSA_SCAFFOLD=1` 空壳；**`hsa_dma.sv` 缺 `FRZ-001` `wr_idle_i` 端口** | **P0 阻塞修复**：为 `hsa_dma.sv` 补 `wr_idle_i` 并在 `hsa_core.sv` 与 `QUANT.sw_wr_idle` 共网连接前端全局写空信号 |
| **编译器与量化工具** | `boards/zcu102/lfm3_opentpu_baseline.py`, `tools/lfm3_p0_*.py` | PR #16 已在旧 OpenTPU（`MCOLS=2, 100 MHz`）上实板跑通 944 步 0-bit diff + 12 题 `mixed-subvocab`（10/12，warm TTFT 27.08 s，2.08 tok/s）；PR #18 已完成 P0-1/2/3 研究 | 适配 HSA `MCOLS=4, ACT_ROWS=16, IMEM=8192` 目标，补齐 **E3 `R=2/4` 多行 Prefill**、**E1 程序常驻**、**`selective_70` 与 `subvocab_512` 双档 LM Head** 与 **HSA 契约检查器** |
| **主机后端与网页** | `host/inference_backend.py`, `campus-sim/`, `web/agent/` | `campus-sim` 已完整入库（`campus-v2` 网页 + Harness V2 + `carrier-source.gbnf`）；`host/inference_backend.py` 的 `ZCU102HttpBackend` 尚不支持 `fixed-gbnf` | 为 `ZCU102HttpBackend` 补齐 `json_schema_mode="fixed-gbnf"`、`carrier_preset_sha256`、`finish_reason` 与 FPGA 硬件指标字段，打通 `campus-v2` 网页实时遥测 |

---

## 4. 四端 Agent 专属协作规则与必检命令

### 4.1 FPGA / RTL / 板级 Agent（`rtl/`、`boards/zcu102/`、`tests/`）
- **配置单点来源**：所有结构参数必须从 [rtl/pkg/hsa_config_pkg.sv](rtl/pkg/hsa_config_pkg.sv) 的 `config_t` 传入，**禁止在叶模块硬编码 `32768`、`4096` 或 `HP_COUNT=1`**。修改 Profile B 几何必须同步更新 `configs/hsa-omni-b-campus.json`、`rtl/interfaces/hsa_contract.sv` 和 `rtl/scripts/hsa_config_probe.sv`。
- **协议红线**：
  - `FRZ-001`：严禁把 `b_gnt`、`HALTED` 或未覆盖桥内写债务的信号当作 `ST/QST` 完成；必须通过延迟 B 响应 20 拍的回归测试。
  - `FRZ-002`：所有 TMEM（16-bit 物理索引，64K 字）与 IMEM（13-bit 物理索引，8K 条）地址必须在截位前用加宽算术验界。
  - `FRZ-004 / FRZ-006`：保留 MXU `start/go` 分离与 ACT 末写至有效消费的 4 拍安全间隔（`ACT_USE_GAP=4`）。
- **Vivado 2018.3 兼容**：综合分支注意 `default_nettype` 与 `$countones` 已知问题（参见 [docs/hsa-zcu102-shell-design.md](docs/hsa-zcu102-shell-design.md)）；严禁仅凭 OOC 内部 WNS 宣称真板可达频率，必须区分同钟与异步 CDC 约束。
- **必跑验证**：
  ```powershell
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_rtl.ps1
  ```

### 4.2 编译器与打包器 Agent（`tools/`、`boards/zcu102/`、`configs/`）
- 编译任何面向 HSA Profile B-v2 的程序前，必须读取 `configs/hsa-omni-b-campus.json` 核对目标几何、模型 SHA-256、语法预设 SHA-256 与白名单掩码。
- 所有多行 Prefill（`R=2/4`）、256 滑窗环回与前缀快照程序，必须同时输出 **静态指令数（≤ 8,192）**、**最高 TMEM 字址（≤ 65,535）**、**ACT 块范围（≤ 127）**、**MXU 行 FIFO 深度需求（≤ `FIFO_DEPTH`）** 与 **DDR 窗口边界检查**。
- 严格区分逻辑字节、物理 AXI 突发字节与实板 `DRAM_RD`；`selective_70` / `subvocab_512` 的补零行必须屏蔽，严禁参与约束采样。

### 4.3 模拟器与验证 Agent（`tools/`、`tests/`）
- 严禁把 Python `isasim` 的 CPU 运行耗时或指令数当作 FPGA 时钟周期。
- 所有“等价性”宣称必须注明精度与层级：同格式（W8 对 W8、混合 W4F 对同格式 W4F）要求 **0-bit diff**；跨精度（W4F 对 BF16）必须通过 TB-240 意图匹配、TB-021 低电量分差与拒答错放率回归，不得仅用首 token Top-1 掩盖错误派单。
- 必跑基准入口：
  ```powershell
  .\.venv\Scripts\python.exe -B boards/zcu102/lfm3_opentpu_baseline.py --self-test
  .\.venv\Scripts\python.exe -B -m pytest tests/test_lfm3_opentpu_baseline.py -q
  ```

### 4.4 PC 网页端与主机后端 Agent（`host/`、`campus-sim/`、`web/`）
- 严格遵守 [campus-sim/docs/if-01.md](campus-sim/docs/if-01.md) 契约：`json_schema_mode="fixed-gbnf"` 下必须校验 `carrier_preset_sha256` 并返回真实 `backend_metrics["finish_reason"]`；发生截断、语法失配或板端异常时**整单失败，严禁静默退回自由生成或 Mock 后端**。
- 网页端 `campus-v2` 展示的硬件性能指标必须全部来自板端真实快照（`HSAShellRuntime.snapshot()` 或板端服务真实计数），Mock 模式必须显式标记 `evidence=mock`，禁止伪造周期或延迟。
- 必跑验证（在 `campus-sim/` 下）：
  ```bash
  ./testbench check
  .runtime/mcp-venv/bin/python -B -m unittest discover -s tools -p 'test_*.py'
  .runtime/mcp-venv/bin/python -B benchmarks/testbench/compact/test_carrier_source.py
  ```

---

## 5. Git 协作与文档同步纪律

- 遵循 [README.md](README.md) 的分支与 Conventional Commits 规范：个人分支 `feat-xxx` 从最新 `origin/main` 切出并合入，经 PR 合并到 `main`，禁止直推 `main`。
- 任何改变硬件参数、CSR 偏移、ISA 掩码、打包布局或 IF-01 字段的 PR，必须**在同一 PR 内同步更新** `configs/hsa-omni-b-campus.json`、受影响的 `docs/HSA-Omni-ACC-v1/` Spec 与本 `AGENTS.md`，并在提交信息中使用 `BREAKING CHANGE:` 说明迁移影响。
- **诚实证据原则**：所有报告必须区分“源码事实 / 仿真结果 / OOC 综合 / 真板实测 / 估算目标”，未执行的测试或未完成的综合/上板必须明示“未执行”。
