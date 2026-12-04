# Step 8.3d-1：FP4 + INT8 head 实板对照

本次不综合、不改位流、不改驱动、不重启，复用 D128/S1/PAIR=true 的已加载硬件。
新镜像由锁定的 Qwen3-0.6B 原始 checkpoint 按上游 FP4 格式打包，head 保持 INT8，
资产在仓库外的新时间戳目录；原 INT8 成功证据原样保留。

同一短 prompt、5 个输入 token、最多 4 个生成 token、逐位置 prefill，
FP4 独立 greedy 与其自身 ISA 原始 logits 严格逐位对照。
INT8 与 FP4 的 logits 属于量化差异，不要求两种格式互相逐位相等。
性能对比前检查实际处理历史相同；若独立生成分叉，则另做共同输入历史的配对分析，
不能把不同输入的代价变化直接当作量化加速。

板端先检查启动前 no-map、System RAM 排除、驱动逐页检查标记、独占设备、
模块源码版本、固定身份/时钟及 FP4/PAIR capability，再停止并等 WR_IDLE，
装载并完整回读新镜像，最后启动模型；不在 reuse 模式下调用 FPGA Manager 或 insmod。

用原工具 `--vary quantization` 校验两份 board 报告，其他 condition 必须完全一致，
包括真实 Linux 启动标识；条件不符须补跑配对 INT8，不能修改旧报告来通过比较。
implementation_id 保留原基线的历史名称，代表同一硬件执行路径，实际格式看 quantization，
head_format 始终为 int8，CFG_HASH 不变。

记录实际镜像大小、装载/回读时间、prefill/decode 设备周期、主机阶段和 13 项 SNAP 增量，
以设备计数证明实板收益，不用镜像缩小比例代替延迟收益。
单短请求不足以给出强 P95 结论；MXU_IMPL=2 的 blocked 行填充计数缺口仍然存在。
本次不执行 Step 8.3d-2 或 Step 8.4。

## 2026-11-27 验收：通过

完整 28 层 FP4 + INT8 head 已在真实 Ubuntu/ZCU102 上运行，8 个位置、每位置
151936 个 FP32 logits，共 1,215,488 个值、4,861,952 个原始字节，均与 FP4 ISA 黄金结果逐位相同。
PC 独立从原始输出计算 argmax 并核对完整字节，25 项验收检查全部通过。
没有放宽余弦/KL 容差；本任务的板端正确性门槛始终是逐位一致。

固定原始模型 revision 为 `c1899de289a04d12100db370d81485cdf75e47ca`，原始权重 SHA256
`f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b`；
FP4 镜像 SHA256 为 `eed7cfb1595160e3fbfeecd146be482f34b71f48dcd08ab3fae494aa921658c1`。
编译后每程序有 47 条静态 FP4/W4F+PAIR MM 与 35 条 INT8/W8 MM；
INT8 MM 包含 head 以及缓存/attention 等计算，不能把这些静态条数当成参数或时间占比。

两个格式的 8 个实际输入 token 完全一致，embedding/RoPE 文件也逐字节相同，
生成 ID 都是 `[12095,13,576,6722]`，文本都为 ` Paris. The capital`（4 token 截断）。
独立生成没有分叉，所以可直接比较原 8.3c-2 INT8 实板报告，无需补跑或改写它。

位流仍为原验收版本，原始 bit SHA256 为
`99d974297a306b5f3b242d299e82c57ca75c2b8e183662df95044fd7502adebc`，
模块 SHA256 为 `deaea6a6ec68dee61acd792219a254f8084b30d3df0cfc3f5ef27cf346bfcb9c`。
S=1、D=128、MCOLS=2、ACT_ROWS=2、PAIR=true、CFG_HASH=0xC91F5DD6，
Linux 时钟读回仍为 49,995,000 Hz；无综合、布线、位流重载、模块重载、提频或 AXI 修改。
只重新打包权重和编译 ISA 程序，不是重新生成 FPGA 位流。

严格比较确认 `condition` 只有 quantization 从 int8 改为 fp4，其他字段原样一致，
包括 kernel/Python/NumPy、缓存说明、架构、传输方式、实际 Linux 启动标识和 head_format。
16 次新 SNAP 序号从 INT8 的 16 接续为 17～32，自由计数器没有重置，测试期间 Linux 未重启。

## 实板收益：以真实周期和握手事件计算

