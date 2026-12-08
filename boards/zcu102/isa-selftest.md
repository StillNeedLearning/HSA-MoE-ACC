# D128 最小 ISA 实板验证（Step 8.3b-2）

本入口仅用于 JTAG 冷启动、无 Linux 的停核测试，不是 Linux 驱动。
先让 Ubuntu 正常关机，断电切换至 JTAG 启动模式后上电；脚本检查启动模式寄存器，
拒绝在其他启动模式下复位或烧录。不得在运行中的 Linux 下绕过此检查。

使用已验收的 D128 位流与其硬件导出重新生成 FSBL；只复用 Step 8.2 的 AR72113
源码修补和 DDR 初始化成功停核方法，不复用旧 ELF。生成内容全部在仓库外。
FSBL 在 OCM 执行并在引导介质处理前停下；确认所有 A53/R5 停止后才访问测试内存。

## 测试内容

- LD/ST：35 个 FP32 字，跨 64 字节通道边界，输出偏移 4 字节，核对部分写掩码。
- VADD：128 个固定 FP32 元素，验证双输入加载、VPU 运算及输出写回。
- QACT + INT8 MM：2 行激活、2 个 D128 块、5 个输出列，带缩放与块偏移。
- 每项重复两次，每次重载镜像和程序；比较完整 16 KiB 镜像，包含输出保护字节。
- 每次 LOAD 完成后取 before SNAP；RUN 后等待 HALTED、WR_IDLE，再取 after SNAP 和输出。

两个逻辑 DDR 通道以 64 字节交错，分别映射至 0x20000000、0x40000000；
每次只使用各通道起始 8 KiB，指令逻辑地址为 0x3000。禁止写入 PMU 保留区。
直接 DAP 物理内存访问不经过 CPU 缓存；裸机无其他处理器并发访问。

## 复现

在仓库根目录运行（使用项目虚拟环境）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
.\.venv\Scripts\python.exe boards/zcu102/isa_selftest.py --prepare-only
# 外部准备目录由上一条输出给出；确认冷启动为 JTAG 模式后：
.\.venv\Scripts\python.exe boards/zcu102/isa_selftest.py --execute D:/workspace/moe_lab/output/zcu102-isa-selftest/<准备目录> --jtag-cold-boot-confirmed
```

输出报告须同时满足逐位一致、真实完成状态、CYCLES > 0、SNAP 一致且现有汇总工具校验成功。
任何异常都保留失败目录，不继续下一项；停止 RUN 并等待 WR_IDLE，无法确认时不再写 DDR。
不会写 Flash，不自动启动 Linux，不声称验证完整 Qwen 模型。

## 测量解释

CYCLES 是设备单次 RUN 的真实周期；49.9950025 MHz 来自已验收工程配置，未做示波器校准。
SNAP 的 UPTIME 窗口包含 JTAG 读寄存器及轮询空隙，因此窗口带宽不代表 DDR 峰值。
报告的模型、token、prefill 字段仅为 observability-v1 必需的明确占位，不能当成语言模型性能。
## 2026-11-26 实板验收记录

**通过**：3 项各重复 2 次，共 6 次 RUN；每次完整 16,384 字节与 ISA 模拟器逐位一致，
包括未写区域、输出前后保护字节和程序字节。不是仅比较浮点误差或挑选部分输出。

| 测试 | 第一次 CYCLES | 第二次 CYCLES | 设备时间范围（微秒） | 每次动态指令数 |
|---|---:|---:|---:|---:|
| LD/ST 拷贝 | 166 | 172 | 3.3203～3.4403 | 3 |
| FP32 向量加法 | 534 | 551 | 10.6811～11.0211 | 5 |
| QACT + INT8 MM | 1126 | 1138 | 22.5223～22.7623 | 5 |

这里的时间由实测周期除以工程时钟换算，不包括 JTAG 输入写入和输出读取，
也不代表端到端推理时间。两次结果数据完全一致而周期略有波动，符合共享 DDR 通路的运行特点。

确认 JTAG 启动寄存器为 0，四个 A53 与可见 R5 均停止或处于复位；
新 FSBL 到达 0x44445231 停核标记，新硬件导出与 ELF 已锁定哈希。
运行时 REGMAP=5、CORE_KHZ=49995、BUILD_ID=0xB183B001、CFG_HASH=0xC91F5DD6，
每次输出读取前均通过 HALTED 和 WR_IDLE 检查；SCRATCH 恢复，JTAG 频率恢复至 15 MHz。
板卡保持裸机停核状态，脚本没有启动 Ubuntu；恢复 SD 启动须关电切回原启动模式后上电。

每次采集 13 个自由计数器，12 个 SNAP 的序号为 1～12，读取前后序号均一致。
例如 INT8 MM 首次 RUN：RUNNING=1126、MXU_BUSY=1080、MXU_MAC=10、QNT_BUSY=150、
DMA_BUSY=766、MXU_STARVE=70，DRAM_RD=56、DRAM_WR=1（均为该窗口增量）。
这些忙碌计数可以重叠，不可相加作为总周期；MXU_MAC 是上游定义的活动计数，不能直接当成 MAC 次数。
DRAM_RD/WR 按 64 字节请求计数，包含协议粒度和读放大，不能等同有效算子负载字节。
小算子的装载、流水线启动和等待占比较高，不能据此给完整 Qwen 模型下瓶颈结论。

实际执行命令（仓库根目录）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
.\.venv\Scripts\python.exe boards/zcu102/isa_selftest.py --prepare-only
# 本次准备目录：20261126T153338270005Z；退出码 0
.\.venv\Scripts\python.exe boards/zcu102/isa_selftest.py --execute D:/workspace/moe_lab/output/zcu102-isa-selftest/20261126T153338270005Z --jtag-cold-boot-confirmed
# 退出码 0；XSCT 子进程退出码 0；硬件流程约 65.563 秒
.\.venv\Scripts\python.exe tools/observability_report.py D:/workspace/moe_lab/output/zcu102-isa-selftest/20261126T153448887684Z/report.json --output D:/workspace/moe_lab/output/zcu102-isa-selftest/20261126T153448887684Z/validation-independent
```

正式报告：`D:/workspace/moe_lab/output/zcu102-isa-selftest/20261126T153448887684Z/report.json`，
`passed: true`，`evidence: board`，自动校验退出码 0；同目录保留原始 TSV、六份实际输出、
六份输入写入回读、完整硬件日志、上游前后指纹和汇总报告。
上游共 1173 个文件前后哈希一致，未烧 Flash，未跑模型，未重新综合。

首次连接因目标枚举尚未完成而停止：
`D:/workspace/moe_lab/output/zcu102-isa-selftest/20261126T153239973754Z/report.json`，
退出码 1、`passed: false`；该次未烧录、未写 DDR。已加入最多 10 秒的目标发现等待，
在新准备目录重新生成和锁定资产后完成上述验收，旧目录未覆盖。
SDK 的 XSCT 批处理即使 Tcl 报错也可能返回 0，所以必须同时检查 TSV 的 passed 和 Python 最终退出码。

补记本文发生在实测之后；报告中的源码副本保留实测时的版本。
后续完整复现请从 `--prepare-only` 开始生成新目录；旧准备目录的文件锁会拒绝仓库文件变更。
本次证明最小 DMA/VPU/量化/MXU 通路正确，尚未证明完整 ISA 覆盖、长期稳定性、Linux 驱动或 Qwen 单层/整网推理。
