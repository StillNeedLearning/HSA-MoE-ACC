# Qwen3-0.6B INT8 实板基线（Step 8.3c-2）

固定提示词 `The capital of France is`，输入 ID 为 `[785,6722,315,9625,374]`，
greedy 最多生成 4 个 token。首版逐 token prefill，最多执行 5 次 prefill、3 次 decode，
最后采样的 token 不再反馈，EOS 提前停止。

PC 使用已锁定的 D128/S1 配置、584 MiB INT8 镜像和原始 embedding/RoPE，
以持久 ISA 模拟器逐位置运行完整 28 层，保留程序、主机输入与全部原始 logits。
板端按相同历史运行，但每次从真实 logits 独立 argmax；只有生成 ID 与预期相同才继续，
因此不会在板端分歧后继续硬喂预先选好的 token。

所有资产及报告在仓库外，source/config/provenance 留在仓库；不改上游，不下载新模型。
镜像经 SSH 到 SD 卡单独记录时间，再以 16 MiB 分块写入预留 DDR，完整回读 SHA256；
镜像校验会预热 SD 页缓存，所以 SD→DDR 数据不能称为冷 SD 读取速度。
先测首个 16 MiB 写入与回读，随后完整装载，二者分开记录。

冷启动必须重新检查启动前的 no-map、System RAM 排除情况和模块内逐页线性映射检查，
再通过 FPGA Manager 加载原位流、insmod 原验收模块，验证所有固定身份与接口参数。
复用 Step8.3c-1 的非缓存 /dev/otpu_linux，正常写入必须先 CTRL=0/WR_IDLE；
RUN 后输出依次 HALTED → WR_IDLE → 非缓存读回，不使用 /dev/mem 或裸机 psu_init。

每个 token 分别计时：主机输入写入、程序写入、LOAD、RUN 主机等待、logits 读回/校验，
另记 CYCLES 和 13 项 before/after 一致 SNAP。设备时间只由真实周期和时钟换算。
prefill_host_ms 覆盖板端准备第一位置至首个生成 token 采样，包含该阶段主机开销；
decode_step_ms 每次覆盖主机准备至采样。没有真实 PC 流式请求，TTFT 和 PC token 间隔留 null。
忙碌计数可重叠，不相加；静态指令构成不是逐算子实测延迟；窗口带宽不是 DDR 峰值。

验收必须每个执行位置完整 logits 字节相同、greedy token 一致、所有结束/计数器检查通过，
同时模型 revision、原始权重 SHA、镜像 SHA、配置/程序/输入/源码指纹可追溯。
超时、错误或首处位差立即停止，保留原始证据，不放宽逐位门槛。

PC 入口：项目虚拟环境执行 `boards/zcu102/qwen3_board.py --prepare`，
其生成黄金结果并打包/传输；板端由用户在自己的终端执行生成的 sudo 命令，
不向脚本传密码，不复制 SSH 配置或密钥，不自动重启。

## 2026-11-27 验收结果：通过

真实 ZCU102 Ubuntu 22.04.1 / Linux 5.15.0-1015-xilinx-zynqmp 上，完整 28 层 INT8 模型
执行了 5 个 prompt 位置和 3 个 decode 位置，8 份完整词表 logits 全部逐位一致。
每份 151936 个 FP32 值，共比较 1,215,488 个值、4,861,952 个原始字节，未使用误差容限。
PC 又从原始输出独立计算 argmax，确认生成 ID 为 `[12095,13,576,6722]`，
生成内容是 ` Paris. The capital`，按 4 token 上限截断；拼接后为：

```text
The capital of France is Paris. The capital
```

模型为 `Qwen/Qwen3-0.6B`，revision `c1899de289a04d12100db370d81485cdf75e47ca`，
原 safetensors SHA256 `f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b`，
INT8 镜像 SHA256 `0473a21483a1cc632cebc77b32ce9e3046827143061b036bddba958fc3ab2121`。
上下文配置 128，但本次实际只处理 8 个输入位置；image rows=2，实际 prefill chunk=1。
固定硬件 S=1、D=128、MCOLS=2、ACT_ROWS=2、MXU_IMPL=2、MXU_CL=16，
REGMAP=5、BUILD_ID=0xB183B001、CFG_HASH=0xC91F5DD6，Linux 时钟读回 49,995,000 Hz。

冷启动时 PL/模块均未加载，本次先通过 FPGA Manager 重新加载验收位流，再 insmod 原验收模块。
所有 no-map/普通 System RAM 排除/驱动逐页检查通过后，才写模型或发出 LOAD/RUN。
测试前后 Linux 启动标识相同，测试后 SSH 正常、FPGA Manager 为 operating；
最后 RUN 已停止，模块与 DDR 模型数据保留，不自动重启。

## 装载与执行时间分开看

