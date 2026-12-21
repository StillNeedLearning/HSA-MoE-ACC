# 运行模式与依赖

当前入口为 [Harness V2](../README.md)。使用调度台前按主说明安装 MCP 环境。后续命令均从 `campus-sim/` 目录执行。推理后端决定由谁选工具，设备后端决定在哪里执行，二者单独选择。

从干净 Ubuntu 开始准备仓库外依赖、PX4 SITL、QGroundControl 和验收流程，请看[双机仿真复现手册](reproduce.md)。

| 目标 | 推理后端 | 设备后端 | 额外依赖 |
|---|---|---|---|
| 熟悉页面和任务回执 | Mock | dry-run | 无 |
| 观察 2B 的真实工具调用 | LFM3 | dry-run | 本机或转发至本机的 llama.cpp 服务 |
| 对照云端派单 | DeepSeek | dry-run | 网络、个人 API 密钥，可能计费 |
| 验证四旋翼和轮式车轨迹 | 可先用 Mock | sitl | Gazebo、PX4 SITL、MAVSDK、地面站 |

## 模型端口

控制台原生 V2 访问 `127.0.0.1:8080/v1`。模型在另一台机器时，可以将已启动的推理服务通过 SSH 转发到本地 8080。离线评测的 [B-neutral 和 carrier-source](../benchmarks/testbench/compact/progress-20261220.md#最小复现) 使用 18080，服务参数单独配置。只运行 Mock 和冻结检查时无需启动任何模型。

## 可选的 CPU 对照环境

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
