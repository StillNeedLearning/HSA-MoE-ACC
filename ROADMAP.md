# ROADMAP.md — Qwen3-0.6B 正式基线独立复现与上板衔接路线图

本路线图采用“**先独立跑通 Qwen3-0.6B 正式软件基线 → 再定板级测量口径 → 最终过渡到 ZCU102 实板与 35B MoE 瓶颈分析**”的渐进策略。

每次只交给 Codex 做 **1 个小步**，做完后由 AGY 进行人话复盘和代码审查。

---

## 已完成（Step 0：无板玩具验证）
- [x] **Step 0.1**：搭建 `.venv` 环境与基础算子验证（`tools/software_baseline.py`）
- [x] **Step 0.2**：跑通随机权重微型 Qwen3 整网与 prefill/decode 一致性（`tools/tiny_qwen_baseline.py`）
- [x] **Step 0.3**：补齐长上下文分块边界、会话 reset 与专家缓存上游测试（`tools/qwen_state_regression.py`、`tools/expert_cache_baseline.py`）

---

## 阶段 A：Qwen3-0.6B 正式软件基线独立复现（当前主线）

- [x] **Step 1：修补现有脚本的 3 处小缺陷（地基收口）**
  - **人话目标**：把前面审查出的 3 个小坑补平，保证后续所有脚本的公共写法干净、稳健。
  - **具体内容**：
    1. 给 `tiny_qwen_baseline.py`、`qwen_state_regression.py`、`expert_cache_baseline.py` 的 `git` 调用加上容错；
    2. 清理 `tiny_qwen_baseline.py` 的死代码和重复哈希计算；
    3. 给 `cosine()` 加除零保护；给 `expert_cache_baseline.py` 补充 `--output` 参数并去掉写死的 `len(cases) == 9`。
  - **验收标准**：4 个脚本重跑退出码均为 0。

- [x] **Step 2：准备并锁定 Qwen3-0.6B 模型资产**
  - **人话目标**：在仓库外的本地目录准备好真实 `Qwen/Qwen3-0.6B` 权重，并生成一份“身份证”（记录版本、参数配置和文件 SHA256）。
  - **为什么先做**：正式基线的第一条原则是“输入权重可追溯、不漂移”，同时确认权重不会误提交进 Git。
  - **验收标准**：本地能离线加载 `Qwen3-0.6B` 的 `config.json`、tokenizer 和 safetensors，并输出资产校验清单（JSON）。

- [x] **Step 3：跑通 Qwen3-0.6B（INT8）单段短文本 ISA 正确性对照**
  - **人话目标**：用真实 `Qwen3-0.6B` 权重，拿 1~2 条固定短提示词，让 **Hugging Face FP32**、**OpenTPU NumPy 参考**、**OpenTPU ISA 模拟器（INT8）** 同台算一遍，看结果对不对得上。
  - **为什么这一步最关键**：这是从“随机乱数玩具”跨到“真实大模型复现”的第一道门槛。
  - **验收标准**：输出完整的 `report.json`（含 logits 余弦相似度、top-1/greedy token 一致性、镜像占用统计），脚本退出码为 0。

- [x] **Step 4：验证 Qwen3-0.6B 完整 prefill + 多步 decode + 会话重置**
  - **人话目标**：让真实 `Qwen3-0.6B` 在 OpenTPU ISA 模拟器上连续生成一段可读文本，确认“分块 prefill”与“逐 token step”逐位一致，且 `reset()` 后开启第二轮独立对话无残留污染。
  - **验收标准**：能亲眼看到真实生成的可读文本，且 prefill/decode 逐位一致性与 reset 隔离检查全部 PASS。

- [x] **Step 5：Qwen3-0.6B 量化基线对照（INT8 vs 4-bit）与正式基线报告**
  - **人话目标**：在完全相同的提示词和配置下，对比 `int8` 和 `4-bit（int8 head）` 两种量化格式的镜像大小、logits 偏差、greedy token 一致性和指令构成。
  - **为什么做这一步**：直接呼应上游 OpenTPU README 的 Qwen3-0.6B 对照口径，沉淀一份可复现、可汇报的正式基线文档（`docs/qwen3-0.6b-baseline.md`）。
  - **验收标准**：产出结构化对比 JSON 和通俗版基线复现文档。

---

## 阶段 B：衔接团队主责（上板测试与瓶颈分析）

- [x] **Step 6：梳理上游可观测性文档，冻结统一测量口径（`docs/observability-plan.md`）**
  - **人话目标**：结合 `third_party/opentpu/docs/observability.md` 和前面复现 0.6B 的经验，定出以后上板测试必须记录的标准指标（prefill/decode 延迟、TTFT、P50/P95、DDR/链路带宽、专家命中/缺失与回填字节）。
  - **验收标准**：产出标准 JSON 字段定义与汇总脚本，为实板测试做好数据口径准备。

- [x] **Step 7：搭建 ZCU102 板级自检与写回顺序检查骨架（`boards/zcu102/`）**
  - **人话目标**：对照 `opentpu/host/board.py` 和 `HALTED -> WR_IDLE -> 缓存同步` 规范，写好支持 `--dry-run`（无板干跑）的板级自检与 0.6B 冒烟验证入口。
  - **验收标准**：无板状态下 `--dry-run` 跑通并生成标准自检报告。

---

## 阶段 C：ZCU102 实板推进（JTAG 已联通，Vivado 2018.3 + xczu9eg 就绪）

