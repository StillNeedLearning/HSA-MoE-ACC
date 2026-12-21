# ZCU102 板载功耗采集与 PPA 测量边界

## 覆盖范围

Linux `5.15.0-1015-xilinx-zynqmp` 实际暴露 18 路 INA226，
经 `ina2xx_adc → IIO → iio-hwmon` 读取，另有两路 MAX20751。
电源轨名称依据 [UG1182 电源监控表](https://cms.fpgakey.com/uploads/files/downloadfile/20230724/062836ug1182-zcu102-eval-bd.pdf)
和板端 DT 的芯片标号、IIO phandle、I2C 地址交叉关联；
[UG1182 另一版本](https://www.farnell.com/datasheets/2371565.pdf)亦列出该映射。
这里使用的是实际 I2C/IIO 读数，不依赖电压乘电流重建功率。

默认汇总仅为 **VCCINT + VCCBRAM + VCCAUX 三路 PL 核心供电**。
排除 PS、DDR/IO、GT、FMC、稳压器损耗和其他外设。
不是整芯片功耗，更不是整板输入功耗。
不自动累加全部 18 路，也不把稳压器与 INA226 两次计入。
选择器拒绝重复物理 provider、重复轨，以及未经核实的多轨父子拓扑。

**缺失覆盖**：未发现经确认的整板 12V 输入功率通道，
其 W/J/token/Tokens/Joule 均为 N/A。
MAX20751 的 `vin` 是输入电压，不能代替整板输入功率；
DDR IO/PLL 监测也不能代表 PS/PL DDR 模组全部功耗。
18 路预期 INA226 均存在，单轨错误/缺失样本在原始报告中保留为 null。

## 已探测电源轨

下表电压、电流及功率均为首轮只读空闲窗口的样本均值，非标称值；
功率单位 mW，电压 mV，电流 mA。零值原样保留，不能解释成理想零耗电。
当前驱动量化和时序可能使 V×I 与 power_input 不相等，不据此修改任何读数。

| 芯片 | 电源轨 | I2C 节点 | mV | mA | mW |
|---|---|---|---:|---:|---:|
| U76 | VCCPSINTFP | 2-0040 | 846.60 | 1233.62 | 1047.64 |
| U77 | VCCPSINTLP | 2-0041 | 848.48 | 262.93 | 225.00 |
| U78 | VCCPSAUX | 2-0042 | 1811.05 | 10.00 | 25.00 |
| U87 | VCCPSPLL | 2-0043 | 1197.17 | 30.00 | 37.00 |
| U85 | MGTRAVCC | 2-0044 | 846.95 | 57.95 | 37.00 |
| U86 | MGTRAVTT | 2-0045 | 1816.00 | 10.02 | 25.00 |
| U93 | VCCO_PSDDR_504 | 2-0046 | 1191.71 | 164.29 | 197.21 |
| U88 | VCCOPS | 2-0047 | 1792.45 | 0.05 | 0.00 |
| U15 | VCCOPS3 | 2-004a | 1816.07 | 0.02 | 0.00 |
| U92 | VCCPSDDRPLL | 2-004b | 1812.74 | 23.40 | 37.00 |
| U79 | VCCINT | 3-0040 | 845.14 | 143.71 | 93.00 |
| U81 | VCCBRAM | 3-0041 | 847.95 | 21.05 | 25.00 |
| U80 | VCCAUX | 3-0042 | 1796.81 | 175.02 | 312.00 |
| U84 | VCC1V2 | 3-0043 | 1197.24 | 8.90 | 21.60 |
| U16 | VCC3V3 | 3-0044 | 3292.00 | 8.02 | 25.29 |
| U65 | VADJ_FMC | 3-0045 | 1796.00 | 0.00 | 0.00 |
| U74 | MGTAVCC | 3-0046 | 898.00 | 7.05 | 0.00 |
| U75 | MGTAVTT | 3-0047 | 1196.19 | 15.64 | 25.00 |

来源：`output/zcu102-power-20261220T0410567655821Z/zcu102-power-20220909T200335496262Z/report.json`。
探测记录含每个 hwmon 输入、IIO 物理路径、DT phandle、分流电阻和转换设置。
U76 实读设置为 114 Hz、4 次平均、两路转换各 1.1 ms；其他芯片逐路保存，
不假设所有芯片设置相同，不把软件轮询频率等同于硬件转换频率。

## 空闲与 Shell 双 HP 负载

最终固定周期版本的三窗口结果如下，全部为上述三路供电的时间加权均值。
实际平均周期依次为 99.233、99.560、99.247 ms；负载时单帧读取平均
90.404 ms、最大 102.370 ms，因此不保证实时截止期，不能声称所有轨同时采样。
早期读取后等待版本的全部证据另存，不覆盖、不丢弃。

| 窗口 | 实际时长 s | 样本数 | 均值 W | 峰值 W |
|---|---:|---:|---:|---:|
| 空闲 | 6.053220 | 62 | 0.430000 | 0.430 |
| 双 HP 环回 | 6.073180 | 62 | 0.431050 | 0.462 |
| 恢复空闲 | 6.054090 | 62 | 0.430529 | 0.462 |

实测差值为 +0.001050 W，恢复空闲相对初始差值为 +0.000529 W。
差值很小，未做重复窗口置信区间或独立仪表校准，不能宣称可靠的毫瓦级增量精度。
空闲 62 点均为 0.430 W；负载只有 2 点、恢复空闲只有 1 点跳到 0.462 W，
其余均为 0.430 W，不能把这些少量量化跳变解释成稳定的负载增量。
18 路采样为顺序读取，非同时采样；功率值来自传感器，能量是相邻实测点间的梯形积分。
缺失所选轨的任一样本时，总能量和时间加权功率返回 null，不补点、不外推。

环回 6.000097 s 内完成 13,867 次任务、7,099,904 行，源/目标数据校验及
seq/dma 提交计数通过；硬件 busy=345,666,793 cycles，按 PS 时钟框架
99,990,000 Hz 换算占负载窗口 57.62%。这是主机调度的重复 BIST，含间隙，
不是持续满带宽 DMA，更不是模型推理或 token 吞吐。
空闲窗口亦包含 Linux 和采样器本身的活动。

最终来源：`output/zcu102-power-20261220T0410567655821Z/zcu102-power-20220909T200850890022Z/report.json`。
先前读取后等待版本保存在同一收集目录的 `zcu102-power-20220909T200448304463Z/`。
boot_id=`810e3cdf-926f-487e-b345-0c579ab11912`。
板端日期停留在 2022 年，以本机 UTC 收集目录、monotonic_ns 和 boot_id 关联证据。

## GPU 与 FPGA PPA

历史推理列直接引用 [统一 GPU 对照](agent-model-boundary-and-ppa.md)
及 [五档量化实板报告](zcu102-qwen3-0.6b-quant-study.md)，本轮未重测模型。
GPU 功率为历史整卡传感器窗口均值；Shell 功率只含三路 PL 核心供电，
两者边界不同，不能用其比值计算 GPU/FPGA 能效提升。

| 配置 | device ms/step | host ms/step | token-step/s | GPU 进程峰值 / FPGA DDR MiB | W | J/token | Tokens/Joule |
|---|---:|---:|---:|---:|---:|---:|---:|
| RTX 4060 FP16 | 65.451 | 66.134 | 15.121 | 1318.749 | 18.849（整卡） | 1.266 | 0.790（历史 J/token 倒数） |
| ZCU102 INT8 full | 367.725 | 387.798 | 2.579 | 634.958 | N/A | N/A | N/A |
| ZCU102 FP4 full | 253.800 | 273.884 | 3.651 | 437.536 | N/A | N/A | N/A |
| ZCU102 Mixed full | 299.787 | 319.855 | 3.126 | 517.051 | N/A | N/A | N/A |
| ZCU102 FP4 subvocab | 165.868 | 167.479 | 5.971 | 286.645 | N/A | N/A | N/A |
| ZCU102 Mixed subvocab | 211.899 | 213.532 | 4.683 | 366.161 | N/A | N/A | N/A |
| ZCU102 Shell/BIST | N/A | N/A | N/A | N/A（无模型） | 见实测窗口，仅 PL 核心轨 | N/A | N/A |

GPU 功耗和历史 decode 吞吐不来自完全相同统计区间，保留原报告的 1.266 J/token，
不重新用表格两个均值相除。FPGA 当前加载 Shell/BIST，`/dev/otpu_linux` 不存在，
Qwen 推理环境未就绪，本轮不热切换 ABI，也不把 Shell 功率乘历史 Qwen 步耗时冒充能耗。
因此首版 FPGA 推理 Tokens/Joule **仍为 N/A**；只提供在未来同一实测 decode
区间有真实输出 token 数与传感器能量时使用的 `efficiency()` 聚合函数。
此项是明确未测项，不是零能耗或零吞吐。

Shell/BIST 已验收实现资源为 LUT 3341、FF 6734、BRAM 0、DSP 0，
包含 PS 互连与自检器，来自既有布局布线报告，并非本轮重新综合。
Qwen 位流及 GPU 资源统一可比项在上述引用来源中没有对应数值，标记 N/A；
不把轻量 BIST 面积套用到 Qwen 加速器。

## 复现与验证

只读探测无需 root；不运行 i2cdetect、不写 shunt、转换配置或任何传感器节点。

```sh
python3 -B power_monitor.py --probe --output probe.json
python3 -B power_monitor.py --sample 6 --interval 0.1 --output samples.json
python3 -B zcu102_power_benchmark.py --probe-only --duration 6
sudo python3 -B zcu102_power_benchmark.py --board --duration 6 --interval 0.1 \
  --shell-helper /path/to/accepted/hsa_shell_selftest.py
```

仅最后一条涉及 CSR/保留 DDR，必须复用已加载 Shell、独占设备和早期 no-map 保留区，
且帮助脚本 SHA256 必须为已验收的 `8b2fdb836bad186739704dab351a99f7f5c7fff17012a74e18cf882f4a41a6ba`。
负载退出执行 CTRL=0 并等待 HALTED/WR_IDLE；不改 RTL、驱动或位流。
输出目录必须不存在，避免覆盖任何历史证据。

```powershell
.\.venv\Scripts\python.exe -B boards/zcu102/power_monitor.py --self-test
.\.venv\Scripts\python.exe -B boards/zcu102/zcu102_power_benchmark.py --self-test
.\.venv\Scripts\python.exe -B -m pycodestyle --max-line-length=120 boards/zcu102/power_monitor.py boards/zcu102/zcu102_power_benchmark.py
```

离线 6+4 项测试覆盖单位、缺失、别名重复、父子防重复累加、后台采样、
能量积分、缺失传播、同区间能效公式、增量与无 git 降级；PC/板端均通过。
最终聚合器允许粗粒度单调时钟产生相等时间戳（积分面积为零），仍拒绝倒退时间；
这是 PC 短窗口测试暴露的兼容性修正。原始实板采集版本单独留存，
所有三窗口原始点用最终聚合器重算得到完全相同的统计值，未覆盖原始报告。
最终脚本亦完成板端只读六秒窗口；不为这一聚合边界修正重复启动 DDR 负载。