| 指标 | INT8 | FP4 + INT8 head | 实测变化 |
|---|---:|---:|---|
| 镜像大小 | 612815360 B / 584.43 MiB | 405803520 B / 387.00 MiB | 减少 33.7805%，释放 197.421875 MiB |
| 5 次 prefill 周期合计 | 889335446 | 584215312 | 减少 34.3088% |
| prefill 设备合计 | 17.78849 s | 11.68547 s | **1.52227 倍加速** |
| 3 次 decode 周期合计 | 532214661 | 349631752 | 减少 34.3063% |
| decode 设备均值 | 3.54845 s/step | 2.33111 s/step | **1.52221 倍加速** |
| prefill 板端主机阶段 | 17.98517 s | 11.88264 s | 减少 33.9309% |
| decode 板端主机均值 | 3.57788 s/step | 2.36073 s/step | 减少 34.0187% |
| 8 次 RUN 的 DDR 读量 | 4877377536 B | 3221282816 B | 减少 **33.9546%** |
| 8 次 RUN 的 DDR 写量 | 20000768 B | 20000768 B | 不变 |
| SD → DDR 全镜像写入 | 2.53207 s | 1.69106 s | 单次装载观察 |
| DDR 全幅回读与 SHA | 26.32438 s | 17.46870 s | 单次完整性检查开销 |
| PC → SD 镜像传输 | 13.422 s | 7.188 s | 单次网络/文件搬运，不作设备加速结论 |

加速比 = INT8 周期 / FP4 周期；延迟减少 = 1 − FP4 周期 / INT8 周期，
所以“延迟减少约 34.31%”对应“约 1.52 倍加速”，不要把两种百分比混用。

每个位置都恰好少读 **207,011,840 字节**，与镜像减少量相同；
INT8 每步约读 609.57～609.77 MB，FP4 每步约读 402.56～402.76 MB。
按同一 SNAP 窗口计算，整体读速率约 171.49 → 172.39 MB/s，基本不变。
本次证据与减少权重流量带来的收益相符，没有证明 DDR 峰值带宽或桥接吞吐提升。
收益包含 FP4 编码与现有 PAIR 指令路径的共同作用，未单独消融各自贡献。

FP4 不是整个镜像都减半：head 和部分运行数据仍为 INT8/FP32，另有尺度与缓存开销。
完整模型回读仍保留，装载与校验发生在 RUN 之前，未混入 prefill/decode 设备周期。
FP4 的 PC 准备耗时约 92.516 s，包含重新打包和 ISA 执行，不属于 FPGA 性能。

| 位置 | 阶段 | INT8 周期 | FP4 周期 |
|---:|---|---:|---:|
| 0 | prefill | 178008401 | 116848447 |
| 1 | prefill | 178022607 | 116916819 |
| 2 | prefill | 177870075 | 116793448 |
| 3 | prefill | 177951751 | 116880983 |
| 4 | prefill | 177482612 | 116775615 |
| 5 | decode | 177457360 | 116573218 |
| 6 | decode | 177419439 | 116543865 |
| 7 | decode | 177337862 | 116514669 |

## 13 项计数器：剩余问题仍需测量

以下为 8 个一致 SNAP 窗口的增量之和；各项可重叠，不能相加成独占耗时。

| 项目 | INT8 | FP4 | 单位/含义 |
|---|---:|---:|---|
| UPTIME | 1421941810 | 934207169 | 窗口周期，含主机轮询间隙 |
| RUNNING | 1421550107 | 933847064 | 真实 RUN 周期 |
| MXU_BUSY | 1421510707 | 933807664 | MXU 持有指令，含等待/排空 |
| MXU_MAC | 37486464 | 23723904 | 消费权重块的活动周期 |
| VPU_BUSY | 2950713 | 3203430 | 向量单元忙周期 |
| QNT_BUSY | 12141107 | 12269519 | 量化单元忙周期 |
| DMA_BUSY | 6394820 | 6472145 | 独立 DMA 单元忙周期，不含所有 MXU 权重读 |
| TMEM_DENY | 9126756 | 9204933 | TMEM 仲裁未获准周期 |
| DRAM_RD | 76209024 | 50332544 | 64 字节读事件 |
| DRAM_WR | 312512 | 312512 | 64 字节写事件 |
| DRAM_WAIT | 11794235 | 11872930 | 请求接受端回压周期 |
| INSTR | 88440 | 97400 | 指令退休事件 |
| MXU_STARVE | 186481498 | 247846093 | 流式权重 FIFO 为空周期 |

每步动态指令从 11055 增至 12175（约多 10.13%），但真实运行更快，说明软件指令数不能代替硬件延迟。
MXU_BUSY/RUNNING 仍约 99.996%；STARVE 的绝对周期反而增加，
其占比从 13.1182% 升至 26.5403%，不能说量化让所有等待都改善。
MXU_IMPL=2 的“FIFO 非空、但整行尚未就绪”blocked 时间没有单独计入 STARVE，
因此剩余耗时仍不能直接拆成纯计算与全部访存等待。
这些数据为后续测量提供依据，本次没有开展 Step 8.3d-2 的桥接/频率优化。

