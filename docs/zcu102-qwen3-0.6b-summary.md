# Qwen3-0.6B ZCU102 实板部署与访存优化实验报告

本报告汇总在 AMD ZCU102（`xczu9eg-ffvb1156-2-e`，Ubuntu 22.04）上基于 `third_party/opentpu/`（commit `d84db55712aba0d40811d7762cb052f05d55b7e5`，1,173 个上游文件保持 0 改动）完成的 `Qwen3-0.6B` 全 28 层实板推理（INT8 / FP4）及双 HP0+HP1 100 MHz 访存优化结果（总加速 **15.17×**，实测 **4.28 tok/s**，**1.72 GB/s**）。

所有实板数据均通过 `tools/observability_report.py`（`observability-v1`）校验。

---

## 一、Qwen3-0.6B 实板核心结果一览

- **锁定模型**：`Qwen/Qwen3-0.6B`（revision `c1899de289a04d12100db370d81485cdf75e47ca`，原始权重 SHA256 `f47f7117...`）
- **固定实板负载**：提示词 `The capital of France is`（5 个输入 token，逐位置 prefill + 3 步 decode，greedy 最多生成 4 token）；所有 6 组实板配置生成的 token ID 均为 `[12095, 13, 576, 6722]`（` Paris. The capital`），**每组 8 个位置共 `4,861,952 B` 原始 FP32 logits 全部与同配置 ISA 模拟器 100% 逐位一致**。
- **硬件配置**：单 slice OpenTPU（`S=1, D=128, MCOLS=2, LANES=8, TMEM=65536, IMEM=32768, PAIR/DSTEP/STREAM=true`，`CFG_HASH=0xC91F5DD6`），Vivado 2018.3 实现，0 URAM、0 黑盒；100 MHz 双 HP 优化位流 setup slack `+1.846 ns`（仅增 47 LUT，BRAM/DSP 零增加）。

| 实板配置 | 硬件通路与时钟 | 镜像大小 | 5 步 Prefill 设备合计 | Decode 设备均值 | 折合设备 Decode 速率 | DDR 窗口读带宽 | 相对原 INT8 加速 | 正确性（逐位一致） |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `int8-old` | 单 HP0 单笔桥 @ 50 MHz | 584.43 MiB | 17,788.49 ms | 3,548.45 ms/step | 0.28 tok/s | 171.49 MB/s | 1.00× | ✅ 4.86 MB 全逐位一致 |
| `fp4-old` | 单 HP0 单笔桥 @ 50 MHz（零重编） | 387.00 MiB | 11,685.47 ms | 2,331.11 ms/step | 0.43 tok/s | 172.39 MB/s | 1.52× | ✅ 4.86 MB 全逐位一致 |
| `int8-50` | 双 HP0+HP1 + 4 并发读 @ 50 MHz | 584.43 MiB | 2,664.50 ms | 532.98 ms/step | 1.88 tok/s | 1,144.00 MB/s | 6.66× | ✅ 4.86 MB 全逐位一致 |
| `fp4-50` | 双 HP0+HP1 + 4 并发读 @ 50 MHz | 387.00 MiB | 1,783.15 ms | 356.65 ms/step | 2.80 tok/s | 1,129.04 MB/s | 9.95× | ✅ 4.86 MB 全逐位一致 |
| `int8-100` | 双 HP0+HP1 + 4 并发读 @ 100 MHz | 584.43 MiB | 1,739.68 ms | 347.98 ms/step | 2.87 tok/s | 1,752.17 MB/s | 10.20× | ✅ 4.86 MB 全逐位一致 |
| **`fp4-100`** | **双 HP0+HP1 + 4 并发读 @ 100 MHz** | **387.00 MiB** | **1,169.13 ms** | **233.87 ms/step** | **4.28 tok/s** | **1,721.94 MB/s** | **15.17×** | ✅ **4.86 MB 全逐位一致** |

> **口径说明**：上述延迟与速率均由真实硬件 `CYCLES / 实际时钟`（`49,995,000 Hz` 或 `99,990,000 Hz`）换算，不含启动前一次性的 SD→DDR 冷装载与回读校验；`fp4` 为 `FP4 权重 + INT8 LM Head`。

### 核心瓶颈发现（0.6B）
1. **首版最大瓶颈是桥接串行化，而非计算**：单 HP0 单笔桥仅跑出 `171.5 MB/s`；升级双 HP0+HP1 与 4 路在途读后，同 50 MHz 频率下带宽跃升至 `1,144 MB/s`（**6.66× 加速**），再提频至 100 MHz 达 `1,752 MB/s`（INT8 相对旧基线 **10.20×**）。
2. **FP4 量化直接按比例削减 DDR 流量**：镜像缩小 `33.78%`（`584.43 → 387.00 MiB`），每步少读 `207.01 MB`，与双 HP 100 MHz 叠加达到 **`15.17×` 端到端设备加速**（`233.87 ms/step`，`4.28 tok/s`）。
3. **优化后剩余瓶颈**：`fp4-100` 的 `MXU_MAC / RUNNING` 约 `12.68%`、`MXU_STARVE / RUNNING` 约 `19.08%`，单 token 解码仍为访存带宽主导。

---

## 二、核心代码与运行入口索引

### 1. RTL 与硬件适配
- [rtl/zcu102_slice_axi.sv](../rtl/zcu102_slice_axi.sv)：双 HP0+HP1 与 4 路在途读 AXI 桥接模块
- [rtl/vivado2018_adapter.py](../rtl/vivado2018_adapter.py)：Vivado 2018.3 外部只读 SystemVerilog 适配脚本

### 2. 板级驱动、位流构建与实板测试
- [boards/zcu102/linux_transport.c](../boards/zcu102/linux_transport.c)：独占、非缓存、早期 `no-map` 校验的 Linux 内核驱动 `/dev/otpu_linux`
- [boards/zcu102/build_slice.py](../boards/zcu102/build_slice.py) & [boards/zcu102/build_minimal.tcl](../boards/zcu102/build_minimal.tcl)：ZCU102 单 slice 位流构建脚本
- [boards/zcu102/memory_optimization.py](../boards/zcu102/memory_optimization.py) & [boards/zcu102/qwen3_board.py](../boards/zcu102/qwen3_board.py)：Qwen3-0.6B（INT8 / FP4，50 / 100 MHz 双 HP）实板推理与对比入口
- [boards/zcu102/board_bringup.py](../boards/zcu102/board_bringup.py) & [boards/zcu102/linux_selftest.py](../boards/zcu102/linux_selftest.py)：板端预检与 `/dev/otpu_linux` 驱动自检依赖

### 3. 配置与观测验证
- [configs/zcu102-qwen3-d128.toml](../configs/zcu102-qwen3-d128.toml)、[configs/zcu102-qwen3-fp4-board.json](../configs/zcu102-qwen3-fp4-board.json)、[configs/zcu102-qwen3-int8-board.json](../configs/zcu102-qwen3-int8-board.json)
- [tools/observability_report.py](../tools/observability_report.py) & [tests/test_observability_report.py](../tests/test_observability_report.py)：统一 `observability-v1` 报告校验、汇总与单元测试

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_observability_report.py -q
```
