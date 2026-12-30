# MXU 验证与首轮评估

**结论（2026-12-26）**　B 版 W8 的独立矩阵单元已通过逐位和事务对照。建议用 R1 做功能参照，用 R3 继续测跨块流水。R2 给出 LUT 与 DSP 的替换方案。三者均未完成系统时序签核。上游 R0 在相同无阻塞存储激励下仍显著更快。

[实现及接口](../../rtl/mxu/README.md) · [输入、版本及复现](vectors/README.md) · [Vivado IP](../../rtl/mxu/ip/README.md) · [固定架构要求](../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_MXU模块设计Spec.md)

> 第二轮请看[矩阵阵列实验与 PPA](../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_MXU计算阵列优化与PPA评估.md)和本文末尾。下列首轮数据保留作回归参照。

## 1. 在仓库根目录运行

Windows 使用 `wsl.exe -d OpenTPU-Ubuntu --cd /mnt/e/LocalGitCode/HSA-MXU-myh`，下列命令在 Bash 执行。需要 Verilator 5.020、C++、make 和带 NumPy 的 Python。临时构建放在 WSL 文件系统，真实权重和生成数据留在被忽略的 `output/`。不提供预生成 IP 和大模型。

```bash
set -e
mkdir -p output/mxu
bash rtl/scripts/check_rtl.sh
for v in 1 2; do
    verilator --lint-only --sv -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM \
        --top-module hsa_mxu -GPROFILE=2 "-GHSA_SCAFFOLD=1'b0" \
        -GVARIANT=$v -f rtl/filelists/hsa_mxu.f
    export MXU_BUILD=$(mktemp -d)
    MXU_VARIANT=$v bash tests/mxu/scripts/run_mxu_test.sh
    cp "$MXU_BUILD/Vtb_hsa_mxu" output/mxu/test_v$v
done
bash tests/mxu/scripts/run_mxu_arith.sh
py=/opt/opentpu/venv/bin/python
"$py" -B tests/mxu/vectors/generate_vectors.py --random 1000 --output output/mxu/generated
"$py" -B tests/mxu/scripts/sweep_mxu.py output/mxu/test_v1 output/mxu/test_v2
python3 -B tests/mxu/reference/run_r0.py
```

默认使用三个小型合成向量。按照 [采集说明](vectors/README.md) 生成真实样本后，可在循环前 `export MXU_REAL=output/mxu/real`。只跑一个输入时提供 `+vector=路径 +seed=17`。`+clean` 固定一拍返回且无回压，`+instant` 覆盖 A/B 请求接受与返回同拍。默认三组种子 17、42、97 含随机授权、两路 1/20 拍反序到达、延迟 go、TMEM 读重放和连续写阻塞。退出码、PASS 和记分板应同时符合预期。运行目录或 WSL 会话变化后，不依赖上一次的 `/tmp` 路径。

### 复查真实 MM 的全部输出列

沿用采集说明中的环境变量、适配、模型和轨迹。以下动作需要本机外部资产，不能用合成数据代替。

```bash
py=/opt/opentpu/venv/bin/python
export OMP_NUM_THREADS=3 OPENBLAS_NUM_THREADS=1 HF_HUB_OFFLINE=1
"$py" -B -u tests/mxu/vectors/extract_lfm3_vectors.py --whole \
  --adapter '/mnt/e/NJU课题组/D-Smart/MoE_FPGA/_spec_work/lfm3_omni_isa' \
  --model /mnt/f/OpenTPU/models/LFM3-Omni-2B \
  --data /mnt/e/LocalGitCode/HSA-MoE-ACC/web/LFM3-Omni-2B-Visual/public/data \
  --output output/mxu/full_capture
"$py" -B tests/mxu/vectors/generate_vectors.py --random 1000 \
  --capture output/mxu/full_capture --output output/mxu/whole
python3 -B tests/mxu/reference/run_r0.py --real output/mxu/whole --label _whole
```

`--whole` 保留 p16 每个代表性静态形状及标志的第一笔 MM 全部 M、N、K，分别采下投影初次与 ACC，以及词表首块和尾块。输出和 DDR 存址重映射到独立 BFM。M、N、K 指 ACT 行数、输出列数和物理归约维度。每一条是模型编译后的矩阵指令，可能只是原算子的一块。p16 共有 938 次动态 MM，本次选 14 条，没有把 24 层串接到 RTL。

## 2. 验收矩阵与证据

