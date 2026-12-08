# Qwen3-0.6B 正式软件基线复现：INT8 与 FP4＋INT8 head

日期：2026-11-24。范围：ROADMAP Step 5；只做 ISA 软件正确性、量化差异和指令统计，不包含 Step 6 的板级测量口径或硬件性能。

## 1. 结果与结论范围

在同一权重版本、提示词、硬件配置和共同输入历史下，FP4＋INT8 head 的模型镜像从 **585.06 MiB 减少到 387.64 MiB，减少 33.744%**。两条短提示词的自由生成均与 INT8 有差异，不能把镜像缩小理解为模型质量不变。

按上游 `tools/validate.py` 的**每种格式汇总全部提示词、按预测位置加权**口径，两种格式的对应量化参考门禁均通过。新报告 `passed=true`、`completed=true`，退出码 0。

**单样本限制：FP4 的 B 提示词若单独套用同一门禁，Top-1 为 75%，KL 也超限；这个结果没有被汇总结果抹去。** 因此，本报告不能说明每条输入都能通过量化参考门禁，更不是模型质量评测结论。

## 2. 固定资产和环境

| 项目 | 锁定内容 |
|---|---|
| 模型 ID | `Qwen/Qwen3-0.6B` |
| 模型 revision | `c1899de289a04d12100db370d81485cdf75e47ca` |
| 原始权重 SHA256 | `f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b` |
| 资产清单 | `configs/qwen3-0.6b-assets.lock.json` |
| 原始权重 | BF16 checkpoint，9 个选定资产文件合计 1,519,207,673 B |
| 模型路径 | `D:\workspace\moe_lab\model_assets\Qwen3-0.6B\c1899de289a04d12100db370d81485cdf75e47ca` |
| Python / PyTorch | 3.12.7 / 2.5.1+cu121；实际计算在 CPU |
| NumPy / transformers | 1.26.4 / 4.57.6 |
| safetensors / psutil | 0.8.0 / 5.9.0 |

每次运行重新检查锁定文件的大小和哈希，并记录模型、输入、环境、源文件指纹及 Git 状态。权重、量化缓存和镜像缓存均位于 Git 仓库外；`output/` 内仅存结果、日志、logits 和实验指纹，不纳入 Git。

## 3. 公共配置：只改变权重格式

| 配置 | 两种模式相同 |
|---|---|
| S / D / MCOLS / LANES | 1 / 128 / 8 / 16 |
| WG / PAIR / SEQ_WC | 1 / false / false |
| TMEM | 65,536 个 32 位字 |
| 上下文容量 | 128 token |
| prefill rows / chunk | 3 / 3 |
| 模拟 DDR 容量 | 两种均固定为 1,073,741,824 B（1 GiB） |
| 输出头格式 | 两种均为 INT8 |
| 激活 | 上游 INT8 QACT |
| 采样 | greedy；不采样温度、不启用对话模板、不额外添加特殊 token |
| CPU 线程 / 量化构建任务 | 2 / 1 |

INT8 模式的矩阵权重使用 `int8`；低比特模式使用上游 `fp4`，不是 `int4` 或 `nvfp4`。尺度、对齐、INT8 head、KV、工作区等都占空间，所以“4-bit”不意味着整个镜像减半。

两种模式的完整 `Config` 已逐字段比较一致。特意按 INT8 镜像确定共同 DDR 容量，没有让 FP4 自动获得另一个内存配置。`PAIR=false` 同样保持一致，本轮不是寻找 FP4 最优硬件配置的实验。

## 4. 输入与两种对比方式

| 样本 | 固定提示词 | Token IDs | 最多生成 |
|---|---|---|---:|
| A | `The capital of France is` | `[785,6722,315,9625,374]` | 8 |
| B | `Water boils at` | `[28253,88955,518]` | 4 |

A 的 prefill 实际分为 `[3,2]`，B 为 `[3]`；遇到 EOS 可提前停止，本次两种格式均到达步数上限。

**自由生成**让每种格式反馈自己选出的 token，用来观察用户实际会看到的文本。一旦选择不同，后续历史也会不同，不能继续把自由路径的 logits 差异直接归因为单步量化误差。

**共同历史比较**固定使用 INT8 生成的历史：提示词加上生成序列，但不把最后一个尚未消费的 token 再输入。FP4、HF FP32 和各格式的量化参考均在这份历史上计算。A 共比较 8 个预测位置，B 共比较 4 个位置。两种 ISA 的共同历史 logits 形状分别相同。

## 5. 镜像大小

