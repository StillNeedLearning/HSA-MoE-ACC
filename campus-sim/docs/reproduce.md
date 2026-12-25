# 双机 Gazebo 仿真复现手册

本文面向 Ubuntu 24.04 x86_64。控制台、物理仿真和模型服务可分开验证。以下版本来自既有开发环境，尚未在全新系统上逐步重装验收。

## 按目标选择依赖

| 层级 | 能看到或验证的内容 | 需要下载 |
|---|---|---|
| A | 网页控制台、Mock 双机派单、离线演练 | 仓库、Python 依赖 |
| B | Gazebo 园区和四轮小车 | A + Gazebo Harmonic + Gazebo Python 绑定 + Pycairo |
| C | Gazebo 园区、小车、X500、PX4 SITL、MAVSDK 双机控制 | B + PX4 源码/子模块/编译产物 + MAVSDK |
| D | C 层使用本地 LFM3-Omni-2B 选择工具 | C + llama.cpp `llama-server` + GGUF 权重 |

手动飞行时先接入地面站并等待 PX4 自检通过。无头验收自带只读地面站，无需打开 QGroundControl。

## 需要准备的东西

### 主机

- Ubuntu 24.04 LTS，x86_64
- Python 3.12、Git、Bash、网络访问和 sudo 权限
- 建议至少 16 GB 内存、20 GB 可用磁盘。PX4 源码和构建目录、依赖、QGroundControl 和模型合计约 4.2 GB，编译过程需要额外临时空间
- 图形仿真需要可用桌面环境。无图形桌面可以使用 Gazebo headless 检查

### 版本锁定

| 组件 | 参考版本 |
|---|---|
| Ubuntu | 24.04.5 LTS |
| Gazebo | Harmonic，Gazebo Sim 8.16.0 |
| PX4 | v1.18.0，提交 `935addf1d6bec6e955b155494a52e7eb4b750eb3` |
| PX4 Gazebo 子模块 | `Tools/simulation/gz`，提交 `bb0b9cf974acf4f1bcb5f5fcf80b88841562dea9` |
| MAVSDK | 4.5.0 |
| 本地模型 | LFM3-Omni-2B Q4_K_M，SHA-256 `9f8d30e9d4fd7a9349d586e077988229b3ca0a0e4ad730897563d1eccc9893e2` |
| llama.cpp 服务 | b12977，`llama-server` SHA-256 `fda6b60b616156b6a8c8b1c151de6388121932b241bbd18f47e2fcfdbd9de141` |

不要把 `.runtime`、模型权重、PX4 编译目录或 QGroundControl 二进制提交到 Git。它们应由下载步骤生成或单独获取。

## 1. 获取代码

从包含 `campus-sim/` 的版本运行。审查尚未合入的 PR 时，先检出 PR 对应的提交。已经有该版本的工作区可直接进入 `campus-sim/`。

```bash
sudo apt-get update
sudo apt-get install -y git python3-venv
git clone https://github.com/StillNeedLearning/HSA-MoE-ACC.git
cd HSA-MoE-ACC
# 合入前审查此分支时执行，合入后直接使用 main
if [ ! -d campus-sim ]; then git switch --track origin/feat-zrh; fi
git rev-parse HEAD
cd campus-sim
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

以下是 Ubuntu 24.04 的 Gazebo Harmonic 软件源方式。已安装 8.x 的机器只需补齐 Python 绑定、Pycairo 和字体。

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
sudo apt-get install -y gz-harmonic python3-gz-msgs10 python3-gz-transport13 python3-cairo fonts-dejavu-core
gz sim --versions
```

用系统 Python 根据园区碰撞体生成网格和路面贴图，再检查场景。直接使用 `./run-x500` 时，缺失的资源会在首次启动时自动生成。更改场景后请手动重建。

```bash
/usr/bin/python3 -B tools/build.py
/usr/bin/python3 -B tools/check.py
(cd worlds && gz sdf -k campus.sdf && gz sdf -k rover/model.sdf)
(cd worlds && GZ_SIM_RESOURCE_PATH="$PWD" gz sim campus.sdf)
```

窗口中应出现园区和四轮小车。此时没有 X500，也没有 PX4 控制。

## 4. 获取并编译 PX4（C 层）