| 验证层 | 输入与断言 | 实测结果及本地证据 |
|---|---|---|
| [独立金模](model/mxu_golden.py) ↔ ISA | 固定种子 1225，完整 32K 局部 TMEM 比较，含未写区。真实权重 24 层参考为 64K，p0～16 程序及 p15、p16 全量 logits 哈希复核 | 1003 组合成及 14 条完整宽度 MM 通过，`output/mxu/{full_capture,whole}.log` |
| [算术单测](tb/tb_hsa_mxu_arith.sv) | 穷举有符号 8 位输入对、偏移和 >16、带气泡累加，48 位极值与 RNE 平局、ACC、ASCALE | 65536 对、1 条尺度流、9 个 epilogue 用例通过，`base_arith.log` |
| [模块测试](tb/tb_hsa_mxu.sv) 和 [协议断言](assertions/hsa_mxu_sva.sv) | start/go、握手保持、逐位写回、bank 预译码、TQ 下丢读重试及 gnt=0 成功读、末写、错码及事务计数。访问、点积、写阻塞期间分别复位。前端同步丢弃在途响应 | R1、R3 均覆盖 17 项非法命令及 3 种复位，测试输入含 3 个合成和 12 个真实裁列样本。见 `strict1.log`、`strict2.log` |
| [边界扫描](scripts/sweep_mxu.py) | 47 组 ISA 逐位比较，含 M=16、KB=128、ab+KB=128、k0=255、跨尺度行；两种实现 × 无回压/有回压 | 188 次通过，`sweep/cycles.csv`。同时检查传输计数和无回压节省公式 |
| [上游对照](reference/run_r0.py) | 相同 BFM 和数值参考，每个写地址只能提交一次。R0 使用 generic、TQ=1，临时语法适配见向量说明 | 3 合成＋12 裁列，45 次通过。3 合成＋14 全列，51 次通过。`r0_compare/summary_all.csv`、`summary_all_whole.csv`。R0 上游保留 38 条 WIDTHEXPAND 和 4 条 WIDTHTRUNC |
| [XSim](ip/check_mxu_full.tcl) | 2018.3 真实 mult_gen 与 SV，VARIANT=1/2，固定一拍 A/B，使用同一记分板 | 四种组合各 15 条，含 12 条裁列。`output/mxu_ip/full*.log`。真实 IP 不以 Verilator 占位模型替代 |

除特别注明外，实验文件位于本地 `output/mxu/`。框架结构检查另有 `fullcheck.log`，包含 26 次正向展开与 24 项预期拒绝。它不能替代功能回归。未覆盖任意浮点特殊值、错误的乱序返回、复位后前端残留响应或整网结果。

## 3. 单条 MM 的实测周期

Verilator 5.020、W8、WG=1、start 后下一拍 go。无回压，DDR A/B 各自每拍可收一次且延迟一拍，ACT/TMEM 读一拍。计数含 start、done 拍。下表为全列样例，所有对照都重用上游数值语义。

| 样例 | M×N×K | R0 原始 | R1 基础 | R3 跨块 | R1→R3 周期降幅 |
|---|---|---:|---:|---:|---:|
| inProj | 1×6144×2048 | 98,363 | 1,886,212 | 1,241,092 | 34.2% |
| gate / up 各一条 | 1×768×2048 | 12,347 | 235,780 | 155,140 | 34.2% |
| down | 1×2048×768 | 12,337 | 260,100 | 188,420 | 27.6% |
| down ACC | 1×2048×768 | 12,346 | 264,196 | 192,516 | 27.1% |
| QK + RMAX | 4×17×128 | 82 | 1,402 | 1,402 | 0% |
| PV + ASCALE | 4×128×128 | 564 | 11,532 | 11,532 | 0% |
| LM Head 首块 | 1×8192×2048 | 131,131 | 2,514,948 | 1,654,788 | 34.2% |
| LM Head 尾块 | 1×5120×2048 | 81,979 | 1,571,844 | 1,034,244 | 34.2% |
| **14 条真实样例之和** | 各取一次，不按频率加权 | **419,391** | **8,087,014** | **5,361,494** | **33.7%** |

- R3 每个非末块可提前 7 拍，节省 `7×(KB−1)×N×ceil(M/4)`。gate 一条省 `7×15×768=80,640` 拍。QK 和 PV 只有一块，不能从该机制获益。
- 三版各写 29,272 个结果字，B 各 418,193 次。A 从 R0 的 418,065 次降到 42,025 次。请求次数只代表当前接口，前端合并、重复命中和 HP 字节量另测。
- R3 总周期仍是 R0 的 12.78 倍。按单行 2048 维估算，16 块每块需 8 次 16 项乘法和 2 拍读入，每列仅取数与发射就有 160 拍，另有整行等待与串行后处理。R0 的吞吐不能从相同端口宽度推出。R0 未同约束实现，不能比较其实际频率或板端功耗。
- 固定同一组合成 gate 权重，M=1/2/4 时，R3 分别为 155,140 / 166,660 / 189,700 拍，A 和 B 始终是 1,152 与 12,288 次。多行复用减少每行请求，计算量和输出数仍随 M 增长。