| 模式 | 实际镜像 B | 实际镜像 MiB | 模拟 DDR 分配 |
|---|---:|---:|---:|
| INT8 | 613,476,864 | 585.0571 | 1 GiB |
| FP4＋INT8 head | 406,465,024 | 387.6353 | 1 GiB |
| 减少 | 207,011,840 | 197.4219 | 分配不变 |

减少比例为 `(613476864 - 406465024) / 613476864 = 33.7440%`。这是布局中的镜像字节数，不是原始 checkpoint 大小、进程内存或已验证的 ZCU102 可部署容量。

## 6. 实际自由生成

表内为生成部分，与提示词拼接阅读；B 在 4 个 token 后截断，没有继续输出单位。

| 样本 | INT8 | FP4＋INT8 head | 首次分歧 |
|---|---|---|---|
| A | ` Paris. The capital of Italy is Rome` | ` Paris. The capital of France is Paris` | 第 6 个生成 token |
| B | ` 100` | ` 353` | 第 2 个生成 token |

两条序列长度均保持 8／4，但都不是完全一致。本轮样本太少，未测困惑度或任务准确率，不能据此估计平均质量损失。

## 7. 相同历史下的 logits 差异

以下 KL 方向为 `KL(INT8 || FP4)`；Top-1 指每个相同历史位置的最大分数 token 是否相同，与独立生成整段是否一致不同。

| 样本 | 最低余弦 | 平均 KL | Top-1 一致率 | 最后位置 greedy |
|---|---:|---:|---:|---|
| A | 0.934143 | 0.088491 | 87.5%（7/8） | 一致 |
| B | 0.744108 | 0.282276 | 75%（3/4） | 一致 |

例如 A 在共同历史里已给定 `Italy`，两种格式最后都选择 `Rome`；自由生成的 FP4 自己选择了 `France`，其后自然得到另一段文本。这正是需要分开报告两种对比方式的原因。

对 HF FP32 的共同历史平均 KL：

| 样本 | INT8 | FP4＋INT8 head |
|---|---:|---:|
| A | 0.012774 | 0.075653 |
| B | 0.033450 | 0.231483 |

这些是量化与原始模型之间的差异观测，不是 ISA 实现正确性的唯一门槛。

## 8. 对应量化参考的正确性门禁

使用固定上游 `tools/validate.py` 的 `Golden`，对每种格式分别设置相同权重格式及 INT8 head；先执行无噪声参考，再执行固定的 1-ULP 嵌入扰动参考，测量舍入底噪。

正式条件：

```text
对同一格式，合并 A、B 的全部预测位置（8 + 4 = 12）：
mean KL(Golden || ISA) <= max(3 * mean floor KL, 1e-3)
Top-1 agreement >= 0.8
```

这与上游 `summary()` 按位置加权、`report()` 汇总验收的方式一致，不是给 A、B 的平均值各赋一半权重。全部输出有限、相同架构、输出头格式与指令统计核对也必须通过。

| 格式 | 位置数 | 平均 KL | 底噪平均 KL | 允许上限 | Top-1 | 汇总结果 |
|---|---:|---:|---:|---:|---:|---|
| INT8 | 12 | 0.006151 | 0.005583 | 0.016750 | 100% | PASS |
| FP4＋INT8 head | 12 | 0.006932 | 0.003674 | 0.011021 | 91.67%（11/12） | PASS |

**必须同时保留的单样本结果：** FP4 B 的平均 KL 为 0.013847，单样本门限为 0.007292，Top-1 为 75%，`per_prompt_gate_pass=false`。FP4 A 和 INT8 两条样本单独均通过。汇总通过不能用于声称 FP4 B 已单独通过，也不能排除其他输入出现更大偏差。

初版脚本误把每条提示词分别设为正式门禁，导致初次报告退出码 1。核对上游后，只纠正汇总粒度，常数 3、1e-3 和 0.8、输入与模型输出均未改变；原失败报告保留。后续复核 FP4 B 的逐 token 与分块路径逐位一致，排除了该样本中“分块与逐步执行不一致”的原因，但没有进一步归因全部数值差异。

## 9. 指令统计：相同工作量下比较

动态值为 ISA 真正执行的指令总数，包含 LOOP 迭代。INT8 自由路径本身就是共同历史；FP4 取 `common_*` 路径与之对比，**不把 FP4 为对比而额外执行的自由路径叠加进总数**。

