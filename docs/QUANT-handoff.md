# B 版 QUANT 与 ACT RAM 交接记录

**可提交模块基线评审，整机验收待联调。** 对照[设计 Spec §9](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md#plan)，本次交付第 2 阶段的参考模型和首批输入，以及第 3 阶段的两个模块、仿真与联合实现。真实 SEQ、MXU、DDR 链路尚未接入本次测试。

- HSA 基线 `c04e99e`，上游 OpenTPU `d84db557`。按 Spec 末尾的首轮接口冻结，采用 ZCU102、B 版（`PROFILE=2`）、`ISSUE_MODE=0`、W8。一次只接收一条命令。
- TMEM 32768 个 32 位字。D=128，8 路、4 列，ACT 为 16 行 × 128 块，行缓冲 XD=1024，SW 每次 1 个 32 位字。量化算法与 RAM 本体沿用上游实现。项目代码负责接入、保护、握手和验证。
- 审查入口为 [QUANT](../rtl/quant/hsa_quant.sv)、[ACT RAM](../rtl/quant/hsa_actram.sv)、[独立参考模型](../tools/quant_golden.py)和[一键检查](../rtl/scripts/check_quant.ps1)。联合顶层只用于仿真和独立综合。

## 1. 逐项对应 Spec §1.2

| [功能编号](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md#scope) | 已交付的行为 | 哪里能看到 |
|---|---|---|
| QNT-01 量化 | 复用 `otpu_quant`，按行、列因子缩放，生成 INT8 码、FP32 尺度和四个子块偏移 | [Golden 读法](QUANT-Golden-Model.md)，联合场景 01～11、15～18、21～24，另有 [PC12 局部回放](#pc12) |
| QNT-02 写回 | 保留 INT8 KV 路径。K 连续写，V 跨步写，按掩码保护邻字节 | 12～14、19、20、25、26。B 版按映像选用，不能把这个布局套到 BF16 或 FP32 状态 |
| QNT-03 握手 | 增加单在途控制、命令检查、TMEM 返回暂存、SW 写暂存和排空判断 | [接口测试](../tests/quant/hsa_quant_fixture.svh)，06、12、16、两组随机停顿及复位重启 |
| ACT-01 存储 | 适配 `otpu_actram` 的行、列、写宽和读口。码与尺度可错拍写入，DUP 同时写副本 | [ACT 测试](../tests/actram/tb_actram.sv) 02～12，联合 08、15～17 |
| ACT-02 读出 | 普通块与 PAIR 奇偶块选择，读码与尺度对齐 | ACT 读口按列检查。联合仿真由测试台模拟 MXU 消费，真实混合映像待验证 |
| SYS-01 系统协作 | 给出读写和释放时刻，模块侧有波形证据 | 编译器负责分配，SEQ 保护槽位至末读者退休，MXU 和访存前端参与最终确认 |
| OPT-01、EXT-01 | 本轮关闭 QONCE/LDA、分裂量化、分组状态写和 ASK。旁路、逐块发布、A4/A6 留作研究 | 不向软件宣告这些能力。两个模块的性能快照保持无效 |

### 集成时要守住的三个条件

1. **发命令。** 只对这两个实例选择 B 并置 `HSA_SCAFFOLD=0`。SEQ 在 `quant_start && quant_rdy` 的上升沿交付已解析命令。非法操作、标志或本地越界会报告一次带错误的完成，原核不启动。装载侧另查 DDR 容量、地址回绕、码与尺度区间重叠。TMEM 的 Q、Q2、Q3 整组授权，下一拍返回，暂停时模块保存返回值。
2. **读 ACT。** 末码和末尺度含副本，以较晚的写入请求为 t。正常 QACT 在 t+2 采到 done，t+3 写入 RAM，依赖 MM 最早 t+4 才能放行并发起有效读，t+5 采样。直接用 done 放行会早两拍。
3. **等写回。** SW 为字地址，低地址字节对应低位掩码。按 `sw_req && sw_rdy` 计一次接受。末笔离开本地暂存后还要等与 DMA 共享的 `sw_wr_idle`。外部已经接收的写需要访存前端和 PS 协同恢复，本地复位不能撤销。

## 2. 验证结果与边界

### Spec §8.1 和 §8.2

| [验证项](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md#test) | 本次通过的检查 | 尚需的证据 |
|---|---|---|
| T1 算术 | 01～04、24、q8 原语。全零、极值、半整数、饱和、偏移 0/31、Inf、规范 NaN 和非规格化数 | 未穷举 NaN 载荷 |
| T2 格式 | PC12 局部回放。合成向量覆盖 PC12/52/63/302 形状、行列缩放、DUP、地址边界及 11 组非法命令。63/64/65 块分别读源一遍、一遍、两遍 | PC52/63/302 的真实中间值仍需算法和编译侧提供。旧映像有超出 B 版 32K 的地址 |
| T3 存储 | 同沿读旧值、掩码、跨行组、PAIR、迟到尺度、随机拒绝授予、t+4/t+5。ISA 另测 QACT → MM → MM | 在真实 SEQ 和 MXU 下检查槽位保护与连续消费 |
| T4 写回 | 按 PC254/255 的布局特征造数。覆盖随机停顿、延迟确认、末写被阻塞、HALF、跨 tile 和未选字节保护。另测模拟滑窗回绕与 ISA 紧邻 MM | 真实 AXI B 响应、系统滑窗地址生成和 MXU 立即读仍需联调 |
| T5 恢复 | 发读、峰值归约、FIFO 满、末码在途、SW 暂存和已接受后排空阶段复位，检查重启结果 | 外部在途写恢复需接访存前端和 PS |
| T6 系统 | 尚未执行整机回放 | 需要 p0/p15/p16/p127 的 W8、混合和精简映像，核对 ACT、KV、逐层输出、logits 与跨会话清空 |

<a id="pc12"></a>
### PC12 的输入从哪里来

从[固定轨迹](https://github.com/StillNeedLearning/HSA-MoE-ACC/tree/7c1c32dd894022ef216bcf00db4868ea55f1affa/web/LFM3-Omni-2B-Visual/public/data)取原版 W8 的指令、寄存器与输入词元。取[算法文档](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_算法调优与研究方向.md)指定的[官方 BF16 权重](https://huggingface.co/LiquidAI/LFM3-Omni-2B/tree/8a1db8d1217a2d50931d2b2e65038c9b362e2a83)中的三行词嵌入和首层归一化权重，共 16 KiB。每行按 SHA-256 校验。

[局部回放](../tools/replay_quant_pc12.py)假设这两类权重直接转 FP32，分别放在 DDR 字节地址 0 和 659968。ISA 执行 PC0～11，重建 TMEM 第 22532～24579 字。卷积历史置零，这段归一化不读取它。另用双精度 RMSNorm 检查数量级，最大绝对误差小于 1.6×10⁻⁷。量化结果按位核对，未使用浮点容差。

| 位置 | 输入词元 | 读组 / 拍数 | ACT 读回块数 | 码差异 / 尺度记录差异 |
|---|---:|---:|---:|---:|
| p0 | 124894 | 256 / 564 | 32 | 0 / 0 |
| p15 | 124902 | 256 / 564 | 32 | 0 / 0 |
| p16 | 597 | 256 / 564 | 32 | 0 / 0 |

以 p16 为例，原命令首字为 `0x08000021`，启用 DUP。2048 个数分成 16 块，原行与副本合计读回 32 块。首拍 8 个码打包为 `14f6eed11b1c1707`，第一个码在最右边，尺度记录为 `010101013c2281eb`。独立 Golden、ISA 与 XSim 在这三组输入上一致。轨迹没有保存原始浮点激活，无法证明重建值与原运行输入逐位相同。这里只执行到首层 PC12。

### 模块回归与 Spec §8.3 的两版对照

- Windows Python 3.13.9、NumPy 2.3.5、pytest 8.4.2。25 项通过，含 Golden 与 ISA 对同一串 26 条命令的逐条比较。
- Ubuntu 24.04 的 Verilator 5.020 静态检查通过 29 次合法展开和 24 次预期拒绝。只验证结构和参数。[固定版诊断豁免](../rtl/scripts/opentpu.vlt)按文件与规则限定，升级上游时需复核。
- Vivado 2018.3 XSim 六组定向仿真通过。ACT RAM 在 B 版 12 场景读回 86 次，上游 9 场景读回 46 次，共同部分一致。B 版 QUANT 独立、联合各 26 条命令，含 19 条 QACT 和 7 条 QST。上游独立 14 条、联合 11 条，共同部分的 3136 笔 ACT 写、650 笔 QST 写和 202 块联合读回一致。
- 另外四次联合仿真分为两对，种子为 `0xace1`、`0x1d0f`。每对两版使用同一份 32K 输入、26 条命令、按命令相对拍生成的外部就绪序列和按接受顺序分配的写延迟。每组都覆盖 1～32 拍。先确认所有已接受写均排空，再允许完成。两版各自检查握手和完成时刻，按有效事务顺序对齐，允许总拍数不同。

每个种子的两版逐笔一致，均为 **11328 次获准读、6864 笔 ACT 写、429 条尺度、473 个读回块、1102 笔 SW 写和 2296 个有效字节**。[比较器](../tools/compare_quant_runs.py)检查读请求与许可、地址、有效字节、重复或缺失记录、延迟确认和完成。ISA 按相同输入和顺序执行，初始 1 MiB DDR 填 `0xA5`，从字节地址 `0x40000` 暂存输入并用 LD 装入 TMEM。逐条对照实际 ACT 读回和按写掩码更新的整份 DDR 镜像。未读的 ACT 地址和物理 DDR 不在这份证据内。

第 11 次模块仿真单测 [K、V 回绕后读取](../tools/replay_quant_window.py)。用软件指定 128 个槽，让位置 0、127、128 分别写到槽 0、127、0。每条 QST 后将 RTL 已接受的字节按掩码合并到 DDR 镜像，与 ISA 全镜像比较。再把镜像交给 ISA 的 MM，和直接执行 QST → MM 的结果、手算值逐位比较。K 使用写入的行尺度，V 构造单位尺度。共 6 条写回，387 个乘法结果一致。槽 0 被覆盖后，K 首值由 635 变为 5588，V 首值由 635 变为 1397。这个测试检查写入内容，未模拟真实 AXI 的读写竞争。

### 固定版 OpenTPU 整核回归

按 §8.3 使用仓库固定副本，未改上游源码。这里检验的是原版 OpenTPU 的测试环境，HSA 两个模块的检查见上一节。

| 环境 | 原版量化与等待测试 | 筛选的 41 项 RTL 测试 |
|---|---|---|
| Verilator 5.020 | 329 通过、20 编译失败、2 缺依赖跳过 | 41 编译失败 |
| Verilator 5.046 | 补齐依赖后 351 项全部通过 | 41 项全部通过，另 24 项不在 §8.3 筛选范围 |

5.020 的 61 项失败都发生在仿真启动前。其中 59 项卡在 [MXU 函数返回值取下标](../third_party/opentpu/rtl/mxu/otpu_mxu.sv#L2778)，另 2 项不识别 `--no-assert-case`。5.046 首轮 349 项通过，缺 PyTorch 和 Transformers 的两项跳过。先独立补测两项，再用相同源码和编译缓存重跑整个第一组，81 项量化和 270 项等待测试全部通过。

**按两组最终记录合计，指定的 392 项全部通过。** 首轮脚本因两项跳过返回非零，保留当时的 `summary.txt`。第一组以补齐依赖后的 `reference-complete.xml` 为准，第二组以 `rtl.xml` 为准。两份记录均无失败或跳过，未重复累计补测项。

## 3. 联合实现与告警处理（Spec §8.4）

Vivado 2018.3 在 `xczu9eg-ffvb1156-2-e` 上对 [QUANT → ACT RAM 联合顶层](../tests/quant/hsa_quant_actram.sv)做独立综合和布局布线。仿真与综合共用[清单](../rtl/filelists/hsa_quant_actram.f)。综合器使用上游 RAM 字符串常量的等宽兼容副本，详见 [RTL 说明](../rtl/README.md)。

| 指标 | 实测 |
|---|---|
| 目标时钟 | 10 ns（100 MHz） |
| 布线与资源 | 19941 / 19941 条可布线网络完成，0 布线错误。9257 LUT、10445 FF、77.5 BRAM36 等效、65 DSP |
| 建立 / 保持 / 脉宽最差裕量 | +3.965 / +0.025 / +4.458 ns。最差建立路径在 QUANT 内部，到 DSP 的 CEP |
| QUANT → ACT 码、尺度、控制的建立 / 保持裕量 | 码 +8.119 / +0.066 ns，尺度 +8.195 / +0.066 ns，控制与地址 +7.166 / +0.076 ns |
| 联合定向仿真 | 从接受 start 到采样 done，05 用 564 拍，06 多 58 拍停顿共 622 拍。12、13 各写 264 个有效字节，分别用 305、657 拍，包含模拟等待 |

DRC 共 201 条 Warning，无 Error。以下是对本次实现的处理判断。

| 类别 | 已核查 | 后续动作 |
|---|---|---|
| DSP 流水线建议 199 条 | DPIP-2 101 条，DPOP-3 33 条，DPOP-4 65 条。现有内部路径满足 10 ns | 本轮保留原核拍数。整机若有关键路径，再结合延迟合同评估加寄存器 |
| PDRC-153 一条 | 告警指向自动插入的 BUFGCE。逐端检查 8150 个负载为 8090 CE、26 CEB2、32 CEP、2 CEB1，均为使能端 | 整机复查缓冲器负载与时钟偏斜 |
| RTSTAT-10 一条 | 5397 条网络没有可布线负载，含独立实现时尚未接入 MXU 的 ACT 输出 | 接入实际读者后逐项复核剩余无负载网络 |

独立实现未指定实际时钟源位置，825 个输入和 5466 个输出端口没有 I/O 延迟。以上结论限于已约束的内部路径。整机时序、最高频率、功耗、板测吞吐和优化收益均未据此推算。

## 4. 复现步骤

从仓库根目录执行。生成物写入 `output/`，重复运行会更新同名模块结果。

### 模块检查（离线）

Windows 安装 Python 3.10+、NumPy、pytest、Vivado 2018.3。WSL 静态检查使用 Ubuntu-24.04 和 Verilator 5.020。根据实际安装路径修改变量。

```powershell
$bin = 'D:/Xilinx/Vivado/2018.3/bin'
$py = 'D:/Anaconda3/python.exe'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_quant.ps1 -Python $py -VivadoBin $bin -Distribution Ubuntu-24.04
```

[检查脚本](../rtl/scripts/check_quant.ps1)失败即停，成功末行含 `PASS QUANT and ACT RAM module checks`。合成输入种子为 2026。看 `output/preflight/hsa-quant-actram/report.html`、`summary.csv`、`xsim.txt` 和波形。在 `output/preflight/` 下，配对结果看 `paired-ace1/comparison.csv` 和 `paired-1d0f/comparison.csv`，滑窗结果看 `qst-window/consumer.csv`。只复核定向和配对日志可执行以下命令。

```powershell
& $py -B tools/compare_quant_runs.py --out output/preflight
& $py -B tools/compare_quant_runs.py --out output/preflight --paired 0xace1
& $py -B tools/compare_quant_runs.py --out output/preflight --paired 0x1d0f
```

### 单独复现 PC12

需要本地 Git 有 `7c1c32d` 对象，缺失时执行 `git fetch origin feat/omni-v1-visualizer`。下方命令只下载缺失的四个权重切片。也可将 `--fetch` 替换为 `--weights 路径/model.safetensors` 使用指定版本的本地模型。切片已缓存时可省去这两个选项。

```powershell
& $py -B tools/replay_quant_pc12.py --bin $bin --fetch
```

查看 `output/pc12/isa-diff.csv`。各位置子目录的 `source.json` 记录原始指令、寄存器、配置和初值，`inputs.mem` 是 TMEM 镜像，`golden/` 放标准答案，`writes.csv` 和 `readback.csv` 为 RTL 实际写入和读回。

### 单独复现上游回归

在 WSL 的独立环境中准备 C++ 工具链、Verilator 5.046、Python 3.12.3、NumPy 2.2.6、pytest 8.4.2、PyTorch 2.9.1 CPU 版及 Transformers 5.18.0。先用 `verilator --version` 确认当前环境。无需修改系统默认版本。

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 HF_HUB_OFFLINE=1 bash rtl/scripts/check_quant_upstream.sh
```

[上游脚本](../rtl/scripts/check_quant_upstream.sh)在临时副本执行两组 pytest，输出到 `output/upstream-quant/run-*/`。看 `summary.txt`、两组日志及 JUnit XML。任何失败或跳过都返回非零。不同参数会分别编译整个原核，请预留时间和磁盘空间。

本次 WSL 可用内存约 7.6 GiB。为限制上游默认的并行编译，在本次进程的 PATH 前加了临时启动脚本，调用真实 Verilator 时追加 `--build-jobs 6 --verilate-jobs 4`。另设 `MAKEFLAGS="CXX=g++ LINK=g++ AR=ar OPT_FAST=-O0 OPT_GLOBAL=-O0"`。这些设置影响 C++ 构建和运行耗时，未改 RTL、断言或测试选择。

### 单独复现联合综合与实现

```powershell
./rtl/scripts/synth_quant_ooc.ps1 -Unit quant_actram -Vivado "$bin/vivado.bat"
$dir = New-Item -ItemType Directory -Force -Path output/hsa-impl
Push-Location -LiteralPath $dir.FullName
try {
    & "$bin/vivado.bat" -mode batch -notrace -log joint.log -journal joint.jou -source ../../rtl/scripts/impl_quant_ooc.tcl -tclargs quant_actram
    if ($LASTEXITCODE -ne 0) { throw 'Joint implementation failed' }
} finally { Pop-Location }
```

`output/hsa-impl/joint.log` 应有 `JOINT_CHECK_COMPLETE` 和 `IMPL_COMPLETE hsa_quant_actram`。在 `output/hsa-impl/quant_actram/` 核查 `timing.rpt`、`joint_check.rpt`、`route_status.rpt`、`utilization.rpt`、`check_timing.rpt` 和 `drc.rpt`。

## 5. 按 Spec §9 交接

| 阶段 | 当前状态与下一步 |
|---|---|
| 1 接口 | 按 B 首轮冻结实现模块端。集成时核对读放行、写空和复位合同 |
| 2 参考 | 已有独立模型、PC12 局部输入包生成器与差异表。算法和编译侧补其他真实中间值及 B 版映像后继续核对 |
| 3 基线 | 两个模块已分别仿真并完成联合验证，可交集成评审。按 T3～T6 表补齐真实消费、写回和系统验证后再评定阶段退出 |
| 4～6 参数、协同、特化 | 本次未改参数或数值格式。待基线稳定后再扫 XD、ACT 布局，结合 MXU 等待时间决定优化方向 |

按[仓库 PR 要求](../README.md#L116)提交源码、清单、测试、脚本、约束、报告模板和验证说明。权重、波形、DCP、构建目录、日志和本机依赖留在 `output/` 或本机工具目录。