## 量化差异与板端正确性分别判断

FP4 板端与 FP4 ISA 严格逐位相同，不代表 FP4 与 INT8 数值或质量无损相同。
同输入历史下，跨量化的全部 8 个位置 Top-1 一致率为 7/8；
首位置只有短前缀 `The`，INT8 argmax=14582、FP4 argmax=25，余弦约 0.41326、KL(INT8→FP4)约 2.02723。
全部位置平均 KL 约 0.33578，采样位置 4～7 的 argmax 则全部相同，最终这 4 个生成 token 一致。

| 位置 | INT8→FP4 logits 余弦 | KL(INT8→FP4) | Top-1 相同 |
|---:|---:|---:|---|
| 0 | 0.413265 | 2.027228 | 否 |
| 1 | 0.956202 | 0.062855 | 是 |
| 2 | 0.925028 | 0.193785 | 是 |
| 3 | 0.970911 | 0.068372 | 是 |
| 4 | 0.976833 | 0.164906 | 是 |
| 5 | 0.973652 | 0.033317 | 是 |
| 6 | 0.968237 | 0.073430 | 是 |
| 7 | 0.964942 | 0.062328 | 是 |

这是应保留的量化质量观察，不是放宽板端逐位门槛的理由；
未开展其他提示词、长文本或大语料质量评估，不能据单例输出相同推断整体质量相同。

## 复现、报告与独立检查

PC 仓库根目录实际执行（退出码 0）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
.\.venv\Scripts\python.exe boards/zcu102/qwen3_board.py --prepare --config configs/zcu102-qwen3-fp4-board.json
```

板上实际命令（成功返回 passed: true，无重启/重烧/重载模块，密码只在用户终端输入）：

```bash
cd ~/opentpu-qwen3/20261127T003004133826Z
sudo python3 qwen3_board.py --run .
```

PC 输出根目录为 `D:/workspace/moe_lab/output/zcu102-qwen3-fp4-board/20261127T003004133826Z/`：

- `formal-fp4/report.json`：原始 FP4 observability-v1 字段、量化收益及独立验收清单。
- `formal-comparison/report.json`：与原 INT8 实板报告、仅允许 quantization 变化的正式工具比较。
- `board-evidence/run-20220909T192552726081Z/`：板端报告原件、8 份原始 logits、装载与运行记录。
- `quantization-benefits.json`：逐位置/阶段的周期、DDR 流量与跨量化数值差异。
- `acceptance.json`：25 项实板与同条件独立检查全部通过；新 SNAP 为 17～32，原 INT8 原件哈希未改变。
- `payload/reference.json`、`payload/position-*-golden.bin`：FP4 ISA 黄金结果与输入/程序。
- `fp4-preflight.json`：实际指令的 W4F+PAIR/W8 格式核验。
- `int8-regression.json`：共享脚本的 INT8 软件回归，8 个位置程序和原始 logits 与旧黄金结果完全相同，退出码 0，未重跑 INT8 板端。

实际正式比较命令（退出码 0）：

```powershell
.\.venv\Scripts\python.exe tools/observability_report.py D:/workspace/moe_lab/output/zcu102-qwen3-board/20261127T000245921479Z/board-evidence/run-20220909T185819394986Z/report.json D:/workspace/moe_lab/output/zcu102-qwen3-fp4-board/20261127T003004133826Z/formal-fp4/report.json --vary quantization --output D:/workspace/moe_lab/output/zcu102-qwen3-fp4-board/20261127T003004133826Z/formal-comparison
```

所有原始 board 字段和 INT8 历史证据原样保留，衍生比较另存新文件，未为了通过工具改写条件。
source/config/image/module/bit/program/input 均有 SHA 指纹，上游 1173 个文件完全不变。
源码改动仅共享执行脚本、新 FP4 配置和本文，未改驱动、RTL 或原 INT8 配置。
板端墙钟仍为 2022 年，原始目录名保留，按 PC 日期/启动标识追踪；性能用硬件周期或单调计时。

本次只有一个短 prompt、每格式一份实板请求和 3 个 decode 步，不能给出强 P95/长期稳定性结论。
测试结束后 RUN 已停止，模块、位流和新 FP4 DDR 数据保留，设备未自动重启。
未做 Step 8.3d-2 或 Step 8.4，下一步由用户审查后另行安排。
