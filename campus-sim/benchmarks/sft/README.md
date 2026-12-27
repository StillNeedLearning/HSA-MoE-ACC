# R2 园区派单微调

## LoRA 版本一览

共 11 个 LoRA 版本。**EFG** 在冻结 TB-240 上答对 208/240（86.67%），**EF** 在 Holdout 上答对 391/480（81.46%），**A** 在 Dev 上答对 431/480（89.79%）。在 Holdout 的 176 条应拒请求中，EF 有 4 条错误通过校验，EFG 有 8 条。EF、EFG 保留为研究候选，应用默认配置未变。

**权重在仓库外保存。** 版本名链接到对应的 PEFT 加载配置。仓库保留训练参数、权重 SHA-256 和评测结果，克隆后需另行取得所选版本的权重才能运行。

| 版本 | 该版研究内容 | Dev /480 | Holdout /480 | TB /240 |
|---|---|---:|---:|---:|
| [qv](r2-three-versions/adapters/qv/adapter_config.json) | Q/V LoRA，原始 10,000 条训练数据 | 375 | 341 | 147 |
| [balanced](r2-three-versions/adapters/balanced/adapter_config.json) | 同一训练集，平衡单步、多步和拒答在首个决策位置的损失 | 362 | 315 | 163 |
| [regload](r2-three-versions/adapters/regload/adapter_config.json) | 在 qv 上续训 960 条，强化地图登记、货物装载等状态判断 | 380 | 325 | 192 |
| [replay](r2-stock/adapters/replay/adapter_config.json) | 从 regload 出发，重放原 10,000 条 | 407 | 363 | 167 |
| [A](r2-stock/adapters/A/adapter_config.json) | 改用新增的 10,000 条训练样本 | **431** | 380 | 181 |
| [B](r2-stock/adapters/B/adapter_config.json) | 重排 A 中无关货物的位置，减少空目的地误拒 | 424 | 375 | 201 |
| [C](r2-constraints/adapters/C/adapter_config.json) | 增加 384 对库存变化但答案不变的样本 | 427 | 377 | 199 |
| [D](r2-constraints/adapters/D/adapter_config.json) | 从 B 的数据中替换 648 条，比较指定设备、货源与执行权限 | 417 | 375 | 203 |
| [E](r2-constraints/adapters/E/adapter_config.json) | 从 B 的数据中替换 536 条，强化多步顺序与设备分工 | 422 | 381 | 205 |
| [EF](r2-constraints/adapters/EF/adapter_config.json) | 仅改写 E 的 163 条路线预览指令 | 424 | **391** | 203 |
| [EFG](r2-constraints/adapters/EFG/adapter_config.json) | 在 EF 中替换 384 条，对照指定取货点与实际货位 | 427 | 387 | **208** |

表内是整单答对数。未微调的 BF16 模型在 TB-240 上答对 149/240（62.1%），单独作为对照。表中 qv 已经微调，成绩为 147/240（61.3%）。三套题都曾用于诊断，单种子离线回归不能代表真实设备上的成功率。

### 训练关系与复核

replay、A、B、C、D、E、EF、EFG 都从同一份 regload 分别续训。EF 和 EFG 的名称表示数据配方逐步调整。加载某一版时只需该版的完整 LoRA。

| 阶段 | 对照与结果 | 训练记录及权重校验值 |
|---|---|---|
| qv、balanced、regload | [初始微调与地图登记](r2-three-versions/README.md) | [三版清单](r2-three-versions/adapter-manifest.csv) |
| replay、A、B | [扩容与库存分布](r2-stock/README.md) | [三版配置](r2-stock/versions.json) |
| C、D、E、EF、EFG | [分工、预览与货位](r2-constraints/README.md) | [五版配置](r2-constraints/versions.json) |

复核时，按版本名取得对应的 `adapter_model.safetensors`，用 SHA-256 核对后，将其和表中同版的 `adapter_config.json` 放入同一个仓库外目录。加载 LFM3-Omni-2B 的文本模型（revision `e3569193dfed56dedd2e514d2104d77391798ffa`）后，用 `PeftModel.from_pretrained(model, adapter_dir)` 指定这个目录。各阶段的 `SHA256SUMS` 只校验仓库内的文件。

## 早期 100 条与 200 条样本验证

