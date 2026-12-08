# Qwen3-0.6B ZCU102 实板复现、访存优化与 MoE 流送探索总览

本报告汇总了在 AMD ZCU102（`xczu9eg-ffvb1156-2-e`，Ubuntu 22.04）上基于 `third_party/opentpu/`（commit `d84db55712aba0d40811d7762cb052f05d55b7e5`，1,173 个文件保持 0 改动）完成的全链路工作：

1. **`Qwen3-0.6B` 软件基线与全 28 层实板推理（INT8 / FP4）及双 HP 100 MHz 访存优化（总加速 15.17×，实测 4.28 tok/s，1.72 GB/s）**；
2. **MoE 专家按需流送、真实 FP4 SwiGLU 算子与 Qwen3.6 两类混合层实板验证**（为后续轻量化 MoE / 多模态与外设交互 Demo 提供硬件基准与量化依据）。

所有实板数据均来自仓库外对应验收目录的实测 JSON，并通过 `tools/observability_report.py`（`observability-v1`）校验。

---

## 一、Qwen3-0.6B 实板核心结果一览

- **锁定模型**：`Qwen/Qwen3-0.6B`（revision `c1899de289a04d12100db370d81485cdf75e47ca`，原始权重 SHA256 `f47f7117...`）
- **固定实板负载**：提示词 `The capital of France is`（5 个输入 token，逐位置 prefill + 3 步 decode，greedy 最多生成 4 token）；所有 6 组实板配置生成的 token ID 均为 `[12095, 13, 576, 6722]`（` Paris. The capital`），**每组 8 个位置共 `4,861,952 B` 原始 FP32 logits 全部与同配置 ISA 模拟器 100% 逐位一致**。
- **硬件配置**：单 slice OpenTPU（`S=1, D=128, MCOLS=2, LANES=8, TMEM=65536, IMEM=32768, PAIR/DSTEP/STREAM=true`，`CFG_HASH=0xC91F5DD6`），Vivado 2018.3 实现，0 URAM、0 黑盒；100 MHz 双 HP 优化位流 setup slack `+1.846 ns`（仅增 47 LUT，BRAM/DSP 零增加）。

| 实板配置 | 硬件通路与时钟 | 镜像大小 | 5 步 Prefill 设备合计 | Decode 设备均值 | 折合设备 Decode 速率 | DDR 窗口读带宽 | 相对原 INT8 加速 | 正确性（逐位一致） |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `int8-old`（Step 8.3c-2） | 单 HP0 单笔桥 @ 50 MHz | 584.43 MiB | 17,788.49 ms | 3,548.45 ms/step | 0.28 tok/s | 171.49 MB/s | 1.00× | ✅ 4.86 MB 全逐位一致 |
| `fp4-old`（Step 8.3d-1） | 单 HP0 单笔桥 @ 50 MHz（零重编） | 387.00 MiB | 11,685.47 ms | 2,331.11 ms/step | 0.43 tok/s | 172.39 MB/s | 1.52× | ✅ 4.86 MB 全逐位一致 |
| `int8-50`（Step 8.3d-2） | 双 HP0+HP1 + 4 并发读 @ 50 MHz | 584.43 MiB | 2,664.50 ms | 532.98 ms/step | 1.88 tok/s | 1,144.00 MB/s | 6.66× | ✅ 4.86 MB 全逐位一致 |
| `fp4-50`（Step 8.3d-2） | 双 HP0+HP1 + 4 并发读 @ 50 MHz | 387.00 MiB | 1,783.15 ms | 356.65 ms/step | 2.80 tok/s | 1,129.04 MB/s | 9.95× | ✅ 4.86 MB 全逐位一致 |
| `int8-100`（Step 8.3d-2） | 双 HP0+HP1 + 4 并发读 @ 100 MHz | 584.43 MiB | 1,739.68 ms | 347.98 ms/step | 2.87 tok/s | 1,752.17 MB/s | 10.20× | ✅ 4.86 MB 全逐位一致 |
| **`fp4-100`（Step 8.3d-2）** | **双 HP0+HP1 + 4 并发读 @ 100 MHz** | **387.00 MiB** | **1,169.13 ms** | **233.87 ms/step** | **4.28 tok/s** | **1,721.94 MB/s** | **15.17×** | ✅ **4.86 MB 全逐位一致** |

> **口径说明**：上述延迟与速率均由真实硬件 `CYCLES / 实际时钟`（`49,995,000 Hz` 或 `99,990,000 Hz`）换算，不含启动前一次性的 SD→DDR 冷装载与回读校验；`fp4` 为 `FP4 权重 + INT8 LM Head`。

### 核心瓶颈发现（0.6B）
1. **首版最大瓶颈是桥接串行化，而非计算**：单 HP0 单笔桥仅跑出 `171.5 MB/s`；升级双 HP0+HP1 与 4 路在途读（Step 8.3d-2）后，同 50 MHz 频率下带宽跃升至 `1,144 MB/s`（**6.66× 加速**），再提频至 100 MHz 达 `1,752 MB/s`（INT8 相对旧基线 **10.20×**）。
2. **FP4 量化直接按比例削减 DDR 流量**：镜像缩小 `33.78%`（`584.43 → 387.00 MiB`），每步少读 `207.01 MB`，与双 HP 100 MHz 叠加达到 **`15.17×` 端到端设备加速**（`233.87 ms/step`，`4.28 tok/s`）。
3. **优化后剩余瓶颈**：`fp4-100` 的 `MXU_MAC / RUNNING` 约 `12.68%`、`MXU_STARVE / RUNNING` 约 `19.08%`，单 token 解码仍为访存带宽主导。

