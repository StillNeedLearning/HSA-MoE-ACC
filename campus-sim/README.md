# 园区双机仿真与调度

**当前开发版 · Harness V2 · 2026-12-14**　启动 [`./campus-v2`](campus-v2)，打开 [127.0.0.1:8782](http://127.0.0.1:8782/)。本地 LFM3-Omni-2B 使用原生工具调用。[`./console`](console) 和 [`./agent`](agent) 保留 V1，供历史对照。

[版本演进](docs/evolution.md) · [派单评测与复现](benchmarks/README.md) · [六组模型对照与本机速度](benchmarks/model-comparison/README.md) · [设备协议草案](docs/if-mcp-v1.md) · [本地模型和物理仿真](docs/runtime.md)

**从干净 Ubuntu 复现**　按[双机 Gazebo 仿真复现手册](docs/reproduce.md)依次准备控制台、Gazebo、PX4 SITL 和可选本地模型。手册标明外部下载项、版本、启动命令和验收步骤。尚未在干净机器从零验收。

**派单实验 · 2026-12-20**　[carrier-source 基线、研究结论与复现](benchmarks/testbench/compact/progress-20261220.md) · [版本源码](benchmarks/testbench/compact/versions.md)。1024 总窗口下，接口基线答对 156/240，PC 运行对照答对 158/240。两组输入中位数均为 445 token。[IF-01 接入说明](docs/if-01.md)介绍可选的 carrier-source 后端，控制台默认仍使用原生 V2。

**统一 Testbench · 2026-12-15**　[TB-240 题库与评分规则](benchmarks/testbench/README.md)已冻结。以下成绩只衡量单次派单和静态校验，不含 Gazebo 执行。

- [LFM3-Omni-2B 同题对照](benchmarks/testbench/omni2b-20261215/README.md)中，默认 V2 答对 140/240（58.3%），[实验候选](benchmarks/omni-2b-20261214/candidate.py)答对 152/240（63.3%）。净增的 12 题中有 11 题来自正确拒答，常用题少答对 5 题。控制台继续使用 V2。
- [DeepSeek Flash 复核](benchmarks/testbench/review.md)中，控制台接口答对 211/240，独立复核接口答对 232/240。

**历史实验**　[Omni-2B 五小时接口对照](benchmarks/omni-2b-20261214/README.md)比较了地图表示、工具粒度、设备状态和拒答说明。候选在新题上从 42/72 到 43/72，错误放行由 12 次降至 10 次，但常用任务少答对 3 题，后续请求中位耗时增加 1.51 秒。候选代码与 6,354 次请求记录单独归档，启动控制台仍使用上方默认版。

输入「小车去医疗站，同时让无人机去通信塔」，调度台可以分别展示两条路线、设备状态、模型选择和任务回执。默认设备是四轮小车和 X500 四旋翼。支持 PC 离线演练和 Gazebo 仿真，尚未完成 ZCU102 多机推理联调、第三类设备或真机验收。

### 需要下载 Gazebo 吗？

| 想看什么 | 要额外安装什么 |
|---|---|
| 在网页上看双机路线、离线演练或回放评测 | 只需下方的 Python 环境，不用装 Gazebo |
| 打开 3D 园区，看建筑和四轮车 | [安装 Gazebo Harmonic](docs/runtime.md#安装-gazebo-harmonic)。园区和小车模型随仓库提供 |
| 看到下图的 X500，并联调无人机和小车 | 在 Gazebo 基础上准备 [PX4 SITL、MAVSDK 和地面站](docs/runtime.md#双机物理仿真) |

![Gazebo 园区内的 X500 与起降坪](docs/x500-campus.png)

## 第一次运行

以下命令适用于 Ubuntu、Bash 和 Python 3.12，需具备 venv 与 pip。从仓库根目录开始。首次安装依赖需要联网，Mock 运行无需模型、密钥、Gazebo 或板卡。

```bash
cd campus-sim
python3 -m venv .runtime/mcp-venv
.runtime/mcp-venv/bin/python -m pip install -r requirements-mcp.txt
./campus-v2 --preview-only '小车去码头'
./campus-v2
```

1. 命令行应返回 `"stage": "preview"`，并列出 `rover-01` 到 `DOCK` 的路线。启动网页后选择「离线演练」与 Mock，等待两台设备上线。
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

## 历史结果（TB-240 冻结之前）

同一台 PC 上，历史 50 题 V1 答对 26 题，当前版正序答对 23 题、换进程倒序答对 22 题。另行封存的 48 题中，常用任务两轮都答对 22/26，应拒任务两轮均为 0/8。**当前版是继续开发的入口，历史准确率最高的仍是 V1。**

```bash
# 从 campus-sim 目录运行，不加载模型
.runtime/mcp-venv/bin/python -B tools/replay_dispatch.py
.runtime/mcp-venv/bin/python -B -m unittest discover -s tools -p 'test_*.py'
```

查看[逐题结果](benchmarks/evidence/scores.csv)和[测试边界](benchmarks/README.md)。模型选对工具、程序通过校验、仿真完成动作分别评估。
