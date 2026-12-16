# 双机 Gazebo 仿真复现手册

本文对应分支 `codex/campus-sim-harness-v2`，用于在一台干净的 Ubuntu 24.04 x86_64 电脑上复现园区、小车、PX4 X500 和 Harness。它目前是本地草稿，尚未提交到远端。

## 先看清复现层级

| 层级 | 能看到或验证的内容 | 需要下载 |
|---|---|---|
| A | 网页控制台、Mock 双机派单、离线演练 | 仓库、Python 依赖 |
| B | Gazebo 园区和四轮小车 | A + Gazebo Harmonic + Gazebo Python 绑定 |
| C | Gazebo 园区、小车、X500、PX4 SITL、MAVSDK 双机控制 | B + PX4 源码/子模块/编译产物 + MAVSDK |
| D | C 层使用本地 LFM3-Omni-2B 选择工具 | C + llama.cpp `llama-server` + GGUF 权重 |

QGroundControl 是观察和调试用地面站。后台验收可以不启动它。它不是 Harness、飞控或 Gazebo 的替代品。

## 需要准备的东西

### 主机

- Ubuntu 24.04 LTS，x86_64
- Python 3.12、Git、Bash、网络访问和 sudo 权限
- 建议至少 16 GB 内存、20 GB 可用磁盘。PX4 源码和构建目录、依赖、QGroundControl 和模型合计约 4.2 GB，编译过程需要额外临时空间
- 图形仿真需要可用桌面环境。无图形桌面可以使用 Gazebo headless 检查

### 版本锁定

| 组件 | 本次验证版本 |
|---|---|
| 项目 | `02e1646`，分支 `codex/campus-sim-harness-v2` |
| Ubuntu | 24.04.5 LTS |
| Gazebo | Harmonic，Gazebo Sim 8.x |
| PX4 | v1.18.0，提交 `935addf1d6bec6e955b155494a52e7eb4b750eb3` |
| PX4 Gazebo 子模块 | `Tools/simulation/gz`，提交 `bb0b9cf974acf4f1bcb5f5fcf80b88841562dea9` |
| MAVSDK | 4.5.0 |
| 本地模型 | LFM3-Omni-2B Q4_K_M，SHA-256 `9f8d30e9d4fd7a9349d586e077988229b3ca0a0e4ad730897563d1eccc9893e2` |
| llama.cpp 服务 | b12977，`llama-server` SHA-256 `fda6b60b616156b6a8c8b1c151de6388121932b241bbd18f47e2fcfdbd9de141` |

不要把 `.runtime`、模型权重、PX4 编译目录或 QGroundControl 二进制提交到 Git。它们应由下载步骤生成或单独获取。

## 1. 获取代码

```bash
git clone -b codex/campus-sim-harness-v2 \
  https://github.com/StillNeedLearning/HSA-MoE-ACC.git
cd HSA-MoE-ACC/campus-sim
git rev-parse HEAD                 # 应为当前分支记录的提交
```

## 2. 最小控制台复现（A 层）

```bash
python3 -m venv .runtime/mcp-venv
.runtime/mcp-venv/bin/python -m pip install --upgrade pip
.runtime/mcp-venv/bin/python -m pip install -r requirements-mcp.txt
./campus-v2 --preview-only '小车去码头'
./campus-v2
```

命令行预览应返回 `"stage": "preview"`。网页打开 `http://127.0.0.1:8782/`，选择“离线演练”和 Mock，输入“小车去医疗站，同时让无人机去通信塔”。此层不需要 Gazebo、PX4、QGroundControl、模型权重或 API 密钥。

## 3. 安装 Gazebo 并复现园区（B 层）

以下是 Ubuntu 24.04 的 Gazebo Harmonic 软件源方式。已安装 8.x 的机器只需确认 `gz sim --versions`。

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git build-essential \
  python3-venv python3-pip
