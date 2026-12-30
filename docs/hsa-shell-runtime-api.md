# HSA Shell Runtime API

纯 Python 标准库，面向 `ID=0x48534131`、`ABI=0x00010000` 的新版 Shell；不兼容旧 `/dev/otpu_linux` ABI。
不会加载位流、改 PS 寄存器、卸载驱动或自动复位。实际硬件计数来自快照；Mock 数据始终标记 `evidence=mock`。

## 初始化与 E1 常驻程序

```python
from boards.zcu102.hsa_shell_runtime import DevMemTransport, HSAShellRuntime

with HSAShellRuntime(DevMemTransport()) as runtime:
    # __enter__ 已执行 preflight 和完整排空确认。
    program = open('/path/to/validated-program.bin', 'rb').read()
    identity = runtime.load_program(0, program, insn_count=len(program) // 32)
    runtime.write_ddr(0x100000, bytes(128))
    runtime.set_args([0x100000, 0, 0, 0, 0, 0, 0, 0])
    first = runtime.run()
    assert runtime.load_program(0, program, len(program) // 32)['reused']
    runtime.set_args([0x100000, 1, 0, 0, 0, 0, 0, 0])
    second = runtime.run()
    data = runtime.read_ddr(0x100000, 128)
```

ARG 单位、输入/输出范围和指令语义由同一已验证编译产物定义；示例不是可运行模型程序。
每条指令 32 B；原始字节数必须精确等于 `insn_count*32`，SDK 将 DDR 尾部补零到 128 B。
默认采用当前 `ICACHE=0, IMEM_WORDS=32768` 的 4096 条容量上限；本 ABI 没有 IMEM 容量寄存器，
集成者须核对构建清单。可用 `max_instructions` 显式收紧上限，不支持凭猜测放宽或启用 ICACHE。

`load_program` 检查 128 B 起始对齐、整个补齐区边界、DDR SHA256 回读和 PROG 寄存器回读，
LOAD 完成且无错后登记程序。复用要求同一 runtime、设备代次、偏移、指令数、摘要和寄存器描述符均相同，
并重新核对 DDR 摘要；不同内容或重叠 DDR 写会使缓存失效。普通 STOP 不清 IMEM。
同一 boot 内未经通知的 FPGA 重配置没有可读硬件 generation；必须关闭旧 runtime 并重新建立经构建身份确认的会话。

## 接口与地址

| API | 约束及返回 |
|---|---|
| `preflight()` | 先检查平台再访问 CSR；返回身份、Geometry、平台时钟与 boot_id 代次。确认 CALIB=11 |
| `write_ddr(offset, data, verify_sha=True)` | offset 相对 0x20000000，起点/长度均 64 B 对齐，限 1 GiB；返回实际数据摘要 |
| `read_ddr(offset, length)` | 同样 64 B 对齐；只允许已确认排空且未隔离的会话 |
| `load_program(offset, bytes, insn_count)` | 返回 offset/count/SHA256/epoch 与 reused；不解析或证明 ISA 语义 |
| `set_args(args_8)` | 精确 8 个 uint32，ARG0 在 rinit 低 32 位，逐字回读 |
| `run(clear_counters=True, timeout_s=5, snapshot=True)` | 等本轮 RUN=1、HALTED=1、WR_IDLE=1、LOADING=0且无错；返回快照与主机轮询耗时 |
| `snapshot()` | 纯写 SNAP 后先读 55 个其余字段，最后读 0x100；每路 valid/busy/stall/commits |
| `stop_and_drain(timeout_s=5)` | STOP、等待写排空，再通过硬件 all_idle 门控确认读写全空闲 |
| `quarantined` | 只读会话隔离状态；错误或超时后不可继续 DDR/装载/启动 |
| `recover_after_reset()` | Mock 可显式复位；真实 transport 不实现自动复位，抛 NotImplementedError |
| `close()` | 正常会话停核排空并释放映射/锁；隔离会话只释放资源，不声称恢复 |

预检检查 Linux root/AArch64、旧驱动未占用、FPGA manager operating、1 GiB 非 reusable no-map 预留区、
与 System RAM 无重叠、PL0 约 100 MHz 且启用、HP0/HP1 128-bit 与 HPM0 32-bit AFI。
默认 Geometry 为双 HP 128-bit；单 HP 构建用 `hp_count=1`。当前 `/dev/mem` 使用 O_SYNC 非缓存映射，
在发布、回读和 CSR 两侧执行 DSB/ISB；不是对任意缓存映射的 cache-maintenance 替代品。
通过 `/run/hsa-shell-bringup.lock` 排他拥有设备；调用者也不得在其他进程绕开该锁操作 FPGA。
Runtime 不支持并发方法调用；由单一控制线程使用。原生排空探针使用 fork，功耗线程会先停止并 join。

## 排空、快照与故障隔离

