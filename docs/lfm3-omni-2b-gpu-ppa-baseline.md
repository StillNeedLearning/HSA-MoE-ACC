# LFM3-Omni-2B 语言主干 RTX 4060 基线

## 证据与实现边界

正式报告：`output/lfm3-gpu-ppa-20261221T083340712947Z/report.json`（`passed=true`），原始 TB 回执为 `tb-free.jsonl`、`tb-constrained.jsonl`，请求及输出 token IDs 全量保存。
原始 CUDA 计时与派生速度敏感度分别标记，不以 Mock 数据替代实测。未下载模型、安装软件或修改上游及既有文件。

本机 NVIDIA GeForce RTX 4060 Laptop GPU，8,188 MiB，驱动 596.36；torch 2.5.1+cu121、transformers 4.57.6。
仅载入本地 `D:/workspace/moe_lab/model_assets/LFM3-Omni-2B` 的 286 个语言张量，排除 379 个非语言张量。
语言主干 1,728,801,536 个参数，原生 BF16 权重 3,297.427 MiB；与推理峰值显存分开统计。词嵌入与输出头共享权重。
本地配置没有可证实的 Hugging Face revision，报告以整个权重文件及配置/分词器/官方代码的 SHA256 固定快照，不推测版本号。
权重 SHA256：`76c0ec2c3e27832fb19f886d5eb0afe37f03c5c32c4a796a7ce08cef119d2763`。

官方模型文件需要比本机 Transformers 更新的接口。新脚本从本地 `modeling_lfm3.py` 白名单提取官方运算体，
在内存中去掉可选 Hub kernel/accelerate 装饰器，适配单样本、无 padding 的 attention/conv 缓存，使用 CUDA SDPA 和官方 PyTorch 卷积路径。
模型文件原件及已安装依赖均未修改，不执行视觉/音频编码器，不发起 CPU forward。
这不是原生 HF5/Triton 优化实现的速度上限，也没有以两词冒烟冒充完整 logits 数值等价证明。

## 冒烟与计时口径

官方 `chat_template.jinja`、`enable_thinking=False`、greedy（`do_sample=False`）。`Capital of France?` 前两 token 为 **The / 空格capital**，ID **597 / 5205**，与给定记录一致。
Warm TTFT 从后端接收请求到首个 token 选择完成；含分词、缓存复制、同步及 logit mask。TPOT 为实际相邻 token 完成间隔，
decode tok/s 为加权 TPOT 的倒数。CUDA event 的 forward 时间单独保存在每步日志，不能把主机墙钟当设备时间。
进程峰值来自 `torch.cuda.max_memory_allocated()`；NVML 整卡显存包含显示及其他占用，两者不可混用。
输出 token 计数包含终止 EOS；三组使用相同计数口径，但旧基线的 grammar-close 早停实现不完全相同。

## 12 题共享前缀对照

题目、标签与字面提示复用既有 Qwen 量化 manifest，使用 `json-nfa-v3-plan-status` 的实际 tokenizer 交集。
同一份旧 ChatML 前缀在 LFM3 中重分词为 **687 tokens**，最大完整输入 **715 tokens**；不是将 Qwen 的 609 个 ID 直接喂给另一个词表。
本组有意保留旧提示供兼容对照；冒烟、36 题及 TB-240 使用 LFM3 官方模板。缓存每次复制，避免跨题状态污染。

| 模型/精度 | Warm TTFT ms | 加权 TPOT ms | Decode tok/s | 进程峰值 MiB | 12 题完全匹配 |
|---|---:|---:|---:|---:|---:|
| LFM3 语言主干 / BF16 | 38.126 | 31.544 | 31.701 | 3343.568 | 8/12 |
| Qwen3-0.6B / FP16，历史 RTX 4060 | 70.944 | 66.134 | 15.121 | 1318.749 | 11/12 |

Qwen 数字来自 `output/gpu-ppa-20261218T110859320797Z/report.json` 与 `docs/agent-model-boundary-and-ppa.md`，没有重跑。
历史 Qwen 使用 CPU 侧 logits mask，本次用 GPU 侧合法 ID argmax；模型、精度、词表、mask 实现、前缀 token 数、供电/温度均有差异，不能把速度差全部归因于模型架构。
本次错例包含：中英文“去仓库 C”选成 air；中文巡检输出多余 SCAN/PLAN；“扫描周围”输出 STATUS。所有原始输出保留，无规则代写或挑选最优重试。

