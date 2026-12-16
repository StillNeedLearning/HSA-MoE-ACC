# 运行模式与依赖

当前入口为 [Harness V2](../README.md)。使用调度台前按主说明安装 MCP 环境。只看 3D 场景可直接跳到[安装 Gazebo Harmonic](#安装-gazebo-harmonic)。后续命令均从 `campus-sim/` 目录执行。推理后端决定由谁选工具，设备后端决定在哪里执行，二者单独选择。

从干净 Ubuntu 开始准备仓库外依赖、PX4 SITL、QGroundControl 和验收流程，请看[双机仿真复现手册](reproduce.md)。

| 目标 | 推理后端 | 设备后端 | 额外依赖 |
|---|---|---|---|
| 熟悉页面和任务回执 | Mock | dry-run | 无 |
| 观察 2B 的真实工具调用 | LFM3 | dry-run | 本机 llama.cpp 和 GGUF |
| 对照云端派单 | DeepSeek | dry-run | 网络、个人 API 密钥，可能计费 |
| 验证四旋翼和轮式车轨迹 | 可先用 Mock | sitl | Gazebo、PX4 SITL、MAVSDK、地面站 |

## 本地推理

复现环境使用 [llama.cpp b12977](https://github.com/ggml-org/llama.cpp/releases/tag/b12977) 的 Linux x64 CPU 构建和 [LFM3-Omni-2B Q4_K_M](https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF/blob/d508b88f08a5b4286f2d2805a6a8d69a0ff44c72/LFM3-Omni-2B-Q4_K_M.gguf)。保持可执行文件和配套动态库在同一目录。模型 SHA-256 为 `9f8d30e9d4fd7a9349d586e077988229b3ca0a0e4ad730897563d1eccc9893e2`。

```text
.runtime/lfm3/
├── LFM3-Omni-2B-Q4_K_M.gguf
└── llama-b12977/
    ├── llama-server
    └── … 配套动态库
```

```bash
./lfm3 start
./lfm3 status
./campus-v2 --engine lfm3 --preview-only '请让无人机飞到通信塔。'
```

[`lfm3`](../lfm3) 通过用户级 systemd 启动本机服务，监听 `127.0.0.1:8080`。使用四线程、8192 token 上下文、单并发、温度 0、关闭思考、物理批大小 64。网页端运行 `./campus-v2` 后选择本地 LFM3。日志和停止命令分别为 `./lfm3 logs` 和 `./lfm3 stop`。模型服务及控制台重启后加载各自的修改。

## 云端对照

[推理参数](../tools/model_config.py)指定 DeepSeek 官方接口。使用时从本机环境变量 `DEEPSEEK_API_KEY` 读取密钥。用户指令、设备和库存等上下文会发送到该服务。不要把密钥写入仓库、测试指令或日志。

## 安装 Gazebo Harmonic

**仅 3D 物理仿真需要这一步。** 仓库提供园区、道路、材质和四轮车。Gazebo 需另行安装，`requirements-mcp.txt` 只负责调度台的 Python 依赖。本项目验证环境为 Ubuntu 24.04 LTS x86_64、Gazebo Harmonic（Gazebo Sim 8.16.0）。先运行 `gz sim --versions`，已有 8.x 时可直接做下面的加载检查。

### 首次安装

以下命令适用于 Ubuntu 24.04。参考 [Gazebo Harmonic 官方 Ubuntu 安装指南](https://gazebosim.org/docs/harmonic/install_ubuntu/)。若已有 OSRF Gazebo 软件源，可跳过第一组命令。已有 Gazebo Classic 11 的机器请先查看官方共存说明，默认安装可能发生包冲突。

```bash
sudo apt-get update
sudo apt-get install ca-certificates curl
keyring=/usr/share/keyrings/pkgs-osrf-archive-keyring.gpg
curl -fsSL https://packages.osrfoundation.org/gazebo.gpg | sudo tee "$keyring" >/dev/null
echo "deb [arch=$(dpkg --print-architecture) signed-by=$keyring] https://packages.osrfoundation.org/gazebo/ubuntu-stable noble main" | sudo tee /etc/apt/sources.list.d/gazebo-stable.list >/dev/null
```

安装模拟器和设备适配器使用的系统 Python 绑定。

```bash
sudo apt-get update
sudo apt-get install gz-harmonic python3-gz-msgs10 python3-gz-transport13
gz sim --versions
/usr/bin/python3 -c 'from gz.transport13 import Node; from gz.msgs10.pose_v_pb2 import Pose_V; print("Gazebo Python OK")'
```

### 加载园区

以下命令从 `campus-sim/` 运行。括号内先进入 `worlds/`，确保校验器能找到相对路径 `rover/model.sdf`。两次校验都应显示 `Valid.`。

```bash
(cd worlds && gz sdf -k campus.sdf && gz sdf -k rover/model.sdf)
(cd worlds && GZ_SIM_RESOURCE_PATH="$PWD" gz sim campus.sdf)
```

窗口打开后应看到园区和小车，点击播放即可开始仿真。此时还没有 X500，无人机由下节的启动器生成。若遇到模型或贴图缺失，请检查 [worlds](../worlds/) 下的 `rover/` 和 `assets/` 是否完整。

没有图形桌面时，可以只启动仿真服务运行 10 步。以下命令使用独立通信分区，成功时自动退出，不启动飞控。

```bash
(cd worlds && GZ_IP=127.0.0.1 GZ_PARTITION="campus_docs_$$" GZ_SIM_RESOURCE_PATH="$PWD" timeout 25s gz sim -s -r --iterations 10 campus.sdf)
```

## 双机物理仿真

先关闭单独打开的园区。安装 Gazebo 后，还需在本机另行准备以下组件，仓库中不包含这些二进制程序和构建目录。

- [PX4 v1.18.0 的 Gazebo 仿真环境](https://docs.px4.io/v1.18/en/sim_gazebo_gz/)，包含 `px4_sitl_default` 构建、Gazebo 插件、X500 模型。默认路径为 `.runtime/PX4-Autopilot`。可将 `PX4_ROOT` 指向另一份已构建目录。
- 飞行适配器使用独立的 Python 3.12 环境 `.runtime/venv`。在 `campus-sim/` 中用 `python3 -m venv .runtime/venv` 创建，再用 `.runtime/venv/bin/python -m pip install mavsdk==4.5.0` 安装本次验证的版本。
- [QGroundControl 官方下载与安装](https://docs.qgroundcontrol.com/master/en/qgc-user-guide/getting_started/download_and_install.html)。[`run-qgc`](../run-qgc) 预期解包入口在 `.runtime/qgc/squashfs-root/AppRun`，也可独立启动已安装的地面站。

在不同终端依次启动 `./run-x500`、地面站和 `./campus-v2`。等待 PX4 仿真自检就绪，确认两个模拟设备在线再选 Gazebo。不要同时运行两个 X500 实例或让 V1 和 V2 共同控制同一场景。仿真结束时分别关闭服务。

## 常用检查

```bash
# 不需要 Gazebo、板端服务或云端密钥
.runtime/mcp-venv/bin/python -B tools/check.py
.runtime/mcp-venv/bin/python -B tools/check_v2_steps.py
.runtime/mcp-venv/bin/python -B tools/check_v2_integration.py
```

第一条检查地图，第二条在隔离演练中检查只读和顺序执行，第三条临时绑定本机回环端口检查 Web 与两个 stdio MCP 进程。不要给离线检查加 `--sitl`。