| 项目 | 实测 | 测量含义 |
|---|---:|---|
| PC ISA 黄金准备 | 48.875 s | 正确性准备成本，不是 FPGA 延迟，也不是优化过的 CPU 推理基准 |
| PC → SD 镜像传输 | 13.422 s | 612,815,360 字节，传输后 SHA256 一致 |
| 板端 SD 镜像 SHA 校验 | 8.379 s | 不计入 RUN；此操作预热 SD 页缓存 |
| 首个 16 MiB 写入 / 回读 | 0.054 / 0.546 s | 装载前独立通道测速，后续全幅装载重新写入该区域 |
| SD → DDR 全幅写入 | 2.532 s | 约 242.02 MB/s 的应用层装载速度，SD 页缓存已热 |
| DDR 全幅回读与 SHA 校验 | 26.324 s | 约 23.28 MB/s，含保守 32 位非缓存读、内核/用户复制和哈希 |
| prefill 设备合计（5 RUN） | 17.7885 s | 889,335,446 个真实周期之和 |
| prefill 板端主机阶段 | 17.9852 s | 输入准备到首个生成 token，含主机控制和前缀结果校验 |
| decode 设备均值（3 RUN） | 3.54845 s/step | 设备周期均值，不含装载/输出读取 |
| decode 板端主机均值 | 3.57788 s/step | 输入准备至实际 argmax，含程序/输出处理 |
| 板端采样间隔均值 | 3.59223 s | 额外含日志/中间结果落盘等间隙，不是 PC 流式 token 间隔 |

MB/s 为十进制；镜像为约 584.43 MiB。一次冷装载的完整读回开销较大，
但它发生在推理前，不应摊进每个 token 的硬件周期；当前验收保留这项完整性检查。
没有跨 PC/PS 相减时间戳，也没有把上述不同时钟域的耗时拼成虚构的 TTFT。
每个位置还单独保存主机输入、程序写入、LOAD、主机等 RUN、logits 读回耗时。
平均主机输入写入约 0.649 ms，完整 logits 读回约 18.434 ms。

| 位置 | 阶段 | 实测 CYCLES | 设备 ms | greedy argmax |
|---:|---|---:|---:|---:|
| 0 | prefill | 178008401 | 3560.5241 | 14582 |
| 1 | prefill | 178022607 | 3560.8082 | 315 |
| 2 | prefill | 177870075 | 3557.7573 | 279 |
| 3 | prefill | 177951751 | 3559.3910 | 374 |
| 4 | prefill，开始生成 | 177482612 | 3550.0072 | 12095 |
| 5 | decode | 177457360 | 3549.5022 | 13 |
| 6 | decode | 177419439 | 3548.7437 | 576 |
| 7 | decode | 177337862 | 3547.1120 | 6722 |

## 13 项真实计数器与解释

16 次 SNAP 序号 1～16 均一致，全部来自同一启动；每次 RUNNING 增量等于 CYCLES，
INSTR 增量和 ICOUNT 均为 11055。每个程序静态 444 条指令，LOOP 展开后的动态数才是 11055。
以下为 8 个 RUN 窗口增量之和；比例分母为 RUNNING 合计 1,421,550,107 周期。
正式汇总工具的窗口利用率以 UPTIME 为分母，两种分母须区分。

| 计数器 | 合计增量 | 占 RUNNING / 单位 |
|---|---:|---|
| UPTIME | 1421941810 | SNAP 窗口周期，含少量主机控制间隙 |
| RUNNING | 1421550107 | 真实 RUN 周期 |
| MXU_BUSY | 1421510707 | 99.99723% |
| MXU_MAC | 37486464 | 2.63701%，权重块消费活动 |
| VPU_BUSY | 2950713 | 0.20757% |
| QNT_BUSY | 12141107 | 0.85408% |
| DMA_BUSY | 6394820 | 0.44985%，仅独立 DMA 指令单元 |
| TMEM_DENY | 9126756 | 0.64203%，TMEM 请求未获准 |
| DRAM_RD | 76209024 | 64 字节读事件 |
| DRAM_WR | 312512 | 64 字节写事件 |
| DRAM_WAIT | 11794235 | 0.82967%，请求接受端回压 |
| INSTR | 88440 | 指令退休事件 |
| MXU_STARVE | 186481498 | 13.11818%，流式权重 FIFO 为空 |

每步 DRAM_RD 对应约 609.57～609.77 MB，SNAP 窗口读速率平均约 171.49 MB/s。
这些是读请求/握手粒度的流量，不是模型有效参数字节数或 DDR 物理峰值。
独立 DMA_BUSY 很低不等于所有权重搬运很少：MXU 自己的权重读也进入 DRAM_RD。

