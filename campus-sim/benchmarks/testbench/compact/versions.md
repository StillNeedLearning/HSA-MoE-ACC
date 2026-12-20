# Harness V2 实验源码索引

[当前基线与复现](progress-20261220.md) · [状态表达与窗口实验](progress-20261219.md) · [输入压缩实验](progress-20261218.md) · [冻结题库](../README.md) · [评分逻辑](../protocol.py#L40)

控制台继续调用 [V2 的 Catalog](../../../tools/harness_v2/native.py#L38)。实验复用同一套任务结构、设备校验和判分。下表的“基于”表示对照关系，实验编号不代表依次叠加。点击函数名看具体实现，点击提交号看这一组引入的源码。

## 当前接口基线 · 1024 总窗口

- **`carrier-source`** 在 B-work 消息上沿用 A1 的参数处整单拒答，允许用同一载货设备作配送来源。[CarrierSource](../../../tools/harness_v2/carrier.py) 负责构造请求、检查终止条件并还原卸货动作。实测使用[固定 ID 语法](carrier-source.gbnf)。[离线测试](test_carrier_source.py) 核对两组请求摘要和解码。
- **`carrier-cold512`** 复用相同实现，设置 `cache_prompt=false` 并将服务端 `-ub` 从 64 改为 512。[研究记录](progress-20261220.md) 区分接口得分、运行参数与额外冲突拦截。

## 状态清单与短窗口候选

五个候选和一个中间对照共用 [Candidate](candidates.py#L14)。它继承 E7 的受限解码，保持七个技能和独立拒答。各版本按固定配置构造请求。设备、库存与电量来自快照，原句只进入用户消息。

| 版本名 | 基于 | 代码差异 |
|---|---|---|
| `M-work` | E8-M | 保留 [中等长度工具表](e8.py#L21) 和 Lean 快照，把状态移至系统消息末尾，附工作清单。 |
| `E7-neutral` | E7 | 保留完整 Schema、遥测和设备 ID 对照，移动状态并附中性清单。 |
| `B-loaders` | E8-B | [可装设备按货号列出](../../../tools/harness_v2/carrier.py#L93)，[取货和配送改为先货号后设备](../../../tools/harness_v2/carrier.py#L126)，集中列出设备与工具签名。 |
| `B-work` | B-loaders | [低电量时增加工作清单](../../../tools/harness_v2/carrier.py#L83)，说明可执行巡检、运输或普通移动的设备。 |
| `B-neutral` | B-loaders | [中性清单](../../../tools/harness_v2/carrier.py#L83)只列可出发设备与低电量设备，快照中保留电量百分比。 |
| `short512` | B-neutral | 缩短说明和坐标，同一设备在基地时简写位置。[按实测输入长度分配生成额度](candidates.py#L41)。 |

## 候选请求复核

从 `campus-sim/` 运行，使用安装了 [MCP 依赖](../../../requirements-mcp.txt) 的 Python 环境。以下命令仅检查请求，无需模型、Gazebo 或板卡。

```bash
python_bin=.runtime/mcp-venv/bin/python
dir=benchmarks/testbench/compact
"$python_bin" -B "$dir/test_candidates.py" -v
"$python_bin" -B "$dir/diff_requests.py" E8-M M-work TB-021
"$python_bin" -B "$dir/diff_requests.py" E7 E7-neutral TB-021
"$python_bin" -B "$dir/diff_requests.py" E8-B B-loaders TB-221
"$python_bin" -B "$dir/diff_requests.py" B-work B-neutral TB-021
"$python_bin" -B "$dir/diff_requests.py" B-neutral short512 TB-221
```

[校验文件](candidate_checks.json)保存每版的整批摘要和 short512 的 240 个已测输入长度。按 TB-240 原序，将每条紧凑 UTF-8 请求的 SHA-256 原始字节串联后再次求 SHA-256。测试覆盖消息、语法、参数顺序和生成额度。模型原始回执另行归档，以上命令不重算得分。

自行构造请求时，先用 `codec = Candidate(view, 'B-neutral')` 绑定快照，再用 `codec.packet(text)` 生成 llama.cpp 请求。short512 要对 `codec.messages(text)` 套用实际模型模板并计数，将结果传给 `codec.packet(text, prompt_tokens=n)`。服务端总窗口另行配置。将单次返回的 `choices[0]` 交给 `codec.decode`，后续仍需执行原静态校验。

## E7 与 E8

E7 和 E8 都让模型在七个独立技能与 `UNKNOWN` 之间选择。E8 四组共享 E7 的输出语法和解析器，区别在于提供给模型的工具说明。E8-B 的 JSON 指**输入中的工具说明**，输出仍为受限的原生工具标签。

| 版本 | 基于 | 代码改动 |
|---|---|---|
| V2 | 控制台默认 | [Catalog.packet / decode](../../../tools/harness_v2/native.py#L95) 发送完整工具定义和 `tool_choice=auto`，从原生调用还原计划。 |
| E7 | V2 | [StrictCatalog.grammar](e7.py#L11) 从工具定义生成 GBNF。[packet](e7.py#L33) 把完整声明放回模板，保持可见输入一致。[decode](../../../tools/harness_v2/carrier.py#L61) 解析标签后调用 V2 校验，保留文本和工具两种拒答。 |
| E8-A | E2 + E7 | [prepare](e8.py#L39) 取 E2 的函数签名和精简状态，去掉 API 的自动工具解析，传入 E7 的语法。 |
| E8-B | E2J + E7 | [短 JSON 分支](e8.py#L43) 复用 [E2J](signature_json.py#L14)，每个工具只列名称与参数名数组。 |
| E8-C | E8-A | [common_values](e8.py#L13) 从工具契约提取设备、货号、地标，在签名前只列一次。 |
| E8-M | E8-C | [medium_view](e8.py#L21) 保留公共表，改用带简介、参数类型、设备枚举和必填列表的 JSON 声明。 |

提交记录　[E7 · f395bf3](https://github.com/StillNeedLearning/HSA-MoE-ACC/commit/f395bf3b3478416eca0258ad25a5d1b89f1e4ebd) · [E8 · 489b19c](https://github.com/StillNeedLearning/HSA-MoE-ACC/commit/489b19cfdcb1b20b551f61a1fb0817f42801fa37)

## 早期实验

| 版本 | 基于 | 代码改动 |
|---|---|---|
| AA / AB / BA / BB | 初版紧凑接口 | [Compact](../../../tools/harness_v2/compact.py#L32) 第一位选 JSON 或英文短指令，第二位选载重上限或按重量匹配的设备。[grammar / decode](../../../tools/harness_v2/compact.py#L92) 限制动作字段并还原任务。 |
| BB-system | BB | [Separate.messages](state_role.py#L13) 将库存和设备状态从用户消息移入系统消息。 |
| E1 | V2 | [Lean._context](ablation.py#L21) 合并重复状态与载重信息，简写坐标，保留完整工具声明。 |
| E2 | E1 | [prepare](ablation.py#L52) 用 `defer_loading` 隐藏长声明，显式写入函数签名。 |
| E2J | E2 | [prepare](signature_json.py#L14) 将签名改为短 JSON，保留原生调用。 |
| E3 | AB | [prepare](ablation.py#L44) 仅移除请求中的 GBNF。 |
| E4 | E2 | [prepare](ablation.py#L62) 将 `tool_choice` 调为 `required`。 |
| E5 系列 | V2 | [reduce_view](native_screen.py#L28) 只裁剪可见声明。0 为原样对照，1 去简介，2 去地标枚举，3 去货号枚举，4 去字段类型，R 去必填标记，D 去设备枚举。[E5-5-14R](native_screen.py#L107) 组合 1、4、R，并精简状态和空白。 |
| E6-CN / E6-EN | E1 | [Dispatch](native_screen.py#L45) 将业务动作合为 `dispatch`，保留独立拒答。两组分别输出中文设备与地名、英文代号。 |
| E6G-CN / E6G-EN | 对应的 E6 | [Constrained](dispatch_grammar.py#L31) 按动作限定字段与取值，解析工具标签后复用 E6 的映射。 |

提交记录　[初版 · 1b791f7](https://github.com/StillNeedLearning/HSA-MoE-ACC/commit/1b791f71a0ca930ab2e0dd833622fcf9d2a0a385) · [E1–E4 · 2ca6d14](https://github.com/StillNeedLearning/HSA-MoE-ACC/commit/2ca6d140cb62afbd74d9b086de1a596dd610641d) · [E5–E6 · 2ed21cf](https://github.com/StillNeedLearning/HSA-MoE-ACC/commit/2ed21cf4fb60e43f5226436bd0f87f8adfc5bf6f)

[IF-01 适配器](../../../tools/harness_v2/if01.py) 保留 AA / AB JSON，并可选用 [carrier-source 固定语法后端](../../../tools/harness_v2/if01_llama.py)。[接入方法与板端待核对项](../../../docs/if-01.md)。

## 同一道题的请求改了什么

从此分支的 `campus-sim/` 目录运行，使用装有 [MCP 依赖](../../../requirements-mcp.txt) 的 Python 环境。[离线对比脚本](diff_requests.py) 直接调用上面的请求构造函数，读取仓库里的 [地图](../../../maps/campus_small/map.json) 和 [小车出生点](../../../worlds/campus.sdf)，无需安装模型或 Gazebo，也无需板卡。

```bash
python_bin=.runtime/mcp-venv/bin/python
compare=benchmarks/testbench/compact/diff_requests.py
"$python_bin" -B "$compare" E8-A E8-B TB-129
"$python_bin" -B "$compare" E8-A E8-C TB-129
"$python_bin" -B "$compare" E8-B E8-M TB-213
```

第一条命令中，配送工具对应的变化如下。

```diff
-deliver(agent_id,cargo_id,source,destination)
+{"name":"deliver","parameters":["agent_id","cargo_id","source","destination"]}
```

脚本比较发给后端的消息、工具和语法字段。服务端还会渲染聊天模板，所以请求结构不同的两组也可能得到相同的模型输入。V2 与 E7 的最终模板已在实验中逐题核对。此处只收录各版实现和检查请求所需的源码，原始答卷与机器专用运行脚本保留在本地。
