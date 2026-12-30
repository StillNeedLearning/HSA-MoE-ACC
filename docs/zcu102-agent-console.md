# ZCU102 具身智能体控制台说明

本模块位于 `web/agent/`，与既有对话页面（`web/server.py`、`web/index.html`）完全隔离，用于在本地 PC 仿真或 ZCU102 实板 `Qwen3-0.6B`（`fp4 + int8 head`）后端下测试端侧具身控制闭环。

## 文件组成

| 文件 | 用途 |
|---|---|
| [web/agent/agent_demo_server.py](../web/agent/agent_demo_server.py) | 本地 HTTP 服务、8 地标 2.5D 园区仿真、A* 避障规划、多层安全护栏及 Mock / ZCU102 后端 |
| [web/agent/index.html](../web/agent/index.html) | 零外部依赖原生前端（Light / Dark 双主题、2.5D 园区画布、中英文语音/文本输入与实时 FPGA 遥测） |
| [web/agent/qwen3_agent_service.py](../web/agent/qwen3_agent_service.py) | ZCU102 板端常驻 `Qwen3-0.6B` 推理服务（Prefix KV 复用、受限 JSON 解码、13 项硬件计数器回传） |
| [tests/test_agent_demo.py](../tests/test_agent_demo.py) | 235 项离线功能、安全与边界回归测试 |

## 一、纯 PC 离线启动（Mock 模式）

无需板卡，从仓库根目录直接运行：

```powershell
.\.venv\Scripts\python.exe -B web/agent/agent_demo_server.py --port 8765
```

浏览器打开 `http://127.0.0.1:8765`。支持中英双语自然语言输入（如 `Fly to the charger and recharge`、`把货运码头的箱子送到研发楼A`、`先飞到通信塔扫描一下，然后去仓库C`）。

## 二、连接 ZCU102 实板运行（Qwen3-0.6B `fp4-100`）

需先在 ZCU102 上加载 100 MHz 双 HP 位流与 `/dev/otpu_linux` 驱动，随后：

1. 板端启动常驻推理服务（仅监听 `127.0.0.1:8890`）：
   ```bash
   sudo python3 -B <board_pkg_dir>/qwen3_agent_service.py --serve <board_pkg_dir>
   ```
2. PC 终端 1 开启本地 SSH 端口转发：
   ```powershell
   ssh -N -L 127.0.0.1:8890:127.0.0.1:8890 ubuntu@192.168.2.99
   ```
3. PC 终端 2 启动控制台连接板端：
   ```powershell
   .\.venv\Scripts\python.exe -B web/agent/agent_demo_server.py --backend zcu102 --agent-package <local_pkg_dir> --port 8766
   ```

浏览器打开 `http://127.0.0.1:8766` 即可在界面实时查看实板 decode 速率（`~4.18–4.25 tok/s`）、DDR 读带宽（`~1.72 GB/s`）及 13 项硬件计数器。

## 三、自动化验证

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_agent_demo.py -q
```

## 四、与 HSA-Omni-ACC-v1（`campus-sim` 园区演示）的演进关系

本目录 `web/agent/` 保持面向旧 `Qwen3-0.6B`（`/dev/otpu_linux`）的独立回归基线；面向 **LFM3-Omni-2B + HSA-Omni-ACC-v1（Profile B-v2）** 的正式园区网页演示由 [campus-sim/](../campus-sim/README.md) 承载，两者的对齐边界见 [AGENTS.md](../AGENTS.md) 与 [园区演示四端对齐 Spec](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)：

- 借鉴本目录 [qwen3_agent_service.py](../web/agent/qwen3_agent_service.py) 的“ZCU102 PS 常驻推理守护进程 + Prefix KV 复用 + 受限解码 + 硬件计数器回传”模式，在 Demo v1 定版阶段将 LFM3 的 **70-token 迷你嵌入表（560 KiB）、GBNF 掩码与 Decode 循环**下沉至 PS Linux，并通过标准 IF-01（`fixed-gbnf`）HTTP 接口对接 `campus-v2` 网页。
