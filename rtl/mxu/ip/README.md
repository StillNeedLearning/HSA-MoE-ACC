# W8 × A8 乘法器与 Vivado IP

[MXU Spec §4、§11](../../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_MXU模块设计Spec.md) · [点积单元](../hsa_mxu_dot16.sv) · [AMD Multiplier v12.0 PG108](https://docs.amd.com/v/u/en-US/pg108-mult-gen)

## 选择实现

`hsa_mxu_mul_wrapper.sv` 是独立的带符号 8×8 → 16 位精确整数乘法。每个 `dot16` 实例并行使用 16 个乘法器。时钟上升沿 `en=1` 时接受 `a,b`，该沿更新输出寄存器，一级流水，发射间隔一拍。停顿时 `p` 保持。数据寄存器无复位，调用方清空 valid 并屏蔽首笔前的数据。有效性与标记由外层管理。

| 构建 | 源码与设置 |
|---|---|
| 默认纯 SV | 不定义 `HSA_MXU_USE_VIVADO_IP`，使用 `always_ff` 推断乘法器 |
| 真实 IP | 定义 `HSA_MXU_USE_VIVADO_IP` 并运行 `create_mxu_ip.tcl`，生成 `hsa_mxu_mult8_ip`。模块使用 `CLK, CE, A, B, P` |
| 回退 | 取消宏，重编仿真与综合。宏设为 0 仍会使 `ifdef` 成立 |

该宏只替换乘法器，独立于 `HSA_MXU_VARIANT` 和 `SYNTHESIS`。本次未替换 FP32 转换、缩放、累加或 FIFO。FP32 IP 需另验舍入、次正规数、特殊值和停顿时序。时延或数值不匹配时不能直接切换。

在已有 Vivado 工程中先选器件和输出目录，再执行以下 Tcl。保留公共工程已有的其他宏，仿真和综合使用同一配置。IP 不使用 AXI4-Stream，不能接收独立操作数握手。

```tcl
set mxu_ip_dir [file normalize output/mxu_ip/fresh_xci]
source rtl/mxu/ip/create_mxu_ip.tcl
foreach fs [get_filesets -quiet {sources_1 sim_1}] {
    set defs [get_property verilog_define $fs]
    set_property verilog_define [lsort -unique [linsert $defs end HSA_MXU_USE_VIVADO_IP]] $fs
}
```

生成脚本要求 `xilinx.com:ip:mult_gen:12.0`。固定 Signed × Signed、8 位双输入、完整输出 [15:0]、Use_Mults、PipeStages=1、ClockEnable=true。脚本核对 IP 参数，禁止覆盖已有同名 IP，并将生成参数写入输出目录的 `hsa_mxu_mult8_ip.properties`。时钟约束由外层工程提供。综合直接包含 IP，不能只读取 stub。

## 独立验证与综合

从仓库根目录在 Vivado 2018.3 已加入 PATH 的 PowerShell 中运行。日志与 XCI 均留在忽略目录。每次使用新的输出路径。

```powershell
$root = (Get-Location).Path
$build = Join-Path $root ('output/mxu_ip/run_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
New-Item -ItemType Directory -Path $build -ErrorAction Stop | Out-Null
Push-Location -LiteralPath $build
try {
    foreach ($mode in 'rtl','ip') {
        foreach ($tcl in 'rtl/mxu/ip/check_mxu_ip.tcl','tests/mxu/ip/check_mxu_dot16.tcl','rtl/mxu/ip/ooc_mxu_mul.tcl') {
            $out = Join-Path $build (([IO.Path]::GetFileNameWithoutExtension($tcl)) + "_$mode")
            vivado -mode batch -nojournal -log "$out.log" -source (Join-Path $root $tcl) -tclargs $out $mode
            if ($LASTEXITCODE -ne 0) { throw "Vivado failed on $tcl $mode" }
        }
    }
} finally { Pop-Location }
```

### 2026-12-25 局部结果

Vivado 2018.3、XSim、`xczu9eg-ffvb1156-2-e`。两版分别对照相同的独立整数参考，测试台在 NBA 更新后采样，遇到数值、有效时序不符或超时即失败。

| 测试 | 纯 RTL | 官方 IP |
|---|---|---|
| [单乘法器](tb_hsa_mxu_mul.sv) | 65,536 对输入、1,792 次保持，PASS | 同覆盖 PASS |
| [点积](../../../tests/mxu/ip/tb_hsa_mxu_dot16.sv) | 2,048 组、256 块，PASS | 同覆盖 PASS |
| 单乘法器 OOC 综合 | 61 LUT、16 FF、0 DSP | 0 LUT、0 CLB FF、1 DSP48E2 |

点积每块 8 组，每 4 块重新开始累加，独立的 64 位整数参考核对每个有效组的 48 位结果。检查连续发射、气泡、−128 极值、指数偏移和大于 16 时贡献为零，以及末组发射后第 6 个后继上升沿的 `block_done`。

历史本机输出位于 `output/mxu_ip/`。单乘日志 `rtl2.log`、`ip2.log`，点积日志 `dot_rtl0.log`、`dot_ip0.log`，综合报告 `synth_rtl0/utilization.rpt`、`synth_ip1/utilization.rpt`。IP 子模块综合有 178 条综合警告，涉及生成库的高位补零、未连接端口、旧属性等，0 条严重警告，未发现黑盒。资源仅代表独立单乘法器综合，不能按实例数直接外推点积或整机。未用这组测试证明完整 MM、布线时序、实际功耗或实板性能。
