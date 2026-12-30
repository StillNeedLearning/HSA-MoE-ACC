# 园区双机仿真与 Harness V2

在同一张园区地图上调度 X500 四旋翼和四轮小车。可以用网页和命令行预览路线、分发任务、查看轨迹与库存、取消或停止任务。当前支持离线演练和 Gazebo 仿真。第三类设备、真机控制与 ZCU102 端到端联调尚未验收。

| 想做什么 | 入口 |
|---|---|
| 体验控制台 | 下方快速开始。默认选用 Mock，按有限规则演示流程 |
| 运行 3D 园区和双机 | [Ubuntu 依赖、资源生成和启动顺序](docs/reproduce.md) |
| 连接模型 | [运行模式](docs/runtime.md) · [IF-01 接入和边界](docs/if-01.md) |
| 复核基线 | [TB-240 冻结题库和计分](benchmarks/testbench/README.md) · [B-neutral 与 carrier-source 对照](benchmarks/testbench/compact/progress-20261220.md) |
| 复盘 V3 分步派单 | [实验历程、失败案例和离线回放](benchmarks/harness-v3/README.md) · 整体表现较差，继续使用 V2 |
| 查看 R2 小规模微调 | [100 / 200 条样本、LoRA 对照与改名测试](benchmarks/sft/README.md) · 离线开发集结果 |

## 快速开始

以下命令适用于 Ubuntu、Bash 和 Python 3.12，需具备 venv 与 pip。从仓库根目录开始。首次安装依赖需要联网，Mock 运行无需模型、密钥、Gazebo 或板卡。

```bash
cd campus-sim
python3 -m venv .runtime/mcp-venv
.runtime/mcp-venv/bin/python -m pip install -r requirements-mcp.txt
./campus-v2 --preview-only '小车去码头'
./campus-v2
```

1. 命令行应返回 `"stage": "preview"`，并列出 `rover-01` 到 `DOCK` 的路线。打开 `http://127.0.0.1:8782/`，选择「离线演练」与 Mock，等待两台设备上线。
2. 输入「小车去医疗站，同时让无人机去通信塔」。按回车或点「仅预览」只查看路线。要看演练动画，点「执行任务」。
3. 在「任务记录」核对每台设备的目标和回执。Mock 使用有限规则。评估模型选派时，按[运行说明](docs/runtime.md)切换到本地 LFM3 或云端 DeepSeek。

**预览与执行是两次独立请求。** 执行时会重新决策。模型可能把未知地标替换成已知地标，即使路径合法也可能与指令不符。当前建议在隔离演练中使用。演练库存和电量会随执行改变。

## 当前架构

```mermaid
flowchart LR
  UI["Web 或 CLI"] --> H["PC Harness V2"]
  H -->|"原文、设备状态、技能"| L["本地 LFM3 或 DeepSeek"]
  L -->|"派单或拒答"| H
  H <-->|"stdio MCP"| D["drone-mcp"]
  H <-->|"stdio MCP"| R["rover-mcp"]
  D --> DF["离线演练或 PX4 SITL + Gazebo"]
  R --> RF["离线演练或 Gazebo 四轮车"]
```

| 模块 | 输入与输出 |
|---|---|
| [地图](maps/campus_small/README.md)与[注册表](tools/registry.py) | 从地图、[设备清单](devices.json)和 MCP 服务取得地标、设备能力及状态 |
| [模型接口](tools/harness_v2/inference.py) | 单轮推理，模型选择设备、技能和参数，或返回 `UNKNOWN`。本机用[原生函数](tools/harness_v2/native.py)，云端用紧凑文本 |
| [调度器](tools/harness_v2/scheduler.py) | 重读状态，[校验](tools/harness_v2/validation.py)载重、库存和能力。每台设备最多四步，同一设备按顺序执行，不同设备可以并行 |
| [路线协调](tools/harness_v2/traffic.py)与[任务回执](tools/harness_v2/receipts.py) | 检查路线冲突，跟踪设备进度、完成、取消和异常 |
| [无人机](drone-mcp)与[小车](rover-mcp) | 各有独立 MCP 会话，通过确定性规划和设备适配器执行任务 |

控制台选择 LFM3 时使用原生 V2。B-neutral 用于短输入对照，carrier-source 用于受限解码与 IF-01 联调。三者使用同一份冻结题库。详见[场景联调研究方向](../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_场景应用与系统联调研究方向.md)、[园区演示四端对齐 Spec](../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md) 与 [AGENTS.md](../AGENTS.md)（Demo v1 锁定原版权重 + 文本三场景 + ZCU102 实时 FPGA 遥测，经标准 IF-01 `fixed-gbnf` 对接板端）。

## 本地验证

在 `campus-sim/` 下运行。以下检查使用离线快照、模拟响应和本机 stdio 服务。完整仿真另见[复现手册](docs/reproduce.md)。

```bash
p=.runtime/mcp-venv/bin/python
./testbench check
"$p" -B -m unittest discover -s tools -p 'test_*.py'
"$p" -B benchmarks/testbench/compact/test_carrier_source.py
"$p" -B tools/check_v2_integration.py
```

[设备协议](docs/if-mcp-v1.md)列出独立 MCP 测试。[无人机适配层](docs/drone-interface.md)说明飞控边界。没有外部 IF-01 模块时，依赖其数据类的两项测试会跳过。