2026-12-21～22，按[场景应用与系统联调研究方向 §3](../../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_场景应用与系统联调研究方向.md#r2)验证 100 条小样、200 条扩展样本与 LoRA 训练流程。

**同一套 B-neutral 输入和受限解码下，原模型答对 20/64，扩大 LoRA 更新范围后的两次试训分别答对 36/64、40/64。** 后者误拒了 10 条合法请求。改变训练样本构成后，同种子总分从 36 降到 33。暂时保留 V2，不选新默认权重。

这里的分数来自 BF16 离线开发集。每题只生成一次，只检查计划与静态授权。没有对设备下发动作，没有微调后 TB-240 正式成绩，也没有做完 R2 的 A0～A4 全套对照、合并量化或板端回归。与 [V3 的 GGUF 开发对照](../harness-v3/README.md)使用不同后端和提示词，不能跨表估算训练收益。

## 训练的内容

输入为两台设备、七项技能、地图、货物和状态组成的 [B-neutral 消息](../testbench/compact/candidates.py)及中文指令。目标为完整工具调用或整单 `UNKNOWN`。例如“小车巡检通信塔，结束后回基地”需要巡检、移动两个动作，改为“结束后不回基地”只保留巡检。训练仅监督回答及 EOS。设备 ID 和地点 ID 用于内部对照，标签通过本轮工具目录还原为模型可见名称。

| 训练池 | 组成 | 应拒样本 |
|---|---|---:|
| [train](build_train.py) | 100 条，含单机、组合、货运、电量、库存与拒答 | 22 |
| [diverse](contrast.py) | 保留 train，再补 50 对设备、动作、状态或请求目的不同的指令，共 200 条 | 44 |
| [focus](focus.py) | 保留 diverse 的 144 条，等量替换 28 对合法样本，重点比较同机继续与停止、设备分工和技能 | 44 |

三个训练池有重叠。[样本定义和编码](samples.py)按显式标注生成标签，核对编码、解码往返及合法计划的静态授权。开发集 64 条含 50 条合法、14 条应拒，其中 24 条组成 12 对状态题。另留出 24 条，在原目录和改名目录各测一次。训练、开发与留出之间没有完全相同的指令，仍共享地图、任务模式与部分措辞。TB-240 没有用于训练或选参，focus 构造时用其原话排重。

## 逐组结果

[逐题判定表](outcomes.csv)中 `mask` 表示用静态 token 约束生成，`raw` 表示同一精简提示下关闭该约束。空白单元格表示该方案未测该组。整单正确只计完整派对和主动拒对。错放指校验通过但不符合要求，包含漏步骤、错误预览等，应拒错放是其子集。成对正确要求同一指令在两种状态下都答对。

| 受限生成 | 训练变化 | 整单 /64 | 合法派对 /50 | 主动拒对 /14 | 误拒 /50 | 错放 /64 | 应拒错放 /14 | 成对 /12 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| base | 原模型 | 20 | 20 | 0 | 0 | 31 | 8 | 1 |
| qv2 | train 两轮，Q/V，按样本平均 | 24 | 20 | 4 | 18 | 15 | 5 | 2 |
| tok2 | 改为按回答 token 平均 | 26 | 26 | 0 | 10 | 20 | 8 | 3 |
| wide | diverse 一轮，保持更新步数 | 25 | 24 | 1 | 10 | 21 | 7 | 2 |
| ffn | 在 wide 上增加前馈层 | 36 | 35 | 1 | 0 | 21 | 6 | 4 |
| replica | ffn 换种子，初始化与顺序变化 | 40 | 32 | 8 | 10 | 11 | 3 | 4 |
| focus421 | 与 ffn 同种子，仅替换训练池 | 33 | 31 | 2 | 8 | 17 | 6 | 3 |

- **扩大更新范围带来最大一次提升。** wide 到 ffn 多对 11 条，同时可训练参数从 585,728 增至 6,189,056，无法单独归因于某一层。E032 的充电、巡检、回基地，在 ffn 和 replica 下均按顺序生成。
- **总分掩盖误拒。** replica 比 ffn 多拒对 7 条，合法派对少 3 条。两组在指定设备低电的 4 对状态题中均为 0 对全对。E042 中 ffn 仍然派低电无人机巡检，最后由静态校验拦下。
- **新样本未改善组合任务。** ffn 和 focus421 的同机任务均为 4/8，跨机均为 9/12。改对 E006、E044，却把 E001、E009、E043、E049、E050 从派对变成误拒。focus 只完成种子 421，不能断言换样本必然退化。
- **受限生成只保证部分格式条件。** ffn 自由与受限均为 36/64，错放由 19 增至 21。E038、E039 在自由生成时照写“会议中心”“灯塔”被目录拒收，受限时改成“A 区”“码头”而通过。原模型自由生成仅 1/64 通过解码，这一组没有额外提供原生工具定义，不能外推到完整原生接口。这里的 [token 约束](mask.py)尚未与 llama.cpp 或板端逐 token 验证等价性。

### 留出与改名

固定 ffn 配置后，用[同一批 24 题](transfer.py)替换 6 个地名和 4 个货号，逆映射后计分。地图几何、设备与任务含义不变。

| 方案 | 原名正确 /24 | 改名正确 /24 | 两版都对 /24 | 改名后合法误拒 /20 |
|---|---:|---:|---:|---:|
| base | 11 | 11 | 11 | 0 |
| ffn | 20 | 18 | 16 | 1 |
| replica | 17 | 17 | 15 | 7 |

H004 把 C 区换成梅园后，ffn 将小车巡检改派给无人机。样本少，改名也改变了分词，尚不能证明可迁移到新园区。后续应按场景和表达族单独留出，重点复核误拒、只读预览和未知目标，再决定是否扩量。

## 不加载模型的复核

按[快速开始](../../README.md#快速开始)建立环境。从 `campus-sim/` 运行，勿使用 `-O`。

```bash
py=.runtime/mcp-venv/bin/python
"$py" -B benchmarks/sft/prepare.py
"$py" -B benchmarks/sft/summarize.py
```

[prepare.py](prepare.py) 在临时目录重建数据并逐文件核对 [SHA-256](data.sha256)。追加 `--out .runtime/r2-data` 可保留生成文件，目标须为新目录。训练用 `*.input.jsonl` 带回答，评测输入不含标签。`*.reference.jsonl` 保存设备快照、允许计划和禁止动作。所有标注在生成源码里，仓库不重复提交展开的样本。

[summarize.py](summarize.py) 汇总 18 组、912 次历史生成的逐题判定。同一题跨配置复用。判定包含 `good` 派对、`refused` 拒对、`false_refusal` 误拒、`admitted` 错放、`blocked` 拦截、`parse` 解码失败、`truncated` 截断。归档表支持复算分数，未保留原始日志与模型权重。

## 训练和评测入口

实测 Windows、RTX 4070 Laptop 8 GB、Python 3.12.16、PyTorch 2.12.1+cu126、Transformers 5.20.2、PEFT 0.22.0，另需 SciPy 与 safetensors。使用 LFM3-Omni-2B 的 `e3569193dfed56dedd2e514d2104d77391798ffa` 版本，仅加载 BF16 文本主干。原生模板，1024 总位置，评测贪心生成上限 192。每组独立初始化，LoRA rank 8、alpha 16、AdamW、学习率 0.0002、有效批量 4、50 步。

| 组别 | qv2 | tok2 | wide | ffn | replica | focus421 |
|---|---:|---:|---:|---:|---:|---:|
| 优化循环秒数 | 46.8 | 46.4 | 47.0 | 55.2 | 55.9 | 52.0 |
| PyTorch 分配峰值 MiB | 4780 | 4780 | 4780 | 5255 | 5256 | 5255 |

耗时不含加载、评测和传输。下例仅在具备 CUDA 的训练机新目录运行。将生成的 `*.input.jsonl`、`tools.json`、`rename.tools.json` 和 [engine.py](engine.py)、[mask.py](mask.py)、[train.py](train.py)、[evaluate.py](evaluate.py)、[paired.py](paired.py) 放在该目录。设 `CAMPUS_MODEL_DIR` 为可信的本地模型目录，`CAMPUS_MODEL_MANIFEST` 为对应的文件校验清单路径。清单结构为 `{"files":{"config.json":{"sha256":"…"}}}`，逐项列出该版本的 Python、JSON 和 Jinja 文件。模型、校验清单及 CUDA 环境需自行准备。

```powershell
$until = [DateTimeOffset]::UtcNow.AddHours(1).ToUnixTimeSeconds()
python -X utf8 evaluate.py dev.input.jsonl base_mask $until - mask
python -X utf8 train.py ffn $until --train diverse.input.jsonl --epochs 1 --reduction token --targets 'q_proj,v_proj,w1,w2,w3'
python -X utf8 paired.py ffn ffn/epoch1 $until
```

默认种子 421。复跑组换名称为 `replica` 并加 `--seed 422 --assess mask`。配对组使用 `focus421`、`--train focus.input.jsonl` 和 `--assess mask`。其余组用默认 Q/V，qv2 使用默认参数，tok2 增加 `--reduction token`，wide 再增加 `--train diverse.input.jsonl --epochs 1`。

将预测 JSONL 放回生成数据目录，从该目录调用本仓库 [score.py](score.py) 的 `ffn_mask ffn_raw`、`--source hold ffn_hold` 及 [transfer.py](transfer.py) 的 `ffn_rename` 分别评分。训练机与评分端通过文件交换，控制台不加载这些适配器。