| 样本与阶段 | INT8 动态指令 | FP4 动态指令 |
|---|---:|---:|
| A prefill，2 次运行 | 36,122 | 38,362 |
| A decode，7 次运行 | 77,385 | 85,225 |
| A 合计 | 113,507 | 123,587 |
| B prefill，1 次运行 | 20,491 | 21,611 |
| B decode，3 次运行 | 33,165 | 36,525 |
| B 合计 | 53,656 | 58,136 |

采样 8／4 个 token 只需反馈其中 7／3 个 token，因此 decode 运行数不是 8／4。

A 的每次 decode 所提交程序的静态指令构成一致：

| 项目 | INT8 | FP4＋INT8 head |
|---|---:|---:|
| MM | 70 | 82 |
| QACT | 28 | 32 |
| VOP | 290 | 314 |
| 全部静态指令 | 444 | 484 |
| 实际执行指令总数 | 11,055 | 12,175 |

静态计数没有展开循环；这里静态差 40、动态差 1120，数值上为 `28 × 40`。报告还保存每次运行的静态 opcode 计数、程序 SHA256 去重目录和动态总数，并与 Engine 自身统计核对一致。

这些不是动态逐 opcode 分类，也不是计算周期。本配置下 FP4 的指令更多、镜像更小；无法据此断言 FPGA 会更快或更慢。

## 10. 运行方法与证据

在正式仓库根目录，使用已经配置好的项目虚拟环境：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
& '.\.venv\Scripts\python.exe' tools/qwen3_quant_compare.py
```

默认完全离线，先核对资产；按 `isa_int8 → isa_fp4 → hf → golden_int8 → golden_fp4` 串行运行。阶段超时为 1200 秒，失败保留新目录；只有完成的阶段数据通过 SHA256 检查后才复用。

外部缓存根目录为 `D:\workspace\moe_lab\model_assets\Qwen3-0.6B\_step5_cache`，其下分别保存量化权重、模型镜像和已完成阶段结果。本地路径可按实际机器修改，配置或源文件变化会改变结果缓存键。

本轮证据：

| 证据 | 路径，相对于仓库 |
|---|---|
| 首次计算及原逐样本失败报告 | `output/qwen3-quant-compare/20261124T143118521668Z/report.json` |
| 上游汇总口径的新通过报告 | `output/qwen3-quant-compare/20261124T144119459732Z/report.json` |
| FP4 B 逐 token／分块复核 | `output/qwen3-quant-diagnostic/20261124T143904919517Z/report.json` |
| 原计算脚本快照 | `output/quant-review/20261124T144101062597Z/qwen3_quant_compare.py` |

新通过报告的实际命令：

```powershell
& '.\.venv\Scripts\python.exe' tools/qwen3_quant_compare.py `
  --reuse-report output/qwen3-quant-compare/20261124T143118521668Z/report.json `
  --reuse-source output/quant-review/20261124T144101062597Z/qwen3_quant_compare.py
```

该模式核对原脚本指纹、未变的计算函数及观察器 AST、配置、依赖、环境、资产和数据哈希，五阶段均命中缓存；缓存不满足条件会报错，不会暗中重算模型。新报告记录重新判定的来源，原报告未覆盖。这些本地产物不在 Git 中，新机器应运行默认命令重新生成。

每轮目录包含 `report.json`、`source-sha256.json`、各阶段 JSON、压缩 logits 数组及实际计算阶段的日志。`formats.<fmt>.statistics` 为完整统计，`comparison` 为相同历史及格式汇总结果。

## 11. 与此前基线的衔接和未测项

Step 2 已锁定 BF16 资产；Step 3 已验证短文本的 FP32、NumPy、INT8 ISA 对照并评审通过底噪口径；Step 4 已验证真实 INT8 模型 prefill/step、decode 与 reset。对应本地记录分别在 `output/model-assets/`、`output/qwen3-int8/`、`output/qwen3-session/`。

本轮只覆盖两个短提示词、8／4 个生成 token、S=1、PAIR=false。没有运行困惑度或质量数据集、长上下文、并发、FP4 reset、RTL、综合、资源、实板或硬件速度测试，也没有进入 Step 6。

首次五阶段的电脑耗时约 74、234、10、30、30 秒，仅用于估计复跑成本，不是 FPGA 延迟；FP4 首次 ISA 阶段约 234 秒包含量化、自由生成和额外的共同历史重放，不能直接与 INT8 的 74 秒比较快慢。

相关实现：[实验脚本](../tools/qwen3_quant_compare.py)、[配置](../configs/qwen3-quant-compare.json)、[资产清单](../configs/qwen3-0.6b-assets.lock.json)、[上游验收实现](../third_party/opentpu/tools/validate.py)、[上游量化说明](../third_party/opentpu/docs/quant.md)。