## 4. Vivado 2018.3 与时序

PowerShell 在工作树根运行，工具需在 PATH 中。以下为复查命令，重新构建时使用独立目录。XSim 脚本仅在生成目录中改写不兼容的随机种子与激励选择，保留 DUT 和向量记分板。

```powershell
$root = (Get-Location).Path
$base = Join-Path $root ('output/mxu/verify_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
New-Item -ItemType Directory -Path $base -ErrorAction Stop | Out-Null
Push-Location -LiteralPath $base
try {
    foreach ($m in 'ip','rtl') {
        foreach ($v in 1,2) {
            vivado -mode batch -nojournal -log "$m$v.log" -source "$root/tests/mxu/ip/check_mxu_full.tcl" -tclargs "$base/xsim_$m$v" $m $v "$root/output/mxu/real"
            if ($LASTEXITCODE) { throw "XSim $m $v" }
        }
    }
    foreach ($name in 'R1','R2','R3') {
        $m = if ($name -eq 'R2') { 'ip' } else { 'rtl' }
        $v = if ($name -eq 'R3') { 2 } else { 1 }
        New-Item -ItemType Directory -Path $name -ErrorAction Stop | Out-Null
        Push-Location -LiteralPath $name
        try {
            vivado -mode batch -source "$root/tests/mxu/scripts/mxu_ooc.tcl" -tclargs $m 100 $v
            if ($LASTEXITCODE) { throw "OOC $name" }
        } finally { Pop-Location }
    }
    vivado -mode batch -source "$root/tests/mxu/scripts/mxu_timing.tcl" -tclargs R1 R2 R3
    if ($LASTEXITCODE) { throw 'timing review' }
} finally { Pop-Location }
```

本机历史运行目录为 `output/mxu/R1`、`R2`、`R3`，器件 `xczu9eg-ffvb1156-2-e`。2026-12-25 完成三套 OOC 布线。后两套在出报告时中止，12-26 用原 `routed.dcp` 恢复缺失报告并拆分路径。各版布线错误数均为 0。下表用 `route_util.rpt`、`route_timing.rpt`、`path_groups.csv` 和 `power_vectorless.rpt`，不含板壳与其他核。

| 路径 | LUT | FF | BRAM36 等效 | DSP | WNS / TNS (ns) | WHS / THS (ns) | 内部 WHS (ns) | 动态估算 |
|---|---:|---:|---:|---:|---|---|---:|---:|
| R1 | 10,468 | 9,188 | 14.5 | 21 | +2.407 / 0 | −0.078 / −78.396 | +0.030 | 66 mW |
| R2 | 6,560 | 8,164 | 14.5 | 85 | +2.501 / 0 | −0.078 / −78.319 | +0.041 | 83 mW |
| R3 | 10,472 | 9,188 | 14.5 | 21 | +2.711 / 0 | −0.078 / −78.411 | +0.041 | 70 mW |

**时序未签核。** 100 MHz，输入及输出 max 1 ns、min 0 ns。三版最差保持路径均由 `mx_rdata[12]` 到 `alpha`，保持失败端点分别为 1277、1272、1277。内部寄存器间最差保持为正。未指定实际 HD.CLK_SRC 和外部端口布线位置。保留失败项，集成真实 TMEM 和片上时钟后再检查所有路径与时序角，不能用放宽 min 或降低频率代替修复。建立关键路径均经过 w4、地址范围验算及 code_base 时钟使能。

同一布线只替换分析时钟，112 MHz 的 WNS 为 +1.336 / +1.430 / +1.640 ns，150 MHz 为 −0.926 / −0.832 / −0.622 ns，200 MHz 为 −2.593 / −2.499 / −2.289 ns。保持问题仍在。上述数据不代表重新布线后的 Fmax。

**工具告警。** 三套核均无黑盒。DRC 包含 DSP 输入和输出寄存器不足、OOC 无外部负载及 PDRC-153。复查 `global_buffers.txt`，自动插入的高扇出 BUFG 负载为 5032 个 CE 引脚，检查时保留该告警。功耗按 100 MHz、Vivado 默认无向量活动估算，内部节点用户活动覆盖低于 25%，报告信心 Medium。没有导入真实 SAIF，不能据此计算实板能耗或直接给出能效排序。

## 5. 后续试验顺序