sudo mkdir -p /usr/share/keyrings
curl -fsSL https://packages.osrfoundation.org/gazebo.gpg | \
  sudo tee /usr/share/keyrings/pkgs-osrf-archive-keyring.gpg >/dev/null
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/pkgs-osrf-archive-keyring.gpg] https://packages.osrfoundation.org/gazebo/ubuntu-stable noble main" | \
  sudo tee /etc/apt/sources.list.d/gazebo-stable.list >/dev/null
sudo apt-get update
sudo apt-get install -y gz-harmonic python3-gz-msgs10 python3-gz-transport13
gz sim --versions
```

检查仓库自带的园区和小车模型。

```bash
(cd worlds && gz sdf -k campus.sdf && gz sdf -k rover/model.sdf)
(cd worlds && GZ_SIM_RESOURCE_PATH="$PWD" gz sim campus.sdf)
```

窗口中应出现园区和四轮小车。此时没有 X500，也没有 PX4 控制。

## 4. 获取并编译 PX4（C 层）

PX4 不是本仓库的 Git 子目录。把它放在项目自己的 `.runtime/PX4-Autopilot`，不要放进 Git 工作区的跟踪文件中。

```bash
mkdir -p .runtime
git clone --branch v1.18.0 --recurse-submodules \
  https://github.com/PX4/PX4-Autopilot.git .runtime/PX4-Autopilot
cd .runtime/PX4-Autopilot
git checkout 935addf1d6bec6e955b155494a52e7eb4b750eb3
git submodule update --init --recursive
# PX4 官方 Ubuntu 开发环境安装脚本，会安装编译工具和系统依赖
bash Tools/setup/ubuntu.sh
# 回到 PX4 根目录编译 Gazebo X500 SITL
PX4_GZ_STANDALONE=1 make px4_sitl gz_x500
cd ../..
```

验收文件必须存在。

```bash
test -x .runtime/PX4-Autopilot/build/px4_sitl_default/bin/px4
test -f .runtime/PX4-Autopilot/Tools/simulation/gz/models/x500/model.sdf
test -f .runtime/PX4-Autopilot/Tools/simulation/gz/models/x500_base/model.sdf
test -f .runtime/PX4-Autopilot/build/px4_sitl_default/src/modules/simulation/gz_plugins/libMotorFailurePlugin.so
```

> 当前代码的 `run-x500` 支持 `PX4_ROOT`，但 `tools/sitl.py` 的验收路径仍按默认 `.runtime/PX4-Autopilot` 检查。第一次复现请使用默认路径。改用其他 PX4 路径前需要先修正这一处路径一致性问题。

## 5. 安装飞行适配器和可选地面站

```bash
python3 -m venv .runtime/venv
.runtime/venv/bin/python -m pip install --upgrade pip
.runtime/venv/bin/python -m pip install mavsdk==4.5.0
```

QGroundControl 从其官方 Linux 下载页获取 AppImage。放置并解包为下面的入口，或者直接启动已安装的地面站。

```text
.runtime/qgc/squashfs-root/AppRun
```

下载 QGroundControl 的 Linux AppImage 后，按实际文件名准备入口：

```bash
mkdir -p .runtime/qgc
chmod +x ~/Downloads/QGroundControl*.AppImage
cd .runtime/qgc
~/Downloads/QGroundControl*.AppImage --appimage-extract
cd ../..
test -x .runtime/qgc/squashfs-root/AppRun
```

地面站只用于观察 PX4 状态。没有它也可以进行无头集成检查。

## 6. 启动双机仿真

分别打开终端，均在 `campus-sim/` 目录。

```bash
# 终端 1，Gazebo 园区 + PX4 X500
./run-x500

# 终端 2，可选的 QGroundControl
./run-qgc

