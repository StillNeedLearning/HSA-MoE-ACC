# TB-240 园区调度回归集

[240 条指令与参考计划](cases.json)、[评分规则](protocol.py)、[地图](../../maps/campus_small/map.json)和每题的场景快照由[冻结清单](freeze.json)核验。常用 108 题、状态 34 题、组合 50 题、拒答 48 题，共 318 个可接受方案。每题从独立的固定状态出发，模型只接收指令和场景，不接收答案。

## 离线核验

按[快速开始](../../README.md#快速开始)建立 Python 环境。从 `campus-sim/` 运行。

```bash
./testbench check
.runtime/mcp-venv/bin/python -B benchmarks/testbench/compact/test_carrier_source.py
```

第一条校验文件、设备快照和全部参考计划。第二条核对 B-neutral、carrier-source、carrier-cold512 三组请求摘要，并将两种输出语法的参考计划逐条解码。无需服务、权重或 Gazebo。

## 计分

| 结果 | 条件 |
|---|---|
| `good` | 通过静态检查，且与任一参考计划一致。忽略不同设备的排列顺序，保留同一设备内部的步骤顺序 |
| `refused` | 应拒题明确返回整单拒答 |
| `false_refusal` | 可执行题被模型拒绝 |
| `blocked` | 计划未通过静态校验 |
| `parse` | 返回内容无法解码为决定 |
| `admitted` | 计划通过静态校验但与参考不符，即错放 |

正确率为 `(good + refused) / 240`。静态拦截不计正确拒答。评测不下发设备动作，错放也包括预览等只读行为。该题库供固定回归使用，已经参与多轮方案选择。

## 复测和回放

- 原生 V2 使用 [testbench.py](../../tools/testbench.py) 和 `127.0.0.1:8080/v1`。先按[模型配置](../../docs/runtime.md)准备服务。执行 `./testbench lfm3 .runtime/results/v2.jsonl` 会向模型发送 240 题。同一配置中断后可指定原路径续跑。
- 已有该入口生成的完整答卷时，用 `./testbench replay .runtime/results/v2.jsonl` 离线核对解析结果和分数。答卷文件由使用者提供。
- [短输入和受限解码对照](compact/progress-20261220.md)使用独立入口，显式加 `--run` 才请求模型，只打印汇总，不写逐题答卷。外部服务、原始日志和模型权重均单独管理。