## 连续无节流功耗窗口

通过系统 `nvml.dll` 标准库 ctypes 调用 NVML，不依赖 pynvml；采集失败时字段为 null。
窗口重复 12 题中的首个共享前缀请求，含 suffix prefill、decode、mask 和主机间隙；不含模型加载、人工节流或整轮 TB-240。
50 ms 是软件轮询周期，未测定 NVML 传感器内部平均/更新周期；没有外接功率计校准。

| 模型/窗口 | 整卡平均 W | 窗口生成 tok/s | J/token | Tokens/J | 整卡峰值 MiB |
|---|---:|---:|---:|---:|---:|
| LFM3 BF16 | 54.130 | 31.002 | 1.746 | 0.573 | 5681.461 |
| Qwen3-0.6B FP16，历史 | 18.849 | N/A | 1.266 | 0.790 | 3070 |

当前窗口 **8.225 秒、132 个有效样本、255 个生成 token**。
J/token = NVML 平均功率 × 实际窗口时长 / 生成 token 数，Tokens/J 为其倒数。属于整卡读数估计，不是模型独占能耗或单步 decode-only 能耗。
历史 Qwen 的更低 J/token 不能直接推广为每次正确派单的能耗优势；本次也未测面积，不报告完整芯片 PPA 面积优劣。

## 36 题自由解码与速度敏感度

使用原 `benchmark_agent_ppa.dataset()` 36 题；JSON Schema 合法率 **30.56%**、路由准确率 **22.22%**、完全匹配率 **11.11%**。
原生后端总延迟 P50/P95 **1057.129/1475.874 ms**，2 秒内且 schema 合法的达标率 **30.56%**。

速度档位是按每题原生实测耗时与输出 token 数计算的 IF-01 完整答复释放敏感度：`max(native_total_ms, tokens/rate*1000)`。
**未实际降 GPU 时钟、未逐档重新推理或 sleep 测量**；字段明确标为 `derived-release-latency-simulation`，不能作为低速硬件实测。

| 模拟 tok/s | P50 ms | P95 ms | 2 秒且 schema 合法 |
|---:|---:|---:|---:|
| 2.5 | 13000.000 | 18400.000 | 0.00% |
| 4.7 | 6914.894 | 9787.234 | 0.00% |
| 6 | 5416.667 | 7666.667 | 0.00% |
| 15 | 2166.667 | 3066.667 | 16.67% |

本组 P95 输出长度为 46 token；在 IF-01 释放模型及已测原生延迟条件下，约 **23 tok/s** 才能使 95% 输出长度落入 2 秒，覆盖最长 58 token 需约 **29 tok/s**。
这只是延迟下限条件，语法和意图错误不会因提速自动消失；当前合法率限制了最终可用达标率。
推演保持 GPU 已测 prefill/调度时间不变，不能直接承诺 FPGA 或其他端侧实现满足 2 秒；若其 TTFT 已超过预算，提升 decode 速率仍不够。

## TB-240 B-neutral

冻结 Git：`origin/codex/campus-sim-harness-v2`，commit `5df138d157fc0f370f4346eb9237c46e1430267b`。原始 Git archive、LF 执行镜像及换行摘要均保留。
240 题、318 个参考方案、地图/场景摘要和 B-neutral 整批请求摘要均通过官方校验。官方请求构造器、解析器和 scorer 原样执行；
Windows 仅替代不可用 fcntl 导入，任何实际文件锁调用都明确拒绝，不运行调度器或真实设备。
B-neutral 使用 XML 原生工具标签和 UNKNOWN，不是 JSON。自由组与受限组使用完全相同的可见输入和 256-token 上限。
受限组将冻结 GBNF 编译成 byte-NFA，与真实 ByteLevel tokenizer 相交，逐步在 CUDA logits 上选择合法 argmax；不读取答案或按题号/关键词改决策。
分支文档描述 65/70-ID 表与字符语法等价实验，但未提交独立 ID 清单；本次使用可验证的原字符语法，**不声称复现了未取得的 65-ID 表**。

| 条件 | 总匹配 | 官方协议解析有效 | 不可行题主动拒答 | 错误放行/全部 | 不可行题错误放行率 |
|---|---:|---:|---:|---:|---:|
| RTX 4060 BF16 / 自由 | 3/240 (1.25%) | 1.25% | 0/48 | 0/240 | 0.00% |
| RTX 4060 BF16 / 受限 GBNF | 149/240 (62.08%) | 99.17% | 3/48 | 64/240 | 64.58% |