PX4 及其子模块单独获取。以下步骤使用默认路径。编译后如果程序停在等待仿真器的提示，按 Ctrl+C 退出，再核对产物。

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

> 复用已有构建时，建议在 `.runtime/PX4-Autopilot` 建立指向对应 PX4 根目录的符号链接。仿真会核对运行进程和可执行文件。

## 5. 安装飞行适配器和可选地面站

```bash
python3 -m venv .runtime/venv
.runtime/venv/bin/python -m pip install --upgrade pip
.runtime/venv/bin/python -m pip install mavsdk==4.5.0
```

若已安装 QGroundControl，可以直接启动。项目启动器使用以下路径。

```text
.runtime/qgc/squashfs-root/AppRun
```

从官方页面下载 Linux AppImage 后，按实际文件名准备入口。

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

# 终端 2，手动仿真用 QGroundControl，也可打开已安装的地面站
./run-qgc

# 终端 3，Harness 网页控制台
./campus-v2
```

等待 PX4 自检完成，在控制台选择“Gazebo 仿真”。当两台设备都显示在线后，用“仅预览”检查路线，再用“执行任务”测试动作。可先试一条双机指令。

```text
小车去医疗站，同时无人机巡检通信塔
```

结束时按 Ctrl+C 关闭 `run-x500` 和 `campus-v2`，再关闭 QGroundControl。同一园区只运行一个 X500 实例和一个控制台。

## 7. 接入模型（D 层，可选）

按[运行模式](runtime.md)准备模型服务，再从页面选择 LFM3。只想验证模型输出时也可用 A 层的离线设备或独立的 [TB-240 评测](../benchmarks/testbench/README.md)。

## 8. 验收顺序和常见故障

运行 `--sitl` 前先退出手动启动的仿真、控制台和地面站，腾出 MAVLink 端口。测试会创建临时场景和固定派单，验证小车把 MED8 从码头送到医疗站、无人机到通信塔巡检并上锁、双机运动有时间重叠。成功时输出 `PASS Gazebo + PX4 SITL`，回执写入 `.runtime/checks/sitl-fixed.json`。

```bash
.runtime/mcp-venv/bin/python -B tools/check.py
.runtime/mcp-venv/bin/python -B tools/check_v2_steps.py
.runtime/mcp-venv/bin/python -B tools/check_v2_integration.py
# 有 PX4/Gazebo 后再做完整无头检查
.runtime/mcp-venv/bin/python -B tools/check_v2_integration.py --sitl
```

| 现象 | 优先检查 |
|---|---|
| 双机起步时提示间距不足并停止 | 保留停机现场，核对 `.runtime/checks/sitl-fixed.json` 和 `.runtime/logs/`。提示值包含短时运动预测，不能当作实测碰撞。不要降低安全间距 |
| `Missing PX4 asset` | PX4 是否在 `.runtime/PX4-Autopilot`，是否完成 `make px4_sitl gz_x500` |
| Gazebo 找不到模型或材质 | 是否从 `campus-sim/` 启动，`GZ_SIM_RESOURCE_PATH` 是否由启动脚本设置 |
| X500 出现但控制台离线 | PX4 自检、MAVSDK 4.5.0、UDP 14540/14550/14580 是否被占用 |
| 只有网页没有 2B | 是否下载 GGUF 和 `llama-server`，先运行 `./lfm3 status` |
| `ModuleNotFoundError: gz` | 系统包 `python3-gz-msgs10` 和 `python3-gz-transport13` 是否安装 |
| `QGroundControl` 无法启动 | QGC 是否放到了 `.runtime/qgc/squashfs-root/AppRun`，也可先跳过 |

## 官方文档

- [Gazebo Harmonic Ubuntu 安装](https://gazebosim.org/docs/harmonic/install_ubuntu/)
- [PX4 v1.18 Ubuntu 开发环境](https://docs.px4.io/v1.18/en/dev_setup/dev_env_linux_ubuntu)
- [PX4 v1.18 Gazebo 仿真](https://docs.px4.io/v1.18/en/sim_gazebo_gz/)
- [QGroundControl 下载与安装](https://docs.qgroundcontrol.com/master/en/qgc-user-guide/getting_started/download_and_install.html)
