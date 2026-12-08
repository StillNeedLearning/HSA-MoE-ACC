# Step 8.3c-1：Linux 安全通道与小算子复核

本步骤不运行 Qwen，不更改上游，不在运行后才补一块“预留内存”。
先在内核启动前预留整段 0x20000000～0x5FFFFFFF（1 GiB），确认生效后才能 LOAD/RUN。

## 文件职责

- `linux_selftest.py`：PC 侧准备资产；板上安装预留设备树；重启后烧录与六次小算子复核。
- `linux_transport.c`：独占、仅 root 可用的固定通道驱动，无任意物理地址接口、无用户态 mmap。
- 本文：操作、回滚、证据路径与测量解释。

官方 SD 启动脚本支持 `/boot/firmware/user-override.dtb`，将其装载到 0x70000000。
安装器保留原 FIT、FSBL、内核不变，拒绝覆盖已有 override；备份当前 DTB 与 boot.scr，
删除启动临时随机种子及 initrd 地址后，添加 reserved-memory/no-map 和独立的设备节点。
重启后驱动会逐页验证整段 DDR 不在 Linux 的普通内存映射中，不能靠运行时 overlay 绕过。

## 缓存与顺序

预留区域没有 Linux 普通内存的缓存别名；驱动用 ioremap 的 Device 属性映射，
所有数据经对齐的 32 位 readl/writel 访问，不把 NumPy 指针直接映射为设备内存。
输入写入后执行屏障与读回，再允许 LOAD/RUN；读取输出前必须 HALTED → WR_IDLE。
这是一种避免数据缓存参与的首版保守方案，不是已经验证了通用缓存 DMA 驱动。
主机搬运速度不代表 HP0 峰值；后续 0.6B 性能优化须另行审查。

原启动参数 cma=1000M 在预留后无法容纳于剩余任一低地址内存段，因此仅把启动脚本
ZCU102/111 默认分支的 CMA 改成 256M，保留其他启动逻辑；新脚本生成并检查成功后才安装。
脚本重建必须解析 legacy uImage 的 64 字节头和 8 字节单组件长度表，
保留原 ARM64/OS/type 字段，重算两项 CRC，并拒绝脚本正文含二进制/嵌套长度表。
不能把某些版本 dumpimage 导出的完整 payload 直接再交给 mkimage 包装。

驱动只配置目标 PL0 时钟、HP0 对应 AFIFM2 位宽、HPM0 的 32 位控制口，并控制匹配工程的 EMIO95 复位。
不调用裸机 psu_init，不重新训练 DDR，不复位 A53，不更改其他 AXI 接口。
安装驱动前先由 Linux FPGA Manager 完成全位流加载，检查 operating 后才访问控制寄存器。

## 操作与恢复

PC 使用项目虚拟环境运行 `boards/zcu102/linux_selftest.py --stage`，
资产和编译日志放在 `D:/workspace/moe_lab/output/zcu102-linux-selftest/` 的新时间戳目录。
板上仅使用 `/home/ubuntu/opentpu-linux/` 内对应的新目录，不复制密钥，不记录 sudo 密码。

管理员步骤由操作者在自己的板卡终端执行：先安装预留配置，再配合重启；
确认 Linux 恢复后执行 `--run`，此时才加载位流和驱动并测试。
脚本从不自行调用 sudo，也不自动重启。
测试失败立即停止后续算子，保留原始输出、快照和失败报告，不把失败样本改成通过。

撤回内存预留：先停止 PL 并确认 WR_IDLE，正常关机；从 SD 启动分区移除
`user-override.dtb`，并将对应安装目录的 `boot-original.scr.uimg` 恢复为
`/boot/firmware/boot.scr.uimg` 后重新上电即可恢复原始启动配置。
若 Ubuntu 无法启动，可关电后将 SD 插回 PC，移除新增 DTB 并恢复备份的启动脚本；不动 boot.bin/image.fit。

## 验收

预留、System RAM 排除检查、驱动逐页检查均通过，且 Linux 未重启或崩溃；
LD/ST、VADD、QACT+INT8 MM 各运行两次，与已锁定的 ISA 模拟器黄金镜像完整 16 KiB 逐位一致；
采集真实 CYCLES、13 个计数器及一致 SNAP，observability-v1 工具校验通过。
语言模型/token/prefill 字段只是 v1 契约占位，不能解释为 Qwen 推理。

依据：
- https://github.com/devicetree-org/dt-schema/blob/main/dtschema/schemas/reserved-memory/reserved-memory.yaml
- https://github.com/Xilinx/linux-xlnx/blob/xlnx_rebase_v5.15_LTS_2022.1/drivers/fpga/xilinx-afi.c
- https://xilinx-wiki.atlassian.net/wiki/spaces/A/pages/18841847/Solution+ZynqMP+PL+Programming

验收结果见文末；本次只完成 Step 8.3c-1，未进入 Step 8.3c-2。

## 已发现并修正的启动脚本问题

首版安装器将带组件长度表的导出 payload 再次封装，导致 U-Boot 执行脚本立即失败，
未加载 image.fit，也未运行 Linux 下的 PL。原失败文件保留，未覆盖失败证据。
已改为直接解析原始脚本二进制、只替换 CMA 文本，再重算长度与 CRC，
离线验证原脚本/新脚本、ARM64 字段、仅一处文本变化，以及拒绝嵌套格式均通过。
首次恢复使用串口直接从 SD 加载原 image.fit 和预留 DTB，手动启动 Ubuntu 成功；
此时实际 MemTotal 2952724 KiB、CMA 262144 KiB，目标预留节点地址/大小正确。
以下分别记录后续实际验证的 SD 自动启动和 Linux 小算子，准备结果与实板证据分开保留。