当前 STATUS 没有 RD_IDLE。HALTED 与 WR_IDLE 本身不能证明中止后的读返回已排空。
运行库先保存结果快照，再 STOP，最后使用现有 `CTRL=CLEAR` 的 `all_idle` 门控作完整排空确认。
只有硬件接受该写才开放 DDR 复用；尚未空闲的 SLVERR 用隔离子进程探测，父进程不会安装 SIGBUS 处理器。
子进程 SIGBUS 只在这一个门控探针被视为“未证明空闲”，受同一超时限制；其他异常不静默重试。
探针拒绝次数保存在 `DevMemTransport.fence_rejections`。出现 ERROR/AXI_ERR 则不再试 CLEAR，立即隔离。

**计数副作用**：完整排空确认会清硬件计数。`run()` 返回的是此前保存的硬件快照，
`clear_counters=False` 仅跳过 RUN 前的显式清零，不承诺跨多个 run 累积硬件计数。
应用应汇总每次返回的快照；即使 `snapshot=False`，停止排空确认仍会清计数。CLEAR 不清黏滞总线错误。

SNAP 是只写寄存器。绝不能用 `ctypes.c_uint32.from_buffer(...).value = value`：
CPython setter 可能先读目标，触发已定位的 SIGBUS。所有写统一通过封装的
`STR W1,[X0]; DSB SY; RET` 执行；动态代码页仅初始化时可写，之后封为只读可执行。

超时或硬件错误会尝试 STOP、丢弃程序登记并置 `quarantined=True`；不可用 CLEAR、重复 preflight 或软件超时
宣布硬件已恢复。冻结 DDR 缓冲区，先由板级所有者协调真实复位并保证旧 AXI 响应排空/隔离，
再创建新 transport/runtime、预检、重新装载和重新初始化数据。本 ABI 无软件复位寄存器，SDK 不伪造复位成功。

## 功耗挂钩

```python
from boards.zcu102 import power_monitor
runtime = HSAShellRuntime(DevMemTransport(), power_module=power_monitor)
```

只有 board transport 才启动采样。缺少模块、无传感器或采样失败时 `power=None`，并返回 `power_reason`。
采样 scope 仅 VCCINT + VCCBRAM + VCCAUX，不是整板输入功耗。短 run 可能不足以反映稳态功耗，
不得把短窗口当连续推理的能效基线。`host_ms` 覆盖 RUN/轮询/快照，不是 FPGA 计算时间；`device_ms=None`，
各 perf 计数的单位和含义由已验证核定义，SDK 不根据主机时间编造硬件性能。

## 验证与真板 smoke

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_hsa_shell_runtime.py
.\.venv\Scripts\python.exe -B boards/zcu102/hsa_shell_runtime.py --self-test
.\.venv\Scripts\python.exe -B -m pycodestyle --max-line-length=120 boards/zcu102/hsa_shell_runtime.py tests/test_hsa_shell_runtime.py
```

板端须已加载经验证的专用 **bringup/BIST** 位流；仅相同 ID/ABI 不能鉴别未来 hsa_core 的程序语义。
smoke 使用 LOAD 握手和 BIST ARG 协议，不执行真实 ISA，也不能证明未来 hsa_core 的 IMEM 装载或推理功能。

```bash
sudo python3 -B hsa_shell_runtime.py --board-smoke
# 可选：--power-monitor /path/to/power_monitor.py
```

smoke 检查预检、128B 程序发布/回读、重复装载复用、ARG、RUN、显式 SNAP、两路 HP 数据变换与停止排空。
不会加载/切换位流，不改驱动。报告写入新的 `output/hsa-runtime-smoke-<UTC>/report.json`，
标注 evidence=board。无 git 时元数据为 null；板端墙钟可能未校准，耗时统一来自单调时钟。

## 2026-12-29 Profile B-v2 园区演示对齐项

面向 `campus-sim` 园区演示（详见 [园区演示四端对齐 Spec](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md) 与 [configs/hsa-omni-b-campus.json](../configs/hsa-omni-b-campus.json)），主机运行时后续需同步以下三项：

1. **IMEM 容量上限**：Profile B-v2 将 `IMEM_WORDS` 扩至 65,536 字（**8,192 条指令**），`load_program` 的默认 `max_instructions` 需随构建清单支持 8,192（不再写死 4,096）。
2. **双 HP 与 DDR 窗口**：Profile B-v2 默认双 HP（`hp_count=2`）；1 GiB 窗口支持 `mixed-attn` 子词表镜像（~818–843 MiB），W8 全词表联调（~1.75 GiB）需同步支持 2 GiB 高窗。
3. **两阶段 PS 服务演进**：联调期由 PC 经本运行时驱动逐 token 核对，并封装为标准 IF-01（`fixed-gbnf`）HTTP 后端；演示定版在 ZCU102 PS Linux 常驻 70-token 迷你嵌入表（560 KiB）、GBNF 状态机与前缀快照恢复，在单次 HTTP 请求内复用 `HSAShellRuntime.snapshot()` 回传真实硬件遥测。
