# IF-MCP v1 草案 · 园区设备注册与任务执行

> 本文记录设备协议与早期 V1 调度示例。协议版本和调度台版本各自独立。当前 [Harness V2](../README.md) 仍使用这些设备服务。下文的 `parallel`、`deliver_and_inspect`、自动返程等 V1 调用约定不适用于新版模型。新版通过 `plan_trip` / `start_trip` 组织分步任务，可将 `BASE` 作为导航终点，具体见[版本说明](evolution.md)。

## 多设备注册

[清单与两类设备的 JSON Schema](if-mcp-registry-v1.json) 由 [registry.py](../tools/registry.py) 导出，尚待与推理端共同确认。顶层定义本机启动清单，`$defs` 下分别是 `quadcopter` 和 `skid_steer` 的定义。每类设备的 `$defs` 包含 `profile`、`state`、`route`、`ack` 和以工具名命名的输入参数。实际发布工具时将通用设备编号收紧成该实例的常量。更新后用以下命令导出和检查。

```bash
.runtime/mcp-venv/bin/python -B tools/registry.py > docs/if-mcp-registry-v1.json
.runtime/mcp-venv/bin/python -B tools/check_registry.py
```

[默认清单](../devices.json) 按模式选择服务。向 `devices` 数组加入下面一条即可增加独立演练小车。完整示例见 [devices.demo.json](devices.demo.json)。

```json
{"id":"rover-02","server":"rover-mcp","modes":["dry-run"],"home_xy":[-6,0]}
```

- 编号由小写字母开头的 1～16 位字母数字前缀、短横线和 2～4 位数字组成。清单内唯一。只加载可信本地配置，启动器位于项目根目录，名称以 `-mcp` 结尾。服务接收 `--backend`、`--agent-id` 和可选的 `--home-xy X Y`。浏览器和模型都不能指定启动器。
- 每个模式、每台设备使用一个 stdio 会话。初始化后检查 `tools/list` 的 `_meta["hsa/device"]`、必需工具、输入和输出 Schema，以及 `resources/list` 的 JSON 资源。用 `resources/read` 读取 `agent://{id}/state`。清单、能力描述、状态、规划、回执的编号和后端须一致。模型只获得已批准的访问、预览和业务工具。额外的 MCP 工具不会自动暴露。
- 同类只有一台时保留原模型参数。有多台小车时，`drive` 和 `plan_drive` 加入必填的 `agent_id` 枚举，`parallel` 加入 `drive_id`。模型点错编号、漏填编号、设备与动作冲突时拒绝。Harness 将决策整理为 `{"agent_id":"rover-02","tool":"drive","args":{"sites":["MEDBAY"]}}`，仅向对应会话发出工具和参数。网页的任务记录可核对每一项调用。
- `rover-01` 使用原车位。新增演练车必须指定可达的独立路网节点，例如 `[-6,0]`、`[0,-6]`，从自己的车位出发并返回。每台车使用独立的状态文件和锁。除共用技能外，小车工具有 `drive`、`plan_route`、`task_status`、`abort` 和 `emergency_stop`。急停和取消均就地制动。
- 支持已定义的两类契约。当前只允许一车一机并行。新增的离线实例没有独立 Gazebo 实体，无法借用现有实体的控制通道。新型执行动作或新物理驱动仍需实现对应的适配和校验。注册触发条件是本机清单变更，不扫描网络或任意进程。

## 两类设备共用的技能

| MCP 工具 | 参数 | 行为 |
|---|---|---|
| `navigate` | `sites` | 依次访问后返回，原 `drive` 与 `fly` 也保留 |
| `inspect` | `sites` | 到达各巡检点，记录仿真位置，随后返回 |
| `pickup` | `cargo_id, source` | 取货后携货返回 |
| `deliver` | `cargo_id, source, destination` | 顺序到达取货点和卸货点，然后返回 |
| `unload` | `cargo_id, destination` | 将本设备已装载的货物送到指定地点 |
| `recharge` | `{}` | 到 CHARGER 驻留补能，返回时扣除返程消耗 |
| `return_home` | `task_id` | 提前结束当前单机任务，沿可用路径返回 |