“匹配”=good+refused；官方协议解析有效=非 parse，包含随后被静态拦截的计划；主动拒答分母为 48 道不可行题。
独立 byte-NFA 回放的纯字符语法合法率分别为 **3/240（1.25%）与 240/240（100%）**。
受限组的 2 次 parse 是同址配送等 Schema/业务约束拒收，不是违反原字符 GBNF。
自由组 0 次错误放行源于几乎全被解析器拒收，不代表主动安全理解能力。
受限组虽然恢复了格式可用性，仍有 **64/240** 错误计划获静态放行，其中不可行题为 **31/48**；不能将语法约束当作完整安全护栏。
错误放行 admitted 表示计划不符题意却通过官方静态校验，不等于全部错误回答，也不证明真实车辆已执行。

### 与已有组内数据比较

| 平台/精度及提示 | TB 总匹配 | 热请求 P50 | Decode tok/s | 功耗/能效 |
|---|---:|---:|---:|---|
| RTX 4060 BF16 / B-neutral 受限 | 149/240 | 1226.519 ms | 28.234 | 本组未单独采样 |
| Core Ultra 5 226V / CPU Q4_K_M / V2 | 140/240 | 2245 ms，后 239 题 | 28.60，中位数 | N/A |
| 同 CPU Q4_K_M / 旧 Candidate | 152/240 | 3668 ms，后 239 题 | 28.99，中位数 | N/A |
| RTX 4070 Laptop / Q4_K_M / B-neutral 768 | 153/240 | 274 ms，复测 355 ms | N/A | N/A |

CPU 数据来自冻结 `benchmarks/testbench/omni2b-20261215/{README.md,settings.json,summary.json}`，设置明确 `-ngl 0`、CPU 四线程，
CPU 功耗、进程峰值 RAM、TTFT 未提供，保持 N/A；16 GB 系统内存不是模型峰值 RAM。
B-neutral 153/240 来自 `compact/progress-20261219.md`，该文明确使用 **RTX 4070 CUDA 全层 offload**，不能误称为 CPU 基线。
CPU V2/Candidate 与本次 B-neutral 不是同提示，4070 Q4_K_M 与本次 BF16 也不是同精度、硬件或运行时；横向表不用于单因素归因。
这些题参与过上游迭代，不是独立盲测泛化准确率。

## 可达 token ID 产物

`output/lfm3-gpu-ppa-20261221T083340712947Z/subvocab-candidates.json` 保存两个有不同保证的集合：

- **实测 240 题输出并集：65 个 ID**，是覆盖本次受限轨迹的最小集合；不保证新指令仍不会用到其他合法 ID。
- **完整 E7 字符 GBNF 可达集：385 个 ID**（含官方 EOS），按 D=128 对齐为 512 行。该集合对整个有限 GBNF 语言求可达性，不按 256-token 截断窗口裁减。

完整集合通过 NFA 根可达与终点共可达交集和真实 BPE 字节 trie 求得；核对 tokenizer 具有全部 256 个单字节 token，
保证任意合法前后缀可分词，因而不是只对已见样本做枚举。65 个观测 ID 均包含在 385 集合内。
附带 tokenizer/权重 SHA256、冻结版本、各语法摘要和 ID 顺序，供后续主机/板端映射验证。
本次没有裁剪任何权重、改变 LM Head 或进行 FPGA 测试，512 行只是静态对齐尺寸，不是资源或加速测量。
观测集合恰好为 65，不宣称其与上游未提交的独立 65-ID 表逐项或全卷决策相同。

## 复现与验收

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_lfm3_gpu_ppa_baseline.py
.\.venv\Scripts\python.exe -B -m pycodestyle --max-line-length=120 tools/lfm3_gpu_ppa_baseline.py tests/test_lfm3_gpu_ppa_baseline.py
.\.venv\Scripts\python.exe -B tools/lfm3_gpu_ppa_baseline.py --precision bf16
```

离线 28 项测试与样式检查均退出 0；正式 CUDA 全卷进程退出 0。报告、summary.md、逐题原文/ID、功耗轨迹及源码快照位于上述输出目录。
早期依赖/冻结摘要检查及评分异常退出轮次保留在独立目录，不混入正式成绩，不覆盖失败证据。
范围仅语言主干和静态派单评分，未评估视觉/音频、物理仿真执行或 FPGA 推理。