---

## 二、MoE 专家按需流送与 Qwen3.6 混合层实板摸底摘要

在不重编 100 MHz 双 HP 位流的前提下，进一步在 ZCU102 上完成了面向 35B MoE 的流送链路、真实专家算子与两类混合层的实板验证：

| 阶段 | 验证内容 | 关键实板结果 | 详细文档 |
|---|---|---|---|
| **Step 8.4a** | 单专家槽（1.61 MiB）IF-01/IF-04 + `WAITW` 按需回填闭环 | 22 轮（37.2 MB）逐位一致；11 项安全负向测试全过；串行回填 `53.88 ms`（31.40 MB/s），唤醒上界 `0.11 ms` | [zcu102-expert-stream-baseline.md](zcu102-expert-stream-baseline.md) |
| **Step 8.4b** | 回填分段精确拆解 + 64 KiB 流式重叠 & 轻量校验对照 + 35B 容量预算 | 66 槽（111.6 MB）逐位一致；回填 `54.18 → 41.10 → 25.50 ms`（**2.124×**）；量化揭示 35B 在 1 GiB 预留区下会超容、0% 命中回填高达 `8.16 s/token` | [zcu102-expert-stream-opt.md](zcu102-expert-stream-opt.md) |
| **Step 8.4c** | 受控 4 槽 LRU 缓存池（WG=1 真实槽长 1,712,128 B）+ 真实 FP4 SwiGLU 算子 | 9 步（6 Miss / 3 Hit / 2 LRU 驱逐）逐位一致；真实专家 **Hit `1.009 ms` vs Miss `43.277 ms`**（`42.88×`），实测 `MXU_MAC 12.18%` / `MXU_STARVE 31.66%` | [zcu102-moe-expert-board.md](zcu102-moe-expert-board.md) |
| **Step 9.1** | `Qwen3.6` 真实宽度两类层（1 层 Gated DeltaNet + 1 层 Gated GQA + Top-8 路由/共享专家） | 16 段、38.7 MB、928 份状态/激活区域逐位一致；DeltaNet 全层 `24.044 ms`，GQA 全层 `17.697 ms`，验证现有位流零改动兼容 DeltaNet 状态流 | [zcu102-qwen35-layer-board.md](zcu102-qwen35-layer-board.md) |

> **对项目路线调整的硬件依据**：实板数据定量证明，35B 级 MoE 在 ZCU102 1 GiB 预留 DDR 与千兆网口下存在显著容量与回填压力（单次 Miss 约为 Hit 计算的 42 倍）；转向 **4B 或更小总参的轻量化 MoE / 多模态小模型**，以及基于已跑通的 `4.28 tok/s` `Qwen3-0.6B` 构建外设交互 Demo，均具有充分的实板数据支撑。

---

## 三、仓库内主要代码与文档索引

### 1. 软件基线与统一观测工具
- [docs/qwen3-0.6b-baseline.md](qwen3-0.6b-baseline.md)：Qwen3-0.6B 正式软件基线（INT8 vs FP4、prefill/decode/reset 回归）
- [docs/observability-plan.md](observability-plan.md) & [tools/observability_report.py](../tools/observability_report.py)：统一 `observability-v1` 校验、汇总与 `--vary` 对比工具
- [tools/prepare_qwen_assets.py](../tools/prepare_qwen_assets.py)、[tools/qwen3_int8_baseline.py](../tools/qwen3_int8_baseline.py)、[tools/qwen3_int8_session.py](../tools/qwen3_int8_session.py)、[tools/qwen3_quant_compare.py](../tools/qwen3_quant_compare.py)

### 2. ZCU102 RTL 适配、驱动与实板复现脚本
- [rtl/vivado2018_adapter.py](../rtl/vivado2018_adapter.py)、[rtl/zcu102_slice_axi.sv](../rtl/zcu102_slice_axi.sv)：Vivado 2018.3 外部只读适配与双 HP0+HP1 / 4 并发读 AXI 桥
- [boards/zcu102/linux_transport.c](../boards/zcu102/linux_transport.c)：独占、非缓存、早期 `no-map` 校验的 Linux 内核驱动 `/dev/otpu_linux`（含受控 4 槽流送租约与双通道内存屏障）
- [boards/zcu102/build_slice.py](../boards/zcu102/build_slice.py)、[boards/zcu102/qwen3_board.py](../boards/zcu102/qwen3_board.py)、[boards/zcu102/memory_optimization.py](../boards/zcu102/memory_optimization.py)：位流构建、0.6B 实板推理与 4 配置访存优化对照入口
- [docs/zcu102-qwen3-int8-board.md](zcu102-qwen3-int8-board.md) & [docs/zcu102-qwen3-quant-board-compare.md](zcu102-qwen3-quant-board-compare.md)：0.6B 实板基线与量化对照详报

### 3. 本地单元测试（无板可运行）
```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_observability_report.py boards/zcu102/test_selftest.py -q
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_expert_stream_opt.py"
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_qwen35_layer_board.py"
```