单机业务模型工具比 MCP 同名工具多一个必填的 `agent_id`。模型一次可给出 `deliver_and_inspect`，包含两个分别带编号的 `deliver` 和 `inspect` 对象，也可分别返回两次函数调用。Harness 跨设备校验后将它们拆成两个 MCP 请求。提前返回、取消和急停由本地监督程序直接控制，不等待模型。HTTP 端点 `POST /api/return` 接受当前调度任务的 `{"id":"…"}`，与 MCP 会话内的任务编号分开。

初始物资为码头的 MED8 医疗物资（8 kg）和 KIT05 检测包（0.5 kg），A 区的 BOX1（1 kg），C 区的 BOX10（10 kg）。一台设备一次只携带一件物资。物资重量来自场景，不能作为模型参数覆盖。无人机限重严格小于 1 kg，小车限重不超过 10 kg。设备与货物按编号加锁。确认到站后才修改货物的 `site` 或 `carrier`。急停时已装载的货物保留在设备上，后续可用 `unload`。中途断开不会撤销已经发生的事件。

`resources/read` 和 `task_status` 增加 `skill`、`cargo`、`payload_kg`、`sim_battery_pct`、`events`。每个事件包含操作、地标、位置、可选货物编号和结果。巡检点为三处园区、码头、医疗站和通信塔。巡检结果只确认到点。禁飞区由 `tools/layout.py` 的 `NO_FLY` 配置，限高范围内全高禁止穿越，空中规划与轨迹检查都加安全余量。

能量参数仅用于演练。两种后端的库存和模拟电量分别保存在 `.runtime/scenarios/campus/{mode}/world.json`，跨重启保留。无人机模拟容量 60 Wh、空载 0.21 Wh/m，小车 180 Wh、空载 0.18 Wh/m。按规划段长在出发时扣除，消耗乘以 `1 + 0.25 × 载重 / 限重`。提前中止不退当前段能量，提前返回以原末段估算。常规任务需预留无人机 20%、小车 10%，无人机常规任务出发至少 25%。补能任务需足够前往充电站并保留 1%。网页任务中无人机降落上锁后才开始模拟充电，小车停稳后补能。独立往返演示仍使用悬停补能。此模型与飞控保护独立，`battery_pct` 保留底层数据，模拟补能不会给飞控电池充电。

## 无人机基准实例

本地进程名 `drone-mcp`，设备标识 `drone-01`。任务入口只接受园区地标。服务不加载大模型，不接受串口、任意地址、坐标、电机指令或改变后端的工具参数。控制对象仅限项目模拟机。

[机器可读契约](if-mcp-v1.json)由 [mcp_contract.py](../tools/mcp_contract.py) 导出。接口供团队联调，尚未与推理后端共同冻结。

## 运行

在 `campus-sim` 目录执行。使用 Python 3.12 和 venv 准备 MCP 运行环境。已按[快速开始](../README.md)安装的环境可直接复用。

```bash
python3 -m venv .runtime/mcp-venv
.runtime/mcp-venv/bin/python -m pip install -r requirements-mcp.txt
```

已安装的 MCP 环境可以直接运行下列客户端。客户端负责创建和关闭服务进程。

```bash
# 默认离线端到端检查，自动派单，无需板卡和模型
.runtime/mcp-venv/bin/python -B tools/check_mcp.py

# 只做发现、航线预览、读取状态和非法请求检查
.runtime/mcp-venv/bin/python -B tools/check_mcp.py --case discovery

# 下列每条命令都会分别启动一次园区仿真飞行
# 先启动 ./run-x500 和 ./run-qgc，确认仿真机已上锁停在 H 坪
.runtime/mcp-venv/bin/python -B tools/check_mcp.py --backend sitl --case flight
.runtime/mcp-venv/bin/python -B tools/check_mcp.py --backend sitl --case abort
.runtime/mcp-venv/bin/python -B tools/check_mcp.py --backend sitl --case stop
```

接入其他客户端时，使用 stdio 启动项目根目录下的 `drone-mcp` 可执行文件。默认 `--backend dry-run`，需要 Gazebo 时由本地配置指定 `--backend sitl`。启动器会切到项目目录，外部客户端应配置绝对路径。直接执行服务会等待标准输入中的 MCP 请求，不显示网页。