- [x] **Step 8.1：Vivado 2018.3 工具链与上游 RTL 兼容性摸底（只读体检，不烧板）**
  - **人话目标**：先用 Vivado 2018.3 批处理命令检查 `xczu9eg` 器件/License 是否可用，并对 `third_party/opentpu/rtl/`（先测 `otpu_ctrl.sv` 等控制外壳，再测核心计算核）做一次只读语法与 RTL 展开预检，摸清 2018.3 能否直接综合上游 SystemVerilog。
  - **验收标准**：输出结构化摸底报告 JSON（记录 Vivado 版本、器件可用性、可直通模块与不兼容语法清单），绝不修改 `third_party/opentpu/`。

- [x] **Step 8.2：ZCU102 最小板级工程上板 + 真实寄存器/DDR 自检（JTAG 即可跑通）**
  - **人话目标**：在 `boards/zcu102/` 构建最小 Zynq MPSoC + AXI-Lite 控制寄存器（`otpu_ctrl`）+ PS DDR 通路工程，生成第一版 `.bit` 并通过 JTAG 烧录到 ZCU102，把 Step 7 的 `selftest.py` 接上真实硬件，实测读出 `ID = 0x4F545055 ("OTPU")`、`SCRATCH` 读写和 DDR 往返。
  - **验收标准**：真实 ZCU102 上跑通自检并产出符合 `observability-v1` 的首份 `evidence: board` 报告。

- [x] **Step 8.3：ZCU102 单 slice OpenTPU 上板跑通 Qwen3-0.6B（INT8）并采集首版瓶颈报告**
  - **人话目标**：集成单 slice OpenTPU 核到 ZCU102（配合 SD 卡 Linux/PYNQ 环境打通 PC↔PS 网口），跑通真实 `Qwen3-0.6B` 单层 → 全 28 层推理，核对与 ISA 模拟器逐位一致，并用 `tools/observability_report.py` 输出首版实板延迟、DDR 带宽与算子瓶颈报告供队友优化参考。
  - **验收标准**：产出实板 `Qwen3-0.6B` 正确性对照 + `observability-v1` 实板瓶颈报告。

- [x] **Step 8.3d：ZCU102 实板对照优化验证（FP4 量化实板对照 → 桥接/提频实板提速）**
  - **Step 8.3d-1（零重编位流）**：直接复用已验收的 `zcu102_d128.bit` 与 `/dev/otpu_linux`，在真实 ZCU102 上跑通 `Qwen3-0.6B`（`FP4 + INT8 head`），核对原始 logits 与 ISA 模拟器逐位一致，并用 `tools/observability_report.py --vary quantization` 输出 INT8 vs FP4 实板加速与 DDR 流量对比报告。
  - **Step 8.3d-2（访存与频率优化样板）**：针对首版瓶颈（`native→AXI` 单笔桥 + 共用 HP0 + 50 MHz 保守时钟），做一轮桥接/并发/提频优化并用同口径实板对比验证加速收益。

- [x] **Step 8.4：向 35B MoE（Qwen3.6-35B-A3B）演进**
  - [x] **Step 8.4a（单专家槽按需回填实板闭环）**：零重编位流复用 100 MHz 双 HP 位流，在真实 ZCU102 上打通 IF-01/IF-04 协议、内核受控流送写入与 `WAITW` 唤醒闭环，完成 22 轮（37.2 MB）与 ISA host-hook 逐位一致验证、11 项安全/异常负向测试及首版 PC↔PS 链路/单槽回填基准（`docs/zcu102-expert-stream-baseline.md`）。
  - [x] **Step 8.4b（回填瓶颈拆解、流水线优化与 35B 延迟/容量预算）**：针对 8.4a 暴露的串行回填开销（网络接收 + PS 串行 SHA256 + Device 内存写入）和 `WAITW` 轮询开销，在实板上精确拆解并验证优化收益（`54.18 → 41.10 → 25.50 ms`，总提速 `2.124×`），结合实测数据输出 35B MoE（`Qwen3.6-35B-A3B`）在 ZCU102 1 GiB 预留区下的容量预算与优化优先级分析（`docs/zcu102-expert-stream-opt.md`）。
  - [x] **Step 8.4c（多槽专家缓存 + 真实 MoE 专家算子实板验证）**：扩展驱动至受控 4 槽池（修正 WG=1 真实槽长 `1,712,128 B`），在真实 ZCU102 上跑通 4 槽 LRU 缓存 + 真实 FP4 SwiGLU MLP 算子（MXU/VPU 真算），9 步 Hit/Miss/驱逐序列输出与 ISA 100% 逐位一致，实测单专家 Hit `1.009 ms` vs Miss `43.277 ms`（回填/计算比 `41.74×`）（`docs/zcu102-moe-expert-board.md`）。

---

## 阶段 D：成果收口推送、轻量化 MoE/多模态调研与 0.6B 外设交互 Demo

- [x] **Step 9.1（Qwen3.6 两类核心层逐层实板验证，零权重下载）**：在现有 100 MHz 双 HP 位流上实板跑通真实宽度（H=2048）的「1 层 Gated DeltaNet + MoE 路由/共享专家」与「1 层 Gated GQA 全注意力 + MoE 路由/共享专家」，连续 2 步状态更新（16 段、38.7 MB、928 份核对区域）与 ISA 100% 逐位一致，证明现有位流零改动即可兼容 Qwen3.5/3.6 混合层（`docs/zcu102-qwen35-layer-board.md`）。
- [ ] **Step 9.2（0.6B 成果汇总、全仓体检与 Git 推送）**：整理 `Qwen3-0.6B` 软件基线 + ZCU102 实板优化（15.17×、4.28 tok/s）汇总文档，全仓合规体检后新建干净分支推送到远程仓库。
- [ ] **Step 9.3（0.6B FPGA 智能体控制外设 Demo）**：基于 ZCU102 已验收的 `Qwen3-0.6B`（FP4 + 100 MHz，4.28 tok/s）搭建自然语言/语音交互与结构化动作控制原型，对接仿真/真实外设（小车或无人机）演示。