修复后已完成一次真实 SD 自动启动：启动标识变更，启动参数保留 cma=256M，
no-map 节点仍存在，MemTotal/CMA 与手动启动一致；修复记录在
`D:/workspace/moe_lab/output/zcu102-linux-selftest/20261126T162818948566Z/board-evidence/repair-20220909T185112391656Z/`。

第一次 Linux 测试确认 `/proc/iomem` 的普通 System RAM 不覆盖目标区域，
FPGA Manager 加载位流进入 operating；但驱动探测以 -EPERM 停止，未发出 LOAD/RUN。
驱动最初使用的 pfn_valid 只能判断页描述符是否存在，不能判断 ARM64 普通线性映射；
现已改用该内核明确导出的 pfn_is_map_memory 逐页核对，仍保留全部预留检查。
失败报告与过滤日志已保留在上述 board-evidence 下的 run-20220909T184904758119Z 目录。

验收版本编译并部署至 `/home/ubuntu/opentpu-linux/20261126T163433896525Z`，
对应 PC 准备报告位于同名的外部输出目录；操作者执行管理员命令后，六次小算子全部通过。
板卡时钟仍为 2022 年，板端目录时间只作原始记录，顺序以 PC 目录、启动标识和流程记录为准，
不以板端墙钟日期计算性能。

## 2026-11-27 正式验收：通过

测试在 Ubuntu 22.04.1、5.15.0-1015-xilinx-zynqmp 内核下运行，没有停掉 A53 或使用裸机替代。
测试前后启动标识均为 `0b9570b7-3a9a-4e6e-8af4-fbc8c1825fd3`，SSH 在测试后正常。
设备树保留整段 1 GiB no-map，普通 System RAM 实测分为
0x00000000～0x1FFFFFFF、0x60000000～0x7FEFFFFF，以及高地址 2 GiB，均不覆盖目标区域。
驱动逐页检查通过后才注册 root 专用的 `/dev/otpu_linux`。
Linux FPGA Manager 状态为 operating，驱动成功核对 ID、REGMAP、BUILD_ID、CFG_HASH，
HP0 为 128 位、HPM0 为 32 位，Linux 报告的 PL0 时钟为 49,995,000 Hz。

| 小算子 | 两次真实 CYCLES | 设备执行时间（微秒） | 每次动态指令数 |
|---|---:|---:|---:|
| LD/ST 拷贝 | 178、174 | 3.5604、3.4803 | 3 |
| FP32 VADD | 534、534 | 10.6811、10.6811 | 5 |
| QACT + INT8 MM | 1162、1149 | 23.2423、22.9823 | 5 |

每次输入先写后读核对，运行后按 HALTED → WR_IDLE → 非缓存输出读取顺序完成；
六份完整 16 KiB 镜像均与已锁定 ISA 模拟器黄金镜像逐位一致，包括输出保护字节。
12 次 SNAP 序号为 1～12，每次读取前后相同，13 项计数器齐全；
各次 RUNNING 增量等于 CYCLES，指令计数等于 3/5/5，均经 PC 独立复核。

板上实际执行（原失败模块卸载后）：

```bash
sudo rmmod linux_transport
cd ~/opentpu-linux/20261126T163433896525Z
sudo python3 linux_selftest.py --run .
```

板端脚本成功返回 `passed: true`，正式报告为 observability-v1 / evidence: board。
报告和原始输出已原样取回 PC：

`D:/workspace/moe_lab/output/zcu102-linux-selftest/20261126T163433896525Z/board-evidence/run-20220909T185702309858Z/report.json`

PC 仓库根目录实际独立校验命令（退出码 0）：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
.\.venv\Scripts\python.exe tools/observability_report.py D:/workspace/moe_lab/output/zcu102-linux-selftest/20261126T163433896525Z/board-evidence/run-20220909T185702309858Z/report.json --output D:/workspace/moe_lab/output/zcu102-linux-selftest/20261126T163433896525Z/validation-pc
```

综合验收清单：同一 PC 输出目录中的 `acceptance.json`，18 项检查全部通过；
含六份输出/输入回读比对、计数器、启动标识、真实模块与位流哈希、源码匹配和上游完整性。
已确认上游 1173 个文件与准备前完全一致；没有向 Git 写入权重、镜像、凭据或测试日志。
先前 `pending-root-run.json` 保留为当时等待用户操作的历史状态，不是最终结果。

证据边界：这些微秒数仅是小程序的设备 RUN 时间，不含 SSH、输入装载和输出回读。
非缓存通道属于保守首版，没有验证缓存映射的 DMA 同步方案；SNAP 窗口包含 Linux 调度与轮询。
尚未测试完整 ISA、长期压力、Qwen 单层/28 层或真实文本推理，不据此推断模型瓶颈。
当前驱动保持加载，测试进程已关闭并停止 RUN；预留配置和修复后的启动脚本保留。
再次运行前须确认设备无人占用，先正常卸载本项目模块；启动文件更改均有可恢复备份。