## 发现和执行

使用官方 Python SDK 的 stdio 会话和 JSON-RPC 2.0。客户端先初始化，再用 `tools/list`、`resources/list` 发现接口。工具的 `inputSchema` 和 `outputSchema` 约束参数与成功返回值。`_meta["hsa/device"]` 是项目扩展，包含设备标识、后端、地标、能力和限制。无人机可模拟携带小于 1 kg 的物资，尚未实现物理抓取或视觉巡检。1.2 m/s 和 0.65 m/s 分别限制位置指令的移动速率和竖直分量，不代表机体实测极速。

| 工具 | 参数 | 行为 |
| --- | --- | --- |
| `plan_trip` | `sites`、`trip` | 从当前站点预览路线，包含最后的降落进场段 |
| `start_trip` | `command`、`trip` | 执行校验后的动作，默认停在终点，返回任务编号 |
| `plan_route` | `sites` | 检查全程并返回分段 ENU 航点和长度，不起飞 |
| `fly` | `sites`，可选 `timeout_s` | 启动异步任务，按顺序访问并返航，返回任务编号 |
| `task_status` | `task_id` | 查看进度和最终结果，活跃任务同时续心跳 |
| `pause`、`resume` | `task_id` | 冻结去程位置指令或继续 |
| `return_home` | `task_id` | 提前返航，完成后记为 `returned` |
| `abort` | `task_id` | 取消后续访问并沿校验路线返航，完成后记为 `cancelled` |
| `emergency_stop` | 空对象 | 停止本会话当前任务，允许打断返航，按下文执行制动和降落 |

`sites` 是 1～16 个地标名组成的数组，不允许连续重复。独立往返工具 `fly`、`drive` 自动返回，不接受 BASE 作为地标。任务时限为 1～1800 秒整数，默认 180。JSON Schema 不接受多余字段。工具调用错误按 `isError` 处理，禁止改成另一个目标重试。

网页使用 `plan_trip` 和 `start_trip`。调度器把模型选出的动作和参数包装为 `command={action,args}`，自行填写 `trip.origin`（园区平面坐标，单位米）和 `trip.home`（默认 false）。只有明确要求返程时才追加 BASE，单独回家可使用 `sites=["BASE"]`。真值位置来自 Gazebo，离线演练将停靠位置写入各自场景。无人机起降位置见 [trip.py](../tools/trip.py)。充电站的机位和车位相距 1.5 m。

无人机在最后一个访问点短暂进入 `handoff` 阶段。独立排队的飞行、导航、巡检或充电任务可提交 `trip.previous`（上一单编号）和 `trip.via`（当前到站地标）接续原飞行进程。服务校验任务编号、交接时限、地标与电量。接续成功时上一单保留到点回执，下一单有独立编号。无接续时在站旁落地，充电任务落地后补能。提前返回、取消、超时与异常处理独立于正常到站流程。

每个设备服务一次只执行一个活动任务。上位机按设备和货物排队，不同设备可并行执行独立指令。以下是 `tools/call` 的参数示例。

```json
{"name":"fly","arguments":{"sites":["ZONE_A","TOWER"],"timeout_s":120}}
```

`accepted=true` 只表示请求已入队。保存 `structuredContent.task_id`，持续读状态直到 `done=true`，再核对 `phase`。只有 `completed` 表示全部访问完成。启动后如果仿真不可用或飞控自检失败，任务可能进入 `failed`。会话内保留最近 32 条完成结果，过期任务编号不能控制新任务。

## 心跳和中止