1. **增加有效点积并行度。** 对同一 gate、down ACC 比较每列 16/32/64 个乘法和上游脉动方案，固定舍入路径。观察有效 MAC/拍、DSP、LUT 和布线频率。单行场景先考虑跨输出列复用空闲计算资源。若带宽等待开始主导，停止扩列。
2. **重叠供数。** 为下一行单独预留码与尺度槽和返回信用，按行号配对，允许部分返回后启动。用当前版对照同一延迟轨迹，记录首块等待、错配、每行重复读取、片上缓存及整条指令周期。动态 K/V 仍受 go 约束。
3. **解耦后处理和写回。** 给输出带上行列标签，将 ACC 读取、缩放、RMAX 和写队列与下一列点积重叠。重点比较 QK/PV，最后提交后退休。长拒写、丢读、复位时不丢不重，若整层摊销后无净收益，回退单槽版本。

三项独立开关、单变量对照。先过位精确和协议，再过系统时序和实际带宽。首轮以真实三方联调验证旧响应隔离、ACT 可见、TQ 读写和窗口范围，避免单模块通过被误用于整网验收。


## 第二轮 · R0 至 R8 的复现入口

在仓库根执行。先按 [vectors](vectors/README.md) 准备 `output/mxu/real`（12 个裁列样例）、`output/mxu/whole`（14 个全列样例）和 `output/mxu/traffic.json`。目录缺失时，仍可独立运行第一组不带真实权重的测试。

```bash
export MXU_JOBS=1 MXU_VARIANT=2 K_PAR=32 FOLD_M1=1 FAST_K=1
export STREAM_ROWS=1 EPI_OVERLAP=1 ROW_PINGPONG=1
bash tests/mxu/scripts/run_mxu_test.sh
# 完整重建，使用新目录。MXU_SWEEP 可指向含 case_0..46.memh 的目录。
bash tests/mxu/scripts/run_array.sh output/mxu/new_array
python3 -B tests/mxu/scripts/summarize_array.py output/mxu/new_array
```

[run_array.sh](scripts/run_array.sh) 逐种编译并复跑，耗时长于单元回归。`r0_compare` 是共享的本地中间目录，勿并发重建。`bench_array.py` 在每个 cycles.csv 记录二进制 SHA、事务、各阶段周期和断言结果。`--pressure` 注入延迟与回压，`--gaps 0 8 16` 切换供数预算。每行都需 TB PASS、写数正确、B 请求数正确、发射次数和分项周期守恒。`extra` 是首轮补测目录名，重跑使用 `shapes`。

**上游边界复查**。在 WSL 根目录运行 `output/mxu/r0_compare/r0/Vtb_hsa_mxu +clean +seed=17 +vector=output/mxu/new_array/shapes/shape_5x128x512.memh` 可复查第二行组读取 row 5 触发保护。只给 R0 补跑两条 QK，保持严格地址断言。M=5 不归入 R0 通过样本。

在 Windows PowerShell 仓库根执行以下单配置示例。Vivado 2018.3 需要 ASCII 路径。其它组合替换最后六个开关。R0 单独从新目录调用 [r0_ooc.tcl](reference/r0_ooc.tcl)，不需要改上游。

```powershell
$root = (Get-Location).Path
$build = "$root/output/mxu/new_array/R8"
New-Item -ItemType Directory -Path $build -ErrorAction Stop | Out-Null
Push-Location $build
try {
    vivado -mode batch -nojournal -source "$root/tests/mxu/scripts/mxu_ooc.tcl" -tclargs rtl 100 2 32 1 1 1 1 1
} finally { Pop-Location }
```

- 将 `rtl` 换成 `ip`，在另一目录构建同频同参数 IP 版。`check_mxu_full.tcl` 的参数为 `<新仿真目录> rtl|ip 2 <real绝对路径> 32 1 1 1 1 1`。进入仿真目录下 `full.sim/sim_1/behav/xsim`，用 `xsim tb_hsa_mxu_behav -tclbatch <仓库绝对路径>/tests/mxu/ip/capture_array.tcl` 捕获 DUT。目录层级见 [array_audit.tcl](scripts/array_audit.tcl)。
- 在本轮结果目录下执行 `vivado -mode batch -source <仓库绝对路径>/tests/mxu/scripts/array_audit.tcl -tclargs R8 R8IP` 提取内部/边界路径、BUFG 负载和 SAIF 功耗。须先有路由 DCP，且两次 XSim 捕获分别放在 `xs8/rtl`、`xs8/ip` 下。其它候选传各自目录名即可，只执行时序分析。
- 重算本机本轮总表用 `python -B tests/mxu/scripts/summarize_array.py output/mxu/array26 --ppa`。它要求所有实验目录、A/B 周期和指定的历次布线报告齐全。无物理报告时去掉 `--ppa`。只使用 `output/` 内的本地结果。