**重要测量缺口**：依据固定上游 `docs/observability.md`，MXU_IMPL=2 的脉动阵列
必须先等一行权重块进入 FIFO，FIFO 有部分数据但尚不能消费时属于 blocked（Q 行的 mb），
当前 13 项计数器没有单独导出这一项。MXU_STARVE 因此不能覆盖全部等存储时间，
也不能把 `MXU_BUSY - MXU_MAC - MXU_STARVE` 直接当成纯计算或尾处理。
MXU_MAC 是消费权重块的活动，不是所有 DSP 的运算次数或计算资源利用率。

## 给算子/存储优化同学的首轮建议

1. **先拆 MXU 数据流的等待来源。** MXU 几乎全程忙，消费活动只有约 2.64%，
   这是最值得继续定位的通路；下一轮导出 MXU blocked/行填充、尾处理或命令级 trace，
   才能区分算术、供数和排空，当前不能给出它们的独占时间饼图。
2. **评估 native→AXI 的突发、合并和读并发。** 当前两虚拟通道共用一个 HP0，
   桥接保持单次传输和保守 outstanding。每 token 约 610 MB 读流量使权重流送值得关注；
   128 位、49.995 MHz 的 HP0 连接理想连续数据上限约 799.92 MB/s，
   当前窗口读速率约 171.49 MB/s，但这不能单独证明 DDR 已饱和、瓶颈必在桥接或必能提速多少。
3. **评估两行 prefill 的权重复用。** 本次为了逐位置完整 logits 验收，5 个前缀分别跑整网和 LM head；
   ACT_ROWS=2 已存在，后续可比较两行处理以及只计算必要位置 head，须另做逐位验证。
4. **主机小输入与 VPU 算术暂不列首位。** 输入约 0.65 ms、输出约 18.43 ms，相对设备约 3550 ms 较小；
   VPU_BUSY 约 0.21%，应先排查 MXU 路径，而不是仅按静态 VOP 指令较多就优先优化 VPU。
5. **将冷启动完整性检查与稳态测量分开。** 26.3 s 全幅回读是首版验收策略的成本；
   后续重复性能测试可评估已验证的装载复用策略，当前没有删除检查或放宽安全门禁。

上述为基于一次短请求的优化候选，尚未实施 RTL 优化或完成因果消融；
未提供逐层/逐算子的独占耗时，也不对单请求、3 个 decode 步的 P95 作统计结论。

## 复现命令、证据与边界

PC 仓库根目录实际执行（退出码 0）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
.\.venv\Scripts\python.exe boards/zcu102/qwen3_board.py --prepare
```

板端用户在自己的终端执行（成功返回 passed: true，密码未进入脚本/日志）：

```bash
cd ~/opentpu-qwen3/20261127T000245921479Z
sudo python3 qwen3_board.py --run .
```

复现时若模块已加载，先确认无人占用设备并正常卸载本项目模块；入口拒绝带着旧模块重新配置 PL。
原模型镜像在板端 `/home/ubuntu/opentpu-qwen3/model-assets/` 以 SHA 命名，缓存命中时仍核验 SHA。
PC 输出根目录为 `D:/workspace/moe_lab/output/zcu102-qwen3-board/20261127T000245921479Z/`：

- `formal/report.json`：含全部原始 board 字段、瓶颈分析和独立验收清单的 observability-v1 正式报告。
- `board-evidence/run-20220909T185819394986Z/report.json`：板端报告原件；同目录含 8 份原始 logits 和阶段数据。
- `payload/reference.json`、`position-*-golden.bin`：PC 原始 ISA 黄金结果及其输入/程序。
- `model-transfer.json`：PC→SD 搬运测量；`bottleneck-analysis.json`：计数器衍生分析。
- `acceptance.json`：25 项独立检查全部通过；`formal-validation/report.json`：现有工具独立校验通过。

正式报告的原始 board 字段未改写，原件 SHA256 另存于 postprocessing/验收清单。
PC 实际校验命令（退出码 0）：

```powershell
.\.venv\Scripts\python.exe tools/observability_report.py D:/workspace/moe_lab/output/zcu102-qwen3-board/20261127T000245921479Z/formal/report.json --output D:/workspace/moe_lab/output/zcu102-qwen3-board/20261127T000245921479Z/formal-validation
```

原始权重、镜像、输入、程序、配置、模块、位流和执行源码均有 SHA 指纹；
上游 1173 个文件前后完全一致，未修改 third_party，未写 Flash，未提交或推送。
板卡墙钟仍是 2022 年，所以保留板端原始目录名，以 PC 日期、启动标识和实际流程追踪顺序；
所有性能计算采用本机单调计时或硬件周期，不使用该墙钟日期。
文档在实测后补齐，执行时的脚本副本和 manifest 原样保留。

本次完成 **Step 8.3c-2 INT8 短文本实板验证**，未运行 FP4、长上下文、长期压力或其他提示词，
未新增完整模型硬件 trace，也未进入 Step 8.4。