# 终端 3，Harness 网页控制台
./campus-v2
```

等待 PX4 自检完成，在控制台选择“Gazebo 仿真”。当两台设备都显示在线后，用“仅预览”检查路线，再用“执行任务”测试动作。推荐第一条指令为：

```text
小车去医疗站，同时无人机巡检通信塔
```

结束时按 Ctrl+C 关闭 `run-x500` 和 `campus-v2`，再关闭 QGroundControl。不要同时启动两个 X500，也不要让 V1 和 V2 控制同一场景。

## 7. 本地 2B（D 层，可选）

控制台的本地模型需要 llama.cpp 的 `llama-server` 和 LFM3-Omni-2B Q4_K_M 权重。将二者放在：

```text
.runtime/lfm3/llama-b12977/llama-server
.runtime/lfm3/LFM3-Omni-2B-Q4_K_M.gguf
```

在 [llama.cpp b12977 发布页](https://github.com/ggml-org/llama.cpp/releases/tag/b12977)下载 Linux x64 CPU 构建，把 `llama-server` 和同目录的动态库放进 `llama-b12977/`。在 [LFM3-Omni-2B-GGUF](https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF)下载 `LFM3-Omni-2B-Q4_K_M.gguf`。本项目只做文本调度，不需要 `mmproj` 文件。

核对权重 SHA-256 后运行：

```bash
sha256sum .runtime/lfm3/LFM3-Omni-2B-Q4_K_M.gguf
./lfm3 start
./lfm3 status
```

控制台中选择“本地 LFM3 · 2B”。模型下载地址和版本记录见 `docs/runtime.md`。当前记录的权重页面是 [LFM3-Omni-2B-GGUF](https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF)。云端 DeepSeek 是独立对照项，不是仿真启动依赖，也不要把 API 密钥写入仓库。

## 8. 验收顺序和常见故障

```bash
.runtime/mcp-venv/bin/python -B tools/check.py
.runtime/mcp-venv/bin/python -B tools/check_v2_steps.py
.runtime/mcp-venv/bin/python -B tools/check_v2_integration.py
# 有 PX4/Gazebo 后再做完整无头检查
.runtime/mcp-venv/bin/python -B tools/check_v2_integration.py --sitl
```

| 现象 | 优先检查 |
|---|---|
| `Missing PX4 asset` | PX4 是否在 `.runtime/PX4-Autopilot`，是否完成 `make px4_sitl gz_x500` |
| Gazebo 找不到模型或材质 | 是否从 `campus-sim/` 启动，`GZ_SIM_RESOURCE_PATH` 是否由启动脚本设置 |
| X500 出现但控制台离线 | PX4 自检、MAVSDK 4.5.0、UDP 14540/14550/14580 是否被占用 |
| 只有网页没有 2B | 是否下载 GGUF 和 `llama-server`，先运行 `./lfm3 status` |
| `ModuleNotFoundError: gz` | 系统包 `python3-gz-msgs10` 和 `python3-gz-transport13` 是否安装 |
| `QGroundControl` 无法启动 | QGC 是否放到了 `.runtime/qgc/squashfs-root/AppRun`，也可先跳过 |

## 目前仍需确认的交付缺口

- 没有把 PX4、Gazebo、QGroundControl、llama.cpp 或 GGUF 二进制提交到仓库
- 没有在全新机器上从零跑完 C 层和 D 层
- `PX4_ROOT` 非默认路径的检查逻辑尚未统一
- 还没有自动下载脚本、版本锁文件和一键 `doctor` 检查

因此，本文是**完整复现所需清单与手工教程**，不是已经在干净机器验收过的一键安装器。学长按 A→B→C→D 的顺序执行，能明确定位缺少的是哪一层。

## 官方文档

- [Gazebo Harmonic Ubuntu 安装](https://gazebosim.org/docs/harmonic/install_ubuntu/)
- [PX4 v1.18 Ubuntu 开发环境](https://docs.px4.io/v1.18/en/dev_setup/dev_env_linux_ubuntu)
- [PX4 v1.18 Gazebo 仿真](https://docs.px4.io/v1.18/en/sim_gazebo_gz/)
- [QGroundControl 下载与安装](https://docs.qgroundcontrol.com/master/en/qgc-user-guide/getting_started/download_and_install.html)
