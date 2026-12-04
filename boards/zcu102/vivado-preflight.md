# Vivado 2018.3 只读体检（Step 8.1）

本入口只检查本机工具链与固定上游 RTL 的兼容性，不连接硬件、不生成位流，不创建 Step 8.2 的板级系统。检查失败也是摸底结果，应保留原始诊断，不自动修改上游语法或降低错误等级。

## 使用方法

在仓库根目录，用项目 Python 运行：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
& '.\.venv\Scripts\python.exe' boards/zcu102/vivado_preflight.py
```

默认 Vivado 路径为 `D:\Xilinx\Vivado\2018.3`，目标器件为 `xczu9eg-ffvb1156-2-e`。默认每次尝试超时 600 秒，串行运行，Vivado 最多使用两个线程。可用 `--stage-timeout` 调整为 30～1800 秒。

Vivado 2018.3 对中文路径的处理可能影响诊断，因此实际工作目录采用仓库外的 ASCII 路径：`D:\workspace\moe_lab\output\vivado-preflight\<UTC时间戳>`，也可通过 `--work-root` 指定新的 ASCII、无空格路径。路径不可含 shell／Tcl 特殊字符，工作目录不得位于上游目录中。

脚本先记录整个 `third_party/opentpu/` 的文件哈希，再把 RTL 原样复制到本轮工作目录；复制后逐文件核对字节一致。Vivado 只读取副本，所有日志、IP 生成物和临时工程保留在本轮工作目录。结束时重新核对整个上游目录；不覆盖旧实验，不运行上游构建脚本，也不写安装目录或改许可配置。

## 检查层次与结论边界

| 阶段 | 实际操作 | 能证明什么 |
|---|---|---|
| environment | `version`、`get_parts`、`get_ipdefs` | 工具版本、精确器件是否可见、PS IP 目录是否可见 |
| minimal_synth | 临时的一位寄存器核，`synth_design -mode out_of_context`，再 `opt_design` | 本次最小设计的综合／优化执行与相应许可检查；不是完整实现验收 |
| ps_ip | 内存工程中创建 `zynq_ultra_ps_e`，检查锁定／许可属性、保存 `report_ip_status`，生成 IP 输出产品 | 本次 IP 创建和输出产品生成是否可执行；不能代替完整系统的 OOC 综合、布局布线许可验证 |
| ctrl | 原样读取 `otpu_ctrl.sv` 并 RTL 展开 | 控制外壳的语法和该顶层默认参数展开 |
| package／tmem／actram／seq | 分别按依赖读取并展开 | 尽可能隔离公共包、存储与调度模块的兼容性 |
| mxu／dma／quant／vpu | 分别读取计算模块及依赖并展开 | 各模块及其公共依赖的阻塞情况 |
| slice | 上游单 slice 核心文件集、UltraScale+ DSP 技术单元 | 默认参数单 slice 的集成展开情况 |

RTL 仅执行 `read_verilog -sv` 和 `synth_design -rtl`，不进行这些上游模块的映射综合、优化、布局布线或资源性能测试；只对自建的最小寄存器核做映射综合／优化。RTL 定义为 `SYNTHESIS`、`OTPU_FPGA_INIT`，不改源码、不使用 stub，不覆盖参数；全部参数均为文件内默认值。因此不代表 0.6B 的 D=128 等生产配置已验证。

核心文件顺序参考固定上游 BCU1525 的 `vivado/create_project.tcl`：FP 包先于浮点流水、ISA 包先于使用它的模块；采用 `tech/xilinxus` 的 DSP48E2 实现及 generic RAM。没有纳入 PCIe、DDR 控制器、板顶层或真实 ZCU102 PS／PL 连接。

如果依赖包先报错，不能据此断言后续顶层自身也存在语法缺陷；报告把失败阶段、文件集和原始错误一起保存，作为阻塞链。综合错误会连带产生“module ignored”等消息，不把每条连带消息当成独立缺陷。

## 输出与退出码

顶层 `report.json` 包含：

- `passed`：所有阶段通过且上游未变化；有兼容性阻塞时为 false。
- `completed`：所有预定阶段都正常产生最终结果；有明确的 RTL 错误也可以 completed=true，启动失败、Tcl 中途退出或超时则不能视为完整体检。
- `part`、`launcher`、各阶段 Vivado 版本、完整命令、源文件清单和定义。
- `source_sha256`、`staging_byte_identical`、`upstream_unchanged` 和上游变化文件清单。
- `stages`：每阶段进程退出码、超时状态、电脑耗时、Tcl 分项状态、原始诊断、日志哈希。
- `toolchain`：器件、综合／优化探测、PS IP 创建／生成，以及 IP 状态报告中的 Included 许可证据。
- `direct_rtl_passes`：通过 RTL 展开的顶层；`blockers`：未通过阶段及其原始错误；`syntax_findings` 给出工具明确报告的不支持语法位置及源码行。
- `tool_script_read_failures`：Vivado 自身脚本读取失败，单独记录，不能归类为 RTL 语法错误。

每阶段子目录含 `console.log`、`stage.json`、`result.tsv` 和本阶段输入配置。`result.tsv` 是 Tcl 写出的键／UTF-8 十六进制值，Python 转成 JSON，避免依赖额外 Tcl JSON 库或转义错误。PS IP 阶段还保留 `ip_status.txt` 与生成目录；不收集许可证密钥内容。`probe-sources/` 保存本轮入口与说明的原始副本。错误行中的路径指向字节相同的本轮 `rtl/` 副本，可按相对路径映射回上游。

本机曾出现 Vivado 内部 `common.tcl` 等实际存在的文件被报为无法读取的情况，原因尚未定位。仅当 RTL 阶段出现 `couldn't read file` 且没有 Synth 错误行时，最多尝试 3 次，每次使用新的 `_read_retryN` 子目录，`stages[].attempts` 保留全部原始结果，主阶段结果取最后一次。真正的 RTL 语法错误、许可拒绝、超时不做这种重试。发生过重试的通过项也不代表运行环境稳定；应连同 `tool_script_read_failures` 阅读。

退出码 0 表示全部通过；退出码 1 表示发现阻塞或体检未完整完成。应同时阅读 completed、passed 和具体失败阶段，不把“脚本运行完了”写成“RTL 兼容”。最小综合的工具日志会记录实际许可尝试；若失败原因不明确，报告保持原始错误，不简单归咎于 License。

超时只终止本脚本启动的 Vivado／cmd 子进程树，保留日志后继续后续阶段；电脑耗时仅用于评估体检成本，不能当作 FPGA 延迟。报告不是 observability-v1 的实板测量报告，不填写硬件吞吐或生成 token 指标。

## 本次尚未证明的事项

本体检不验证 ZCU102 板卡／JTAG 状态、PS 初始化、DDR 可达性、AXI 连接、跨时钟域、完整模型资源容量、实际频率或数值正确性。器件可见不等于许可齐全，IP 可生成不等于板级配置正确，RTL 展开成功也不等于映射／实现成功。

先根据本轮原始结果评审控制外壳与核心是否需要适配，再单独安排 Step 8.2；本脚本不自动修复或推进下一步。