- **由 Harness 保活**。收到任务编号后立即启动轮询，每 250 毫秒读取一次 `agent://drone-01/state`，或对当前任务调用 `task_status`。等待用户输入或模型推理期间也要轮询。暂停期间同样需要心跳。已有客户端示例见 [check_mcp.py](../tools/check_mcp.py)。
- `resources/read` 返回 JSON 文本。`state` 表示空闲、忙碌、充电中或异常，`phase` 表示具体阶段。位置为园区东、北、上三元组，单位米。电量以百分数表示。电机指令缺失时为 null。仅 `backend=sitl` 且 `live=true` 的读数表示活动仿真遥测。闲置时返回最后一次快照或空值，检查 `updated` 和 `task_id`，不要将旧数据当成当前观测。
- 执行进程用单调时钟检查心跳。超过 1 秒未收到保活，或服务管道关闭，在下一次控制轮询触发软件停止。该阈值不保证机体能在一秒内停稳。任务时限触发的是有计划的返航，与断连处置不同。
- `emergency_stop` 通过当前会话的私有管道发出。SITL 也可以在另一个本地终端直接用 `./drone emergency_stop` 绕过 MCP 和模型。飞行中停止位置跟踪，速度稳定且下方净空足够时在当前位置降落。无法确认净空时保持悬停并返回 `holding` 和 `requires_intervention=true`。降落已开始时继续完成降落。中途落地可能离开 H 坪，下一次任务前需恢复仿真初始场景。
- 这是一条仿真软件控制路径。没有接入实体硬急停，未验证硬实时延迟。位置复核依赖已知静态场景，无法感知临时障碍。
- MCP 服务的标准输出只传协议消息。飞控在独立子进程中运行，任务快照和 SITL 飞行日志仍可在 `.runtime/` 中读取。离线演练使用虚拟时钟并稍作延时，方便测试控制命令。它与 SITL 分别存放状态。

## 协议回归

```bash
python3 -B -m unittest discover -s tools
python3 -B tools/mcp_contract.py > docs/if-mcp-v1.json
```

参考 [MCP 工具规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)、[资源规范](https://modelcontextprotocol.io/specification/2025-11-25/server/resources)和[官方 Python SDK](https://github.com/modelcontextprotocol/python-sdk)。本项目中的任务编号、心跳和急停语义属于设备契约，通过普通 MCP 工具和资源传递。

## 本机验收记录

2026-12-12 使用官方 Python SDK 1.30.0，客户端协商版本为 `2025-11-25`。以下数值来自本机仿真，不能用于推算真机精度或硬急停时间。

| 检查项 | 结果 |
| --- | --- |
| 离线单元测试 | 30 项通过，含接口文件一致性、路径规划、停止优先级和悬停分支 |
| stdio 客户端与离线后端 | 8 个工具及状态资源可发现，完成派单、暂停、继续、取消、提前返航、软件急停、超时、心跳丢失与客户端断连测试 |
| stdio 客户端与 PX4 SITL 正常飞行 | 约 52 秒完成 BASE → ZONE_A → TOWER → BASE。621 个位置样本，落点误差 0.075 m，自动上锁 |
| stdio 客户端与 PX4 SITL 软件急停 | 在 H 坪上方上升途中发出停止请求，制动期间最高约 1.62 m，未飞往目标，落地后自动上锁，四路电机指令归零 |

本机记录保存在项目的 `.runtime/logs/` 下。完整飞行与急停的轨迹文件分别为 `navigation-20261212-104142.csv` 和 `navigation-20261212-104250.csv`。同名 JSON 文件包含任务结果，日志目录未纳入 Git。

## 配送与巡检联调记录

2026-12-12 在本机用 `tools/check_service_trip.py --sitl` 验收。控制台选择 Mock，MCP 控制 Gazebo 小车与 PX4 SITL 无人机。指令为“把码头的8公斤物资送到医疗站，同时巡检通信塔”。下表为对应仿真回执，单位米。

| 设备 | 操作 | ENU 坐标 |
|---|---|---|
| drone-01 | 通信塔到点 | (0.042, 7.997, 2.988) |
| rover-01 | 码头装载 MED8 | (7.943, -0.023, 0) |
| rover-01 | 医疗站卸载 MED8 | (-7.941, -0.001, 0) |

计划路线最小水平间距 1.85 m。两台同时运动 21.105 秒。小车停稳，停车偏差 0.0595 m。无人机落地上锁，落点偏差 0.064 m。模拟库存中 MED8 留在医疗站。原始轨迹在本机 `.runtime/logs/` 下，飞行文件为 `navigation-20261212-123754.csv`（463 条记录），小车文件为 `rover-sitl-1f58aa406a8f494fb04478bb4e3d8804.csv`（4,486 条记录）。本轮未调用云端模型。装卸、能耗和充电均为软件逻辑，精度只反映本次仿真。
