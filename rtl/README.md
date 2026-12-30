# HSA-Omni-ACC-v1 · SystemVerilog 接口框架

本目录提供结构、编译清单及配置检查。**B 版 QUANT 和 ACT RAM 已接入固定版 OpenTPU 原核**，板壳另有[独立实现与验证](../docs/hsa-zcu102-shell-design.md)。默认 `HSA_SCAFFOLD=1` 只检查连接。未实现的分支关闭空壳后会触发 `HSA_MISSING_*`。当前整机结构检查不能用作板卡镜像。

依据 [架构 v2 §8](../docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#config)、[模块规格目录](../docs/HSA-Omni-ACC-v1/) 和 [固定版 OpenTPU](../third_party/opentpu/rtl/top/otpu_slice.sv)，上游 d84db55712aba0d40811d7762cb052f05d55b7e5。编码参考 [isa.py](../third_party/opentpu/opentpu/isa.py)。QUANT、ACT RAM 独立清单及 core 和 top 清单已包含所需上游依赖。

## 1. 启动检查

在仓库根目录执行。Windows 入口默认使用 WSL 发行版 `OpenTPU-Ubuntu`。用 `wsl.exe --list --verbose` 查看实际名称，若为 `Ubuntu-24.04`，可按第二条命令运行全套检查。脚本不下载工具、不生成 bitstream。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_rtl.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_rtl.ps1 -Distribution Ubuntu-24.04
powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_rtl.ps1 -Unit vpu -Profile 1
```

```bash
bash rtl/scripts/check_rtl.sh
bash rtl/scripts/check_rtl.sh top 3
bash rtl/scripts/check_rtl.sh mxu 0
verilator --lint-only --sv --top-module hsa_core -f rtl/filelists/hsa_core.f
```

模块名可选 top、core、zcu102_shell、seq、mxu、vpu、tmem、quant、actram、dma、mem_frontend。无参跑全套。顶层文件清单为 `hsa_rtl.f`，其余用 `hsa_<模块>.f`。从根目录解析相对路径。依次读取 include、配置、编码、类型、约束及模块。独立清单仅含该单元及所需公共声明，不依赖 BD。

| PROFILE | 来源及唯一差量 | 如何解释 |
|---|---|---|
| 0 A | preset 默认，双 HP、64 Ki 字 TMEM、窗口 16、WAITC | 精简映像的兼容参数。程序是 32768 个字，即 4096 条，另计旁带 |
| 1 A-SEQ | A 改 HSA_SEQ_VARIANT=1、ISSUE_MODE=0，派生 SEQ_WC=0 | 单在途锁与无等待 RAM 构建意图。保留 WIN 字段但不使用该窗口。装载包需重建 |
| 2 B | 在 A-SEQ 上选全套裁剪核、TMEM 32768 字、HP_COUNT=1 | 板壳实现将两路逻辑请求合流到 HP0，HP1 禁发。整机仍需验证分配与长上下文方案 |
| 3 X | A 只改 QUANT_XD=256 | 8 路 FP32 缓冲裸容量目标从 32 KiB 降到 8 KiB，未测物理资源 |

完整检查包含 31 次正向展开和 24 次预期拒绝。正向检查包括 4 组顶层、B 的三个模式下分别展开 top 和 seq、1 组 SYNTHESIS 预处理、3 个 B 版非空壳设计（QUANT、ACT RAM 和联合验证顶层）、2 组 B 版 VPU 非空壳检查、10 组独立展开和 5 个合法配置探针。按模块指定 `-Unit quant -Profile 2` 或 `-Unit actram -Profile 2` 时仍使用默认空壳。负例包含 21 个参数探针、未实现的非空壳顶层、非法 ISSUE_MODE 和非法 PROFILE，必须出现对应诊断。探针位于 [scripts/hsa_config_probe.sv](scripts/hsa_config_probe.sv)。

WSL Verilator 5.020。脚本豁免 UNUSEDPARAM 和 UNUSEDSIGNAL，USERERROR 按错误处理。[opentpu.vlt](scripts/opentpu.vlt) 对四个上游多设计单元文件豁免 DECLFILENAME。另按文件、行号和规则限定固定版 OpenTPU 的警告。B 版 QUANT 涉及 22 条无符号扩位 WIDTHEXPAND、2 条仿真 FIFO 计数器的阻塞赋值 BLKSEQ 和 1 条函数局部同名变量 VARHIDDEN。升级上游时需重新核对这些行。静态检查不含功能仿真、CDC、综合或布线。

### ACT RAM 独立仿真

在仓库根目录运行，依赖 Python 3.10+、NumPy 和 Windows Vivado XSim 2018.3。可用 `--bin` 指定 Vivado 的 bin 目录。两条命令各自更新独立的输出目录。

```powershell
python -B tools/run_actram.py --hsa
python -B tools/run_actram.py
```

第一条使用 [独立清单](filelists/hsa_actram.f)，在[测试台](../tests/actram/tb_actram.sv)中仅对 [hsa_actram](quant/hsa_actram.sv) 设置 `PROFILE_B` 和 `HSA_SCAFFOLD=0`。第二条直接例化 OpenTPU 模块作对照。报告、WDB、VCD、逐拍记录和完整读回分别写入 `output/hsa-actram/` 和 `output/actram/`。

两版共用场景 01～09。B 版另测 PC12 同形状的单行 DUP、末尺度晚于末码、尾列保持。场景 11 以最后一次尺度写为 t，t+3 仅探测，t+4 发有效读，t+5 采样原行与副本。测试台代替 QUANT 和 MXU，未验证 SEQ 的放行逻辑。性能快照 valid 保持为 0。

### B 版 QUANT 独立和联合仿真

与 ACT RAM 使用相同环境。在仓库根目录运行以下命令，省略 `--step` 会依次执行两套仿真。

```powershell
python -B tools/run_quant.py --hsa --step 5
python -B tools/run_quant.py --hsa --step 6
```

第 5 步使用 [QUANT 清单](filelists/hsa_quant.f) 中的 [hsa_quant](quant/hsa_quant.sv) 和固定版 `otpu_quant`。第 6 步再接入 [hsa_actram](quant/hsa_actram.sv)。两者均显式选择 `PROFILE_B`、`HSA_SCAFFOLD=0`，默认顶层仍保留空壳。移除 `--hsa` 可复现旧版 OpenTPU 对照。

- 命令使用 SEQ 已解析的字段。单元检查操作码、标志、TMEM 源与因子范围、ACT 行块和副本范围、QST 非零元素步长及尺度对齐。非法命令仅返回一次带错完成。DDR 目标容量、地址回绕、码和尺度区间重叠仍须由编译或装载侧检查。
- G4 同时授权源、列和行读取。已获准的数据在下一拍到达，若流水暂停则保存到恢复。没有读请求时计算可以继续。QST 本地暂存一笔，`sw_req && sw_rdy` 才移交，末笔离开暂存后等待 `sw_wr_idle`。性能快照和两路直通 ready 均为零。
- [测试台](../tests/quant/tb_quant.sv) 和 [HSA 激励](../tests/quant/hsa_quant_fixture.svh) 使用 32768 字 TMEM 模型，分别控制读授权和写就绪。两套报告位于 `output/hsa-quant/report.html` 和 `output/hsa-quant-actram/report.html`，波形、CSV 与日志在同目录。场景 06 演示保存返回，12 检查末写与全局排空，15 检查 DUP，19 检查 V 尾字节，20 检查 HALF 仍按整行取峰值。另测非法命令、在途复位和重启。
- PC 编号对应合成输入的形状，地址适配 B 版容量。由测试台模拟 SEQ、TMEM、访存前端及消费者。QST 核对每个被接受的有效字节，尚未验证 DDR 写确认及同址 MM。联合仿真中末写为 t，t+2 采样完成，t+4 发起有效读，t+5 采样码和尺度。

### B 版 ACT RAM 和 QUANT 模块级综合

从仓库根目录执行以下 PowerShell 命令。默认使用 Windows Vivado 2018.3，其他安装位置可用 `-Vivado` 指定 vivado.bat 的完整路径。省略 `-Unit` 会依次执行两项。无需连接开发板。

```powershell
./rtl/scripts/synth_quant_ooc.ps1 -Unit actram
./rtl/scripts/synth_quant_ooc.ps1 -Unit quant
```

[启动脚本](scripts/synth_quant_ooc.ps1) 为每个模块单独启动 Vivado。[综合脚本](scripts/synth_quant_ooc.tcl) 读取对应的独立清单，选择 `PROFILE=2` 和 `HSA_SCAFFOLD=0`，对 `xczu9eg-ffvb1156-2-e` 执行 `synth_design -mode out_of_context`。无需编译 SEQ、板壳或测试台。Vivado 2018.3 的综合器不支持上游 RAM 的字符串类型声明，脚本在输出目录生成兼容副本，将 STYLE 和 ST 常量的类型改成 88 位向量，足以容纳最长的 11 字节 RAM 类型名。上游源码和 RAM 选择表达式保持原样。

在 `output/hsa-synth/actram/` 或 `output/hsa-synth/quant/` 查看结果。重跑会更新同名报告，确认本次 `vivado.log` 末尾有对应的 `OOC_COMPLETE` 后再使用。

1. 先看 `hierarchy.rpt` 中的 `g_base.u_ram`、`g_base.u_quant`，确认实际硬件及资源分布。顶层一行已经包含子模块，不能逐行累加。
2. 再看 `utilization.rpt` 中的 CLB LUTs、Register as Flip Flop、Block RAM Tile 和 DSPs。一个 RAMB18 折合半个 RAMB36。
3. 打开 `timing.rpt`，在 Design Timing Summary 看 WNS 和 WHS，在首条 Setup 路径看起点和终点。结合 `check_timing.rpt` 检查未约束路径。[时钟约束](scripts/quant_ooc.xdc) 使用 10 ns 作为比较基线。跨模块输入输出延迟和实际时钟缓冲位置尚未指定，只评价模块内部受约束路径的综合估算。实际工作频率需等整机布局布线后确认。
4. 可在 Vivado 的 Tcl Console 中用 `open_checkpoint {D:/HSA-MoE-ACC/output/hsa-synth/quant/hsa_quant.dcp}` 查看综合网表，按实际路径替换。切换设计前先关闭已打开的设计。

### B 版 QUANT → ACT RAM 联合实现与交接

第 6 步仿真与联合综合共用 [hsa_quant_actram](../tests/quant/hsa_quant_actram.sv) 和 [独立清单](filelists/hsa_quant_actram.f)。保留两层实例边界用于检查写数据、尺度和控制路径。该顶层只供验证，整机仍按原有 core 清单例化两个模块。

[一键模块检查](scripts/check_quant.ps1) 在六组定向仿真之外，还用两组固定种子各跑原核与 B 版联合仿真。只复现其中一组可执行 `python -B tools/run_quant.py --out output/preflight --paired 0xace1`。按获准顺序核对 TMEM 地址、ACT 写入和读回、SW 有效字节，分别检查写确认及完成时刻。两版各自的周期在 `output/preflight/paired-ace1/comparison.csv` 中。最后用 [QST 回绕测试](../tools/replay_quant_window.py) 检查旧地址被覆盖后，ISA 的 MM 能否从 RTL 写回镜像读到新值。带权重的 PC12 回放与上游整核回归另行执行。

联合综合使用 `./rtl/scripts/synth_quant_ooc.ps1 -Unit quant_actram`。布局布线和跨模块时序检查见 [复现步骤、T1～T6 覆盖及交接事项](../docs/QUANT-handoff.md)。输出在 `output/hsa-impl/quant_actram/`。未指定实际系统时钟源和 I/O 时序，模块级报告不用于签核整机。

### 独立选择 SEQ 调度

`PROFILE` 选择整机配置，`ISSUE_MODE` 是 top、core、seq 的独立展开参数，缺省取 C.ISSUE_MODE。A/X 默认 2，A-SEQ/B 默认 0。`HSA_SEQ_VARIANT` 只选择实现。`with_issue(C, ISSUE_MODE)` 生成传给下级的有效配置，`SEQ_WC` 只作兼容镜像，禁止单改。其他字段不变。

| ISSUE_MODE | 发射策略 | SEQ_WC | 程序装载 |
|---|---|---|---|
| 0 ISSUE_SERIAL | 一个在途执行命令，WIN 保留不用 | 0 | 无等待表 |
| 1 ISSUE_SCOREBOARD | 多在途，硬件检查访存范围 | 0 | 无等待表 |
| 2 ISSUE_WAITC | 多在途，按编译期依赖发射 | 1 | 配套 WAITC，WC_WIN=WIN |

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_rtl.ps1 -Unit top -Profile 2 -IssueMode 1
```

```bash
bash rtl/scripts/check_rtl.sh top 2 2
bash rtl/scripts/check_rtl.sh seq 2 1
```

例化可写 `hsa_top #(.PROFILE(hsa_config_pkg::PROFILE_B), .ISSUE_MODE(2))`。只改变调度时，B 的单 HP、32768 字 TMEM、六个实现选择以及其他参数保持不变。切换属于构建期操作，需重验程序与状态布局。当前仅支持结构展开，未接入任何发射器，不能据此判定并发性能。后续接原核时模式 0 需串行封装，不能仅关闭 WAITC。

## 2. 层次与维护边界

```text
rtl/
  include/       hsa_defines.svh
  pkg/           hsa_config_pkg.sv  hsa_isa_pkg.sv  hsa_types_pkg.sv
  interfaces/    hsa_contract.sv
  top/           hsa_top.sv  hsa_core.sv
  shell/         hsa_zcu102_shell.sv
  seq/           hsa_seq.sv
  mxu/           hsa_mxu.sv
  vpu/           hsa_vpu.sv
  tmem/          hsa_tmem.sv
  quant/         hsa_quant.sv  hsa_actram.sv
  dma/           hsa_dma.sv  hsa_mem_frontend.sv
  common/        公共缓冲及切片预留
  tech/          器件封装预留
  filelists/     顶层和独立单元 .f
  scripts/       check_rtl.ps1  check_rtl.sh  hsa_config_probe.sv
```

```mermaid
flowchart TB
  PS["PS AXI-Lite / HP"] <--> H["u_shell"]
  subgraph CORE["u_core"]
    S["u_seq / IMEM"]
    M["u_mxu"]
    V["u_vpu"]
    Q["u_quant"]
    R["u_actram"]
    T["u_tmem"]
    D["u_dma / 共享 SE"]
    F["u_mem_frontend"]
    S <-->|命令与完成| D & M & V & Q
    D & M & V <--> T
    T -->|激活与因子| Q
    Q --> R
    R -->|码和尺度| M
    D <-->|B| F
    M <-->|A 与 B| F
    Q <-->|SW| F
    F -->|指令与等待表| S
    D -. LDA .-> R
    D <-.-> V
    M -. 预取信用 .-> F
    M & V -. 直通 .-> Q
  end
  H <-->|运行与状态| S
  H <-->|装载与原生访存| F
```

实线表示基线连线，虚线表示可选端口，默认空壳不处理事务。顶层 `hsa_top` 下只有 `u_shell` 和 `u_core`。公共配置、编码、约束、顶层和协议由架构负责人统一维护。六个模块目录按模块分工，QUANT 同时维护 ACT RAM，DMA 同时维护访存前端。Shell 负责人独立处理板级时钟和协议。跨目录接口变更先评审两端口表，再同步更新集成文件和回归。

## 3. 接口合同

采用 **packed struct 加扁平显式端口**。命令、错误、计数、标签固定宽度，数据总线随参数 C 展开。这样可直接对接原始扁平端口并单独指定叶模块为仿真顶层，无需另建 interface 实例。未引入 interface 数组或 modport，未据此判定 Vivado 不支持它们。`interfaces/hsa_contract.sv` 负责展开检查。每个端口在模块声明中给出方向、位宽和时钟，`hsa_core.sv` 是内部连接的唯一清单。多维 lane 向量展开后 lane 0 在最低位。

| 信号组 | 生产者 → 消费者 | 采样、背压、完成及单位 |
|---|---|---|
| AXI-Lite、HP | PS → Shell、Shell → PS DDR | 控制域 ctrl_clk、数据域 hp_clk，各自低有效复位。控制地址为 4 KiB 窗内 12 位偏移，32 位数据整字写。HP 字节地址 40 位、128 位数据，6 位 ID 暂定。有效受阻保持，同一写以 B 响应确认 |
| run、stop_req、clear_req、rinit | Shell → SEQ | 内部 clk 上升沿、高有效同步 rst。CSR 的 RUN 位保持启动状态，核侧 run 为单拍启动脉冲。8×32 位参数在启动复位期间稳定。停止发射不丢弃未确认写。clk_f 只供后续快时钟试验 |
| load_req、prog_addr、prog_n、im_*、sc_* | Shell → 访存前端 → SEQ | 前端负责后续 Loader。地址按逻辑字节，长度按条，映像匹配时才启动。im_we 每行 D B，sc_we 每行 256 bit，行号独立。控制器等待 loading 消退并检查错误。ICACHE 填充走 ic_*，CHAIN 请求回 Shell |
| *_cmd/start/rdy/done、mxu_go | SEQ ↔ DMA/MXU/QUANT/VPU | rdy 决定可发射，start 是采样脉冲。命令在接收端保持。go 单独释放最老待放行 MM，不得以 start 代替。done 结束该单元工作，外存可见性另查。*_err 是项目预留诊断，禁止直接当成上游原生端口 |
| *_ren/raddr/rdata、rben/rbad | 各单元 ↔ TMEM | 每 lane 地址为 32 位字索引，内部缩位前检查上界。rben/rbad 是预译码 bank 使能及地址。正常同步读在采样沿后下一拍使用。重放期间保留未消费项，mx_lost 和 v_rhold 分别反馈 MXU 和 VPU，v_ren 表示消费 |
| *_wen/waddr/wdata、*_gnt | DMA/MXU/VPU → TMEM | 掩码每位对应一个 32 位字。基线 DMA 写不可拒绝，必须预约。VPU 授权针对写端，QUANT 未授权冻结。IQ=1 时 C0 接受、C1 保存、C2 写 RAM |
| act_*、asc 字段、lda_* | QUANT/DMA → ACT RAM → MXU | act_idx 为元素偏移。每列读 D 个 A8，尺度为 64 位。记录码和尺度独立写。原路径末次写入 t，t+2 报 done，t+3 落 RAM，按相关释放间隔读。QONCE 用 act_busy 排斥 LDA 写 |
| mxu_a、mxu_b、dma_b、sw | 单元 ↔ 前端 | A 按字地址取 32 B 尺度，B 取 D B，DMA 写按字掩码。gnt 接受，rvalid 依序返回。SW 按字寻址、字节使能，rdy 仅表接收。wr_idle 必须覆盖暂存和外部确认 |
| n_* | 前端 ↔ Shell | 低通道在低位，每通道独立命令与写数据，25 位行、512 位数据、64 位字节写使能。读返回无 ready，接收请求前预约。wdone 逐通道 16 位模计数，错误位逐通道独立。两路 HP 共用 PS DDR |
| pf_*、ss_*、*_fwd_* | MXU ↔ 前端、DMA ↔ VPU、VPU/MXU ↔ QUANT | 预取用来源、槽、epoch 配对码和尺度。共享 SE 仅 SR=1，pe 控制推进。直通在 valid 与 ready 同拍移交，受阻时保持数据、mask、首尾、行块与标签。选源互斥且先保留常规写回 |
| *_perf、halted、frontend_idle | 各单元 → Shell | perf_t 包含 valid 和忙、等待、提交计数。仅在内核停止、rd_idle、wr_idle、frontend_idle 且无错误时读回，PS 仍须遵守可见屏障。复位后清有效位，禁止旧返回复用 |

TMEM 读口编号按 0…7 为 MXU、DMA、Q、VA、VB、Q3、Q2、COLL，写口 0…3 为 DMA、MXU、COLL、VPU。组序为 DMA、COLL、VPU、MXU、Q。TMEM 空壳内预留仲裁责任，单 slice 禁发 COLL。ICACHE、RLD、GATHER、WAITW 和状态流等上游能力不因枚举存在而可用。RLD 若恢复须补本地读及返回路径。

[ISA 包](pkg/hsa_isa_pkg.sv) 保留原编号和 VOP 空位 7。精简 W8 首看 LD/ST、QACT/QST、MM、VOP 及配套控制。VOP 基础为 ADD/SUB/MUL/MAX/COPY/EXP2/RECIP/RSQRT/FILL/EXP2SUB/RSUM/RSSQ，实际保留集还要扫长上下文、输出模式及 RMAX/ARGMAX 等条件路径。VSIG、FSUM、MAC 按能力编译。新融合指令均未分配。instr_t 的 w0 在低位，外部 256 位指令与同宽 cmd_t 的字段次序不同，不可直接强转。footprint_t 仅表达已有地址范围，计算和检查逻辑未实现。

## 4. 参数索引

统一定义在 [pkg/hsa_config_pkg.sv](pkg/hsa_config_pkg.sv)，`preset(PROFILE)` 返回静态 packed config_t，字段均为 int，开关取 0/1。顶层传入同一 C，局部 localparam 不单独覆盖。下表是 A 的默认值和拟扫描范围。统一回归对 B 版 QUANT、ACT RAM 和 VPU 另做非空壳检查，板壳实现采用独立验证流程。其他配置须先核对 [合同](interfaces/hsa_contract.sv)，即使通过展开也不代表硬件支持。结构变化均须重新综合。影响分类见表后。

| 使用方 | config_t 字段与 A 默认值 | 用途和档位 | 影响 |
|---|---|---|---|
| 全局 | `S=1` `AW=32` `D=128` `LANES=8` `ULANES=8` `MCOLS=4` `WG=1` | 单片、32 位逻辑地址、128 项块。路数 4/8/16，列数 4/8，WG 1/8 | 布局 |
| 架构 | `HSA_SEQ_VARIANT=0` `HSA_MXU_VARIANT=0` `HSA_VPU_VARIANT=0` `HSA_TMEM_VARIANT=0` `HSA_QUANT_VARIANT=0` `HSA_DMA_VARIANT=0` | 0 原核、1 基线、2 试验。QUANT 和 ACT RAM 的 1 已接入 | 实现 |
| SEQ | `IMEM_WORDS=32768` `WIN=16` `ISSUE_MODE=2` `SEQ_WC=1` | 32768/65536 字，16/32 槽，等待表随调度 | 程序 |
| SEQ | `ICACHE=0` `IC_LINES=16` `IC_PF=2` `MM_LOOKAHEAD=0` `LOOP_CACHE_WORDS=0` `SEQ_CUT=0` | 指令缓存行数为 2 的幂，提前 1…4 行，额外前瞻开关，循环缓存 0/184 字，切拍 0/1/2 | 调度 |
| MXU | `MXU_IMPL=2` `MXU_CL=16` `MXU_E=0` `MXU_QD=2` `FIFO_DEPTH=1024` `MXU_RF_ROWS=0` | 仅脉动，链 8/16，尾处理 0 自动或 1…列数，队列 2…7，块 FIFO 128…1024，结果行 0 自动或 ≥16 的 2 次幂 | 布局 |
| MXU | `MXU_RF_STYLE=0` `MXU_FIFO_STYLE=0` `MXU_AASK=1` `MXU_BRAW=1` `MXU_WASK=1` `MXU_PUMP=0` `KT=0` `MXU_SPL=0` | RAM 0 block，1 分布式 RF 或 ultra FIFO。其余为分组/供数开关 | 实现 |
| MXU | `DSP_PACK=0` `MX_CUT=0` `WEIGHT_BUF=0` | 0/1/2 原始或共享 A/W，切拍 0…4，缓存 FIFO/行/双页 | 实现 |
| VPU | `VPU_CL=2` `VPU_CNS=3` `VPU_SIG=0` `VPU_FSUM=0` `VPU_MAC=0` `OUTER=0` `VPU_OUTER1=0` `C8_STANDALONE=0` | 长路数 1…LANES，CNS 3/5，余为能力开关 | 精度 |
| VPU | `SFU_MODE=0` `SFU_SEG=16` `SFU_SHARE=0` `VEC_FMT=0` `SMX_MODE=0` `ROPE_MODE=0` `V_FWD=0` `WBUF_ROWS=0` | SFU 原始/LUT/PWL/多项式，16/32/64 段，共享/独立，FP32/BF16/FP16/定点，Softmax、旋转、转发各 0…2，写缓冲 0 自动或 4/8 | 分配 |
| TMEM | `TMEM_WORDS=65536` `RPB=64` `WPB=1` `TMEM_IMPL=3` `TMEM_NCP=3` `TMEM_RQ=0` | 32/48/64 Ki 字，读阈值和写路数，组织 0/1/3，副本 2/3/4/5/7，RQ 开关 | 实现 |
| TMEM | `TMEM_NSB=2` `TMEM_SBP=3` `TMEM_SBH=0` `TMEM_RPL=1` `TMEM_TDP=1` `TMEM_GST=1` `TMEM_PMP=0` `TMEM_STYLE=0` `TMEM_PRK=0` `TMEM_SDM=-1` | 子 bank 2/4，选位从 log₂(LANES) 起，哈希 0…2，重放/双口/借口，泵送 0/1/2，RAM block/ultra，顺序 24 bit、分侧 -1 或 8 bit | 精度 |
| TMEM | `ARB_POLICY=0` `RETRY_UNIT=0` `WRITE_UNIT=0` `TM_CUT=0` `TM_PACK=0` | 仲裁固定/轮询/年龄/水位，重试及部分写开关，切拍 0…2，存储 FP32/BF16×2/INT8×4 | 布局 |
| QUANT | `ACT_ROWS=16` `ACT_BLOCKS=128` `ACT_UCOLS=0` `QUANT_XD=1024` `QUANT_PW=1` `QUANT_R1=0` `QUANT_SWW=1` | 行 4/8/16，块 32/64/128，URAM 列 0…MCOLS，XD 0 或 2 的幂，PW 1/2，行首读，SW 宽 1/2/4 字 | 程序 |
| QUANT | `QUANT_QSTB=0` `QUANT_SPLIT=0` `QUANT_HL=0` `QUANT_QSTHL=0` `QONCE=0` | 行缓冲、分拆、高低合并、分组写、一次量化开关 | 精度 |
| QUANT | `ACT_BITS=8` `SUBBLOCK=32` `ACT_PUBLISH=0` `Q_SOURCE=0` `Q_KEEP_WRITE=1` `Q_IN_WORDS=0` `VQ_OP=0` `RMS_BUFS=1` `ACT_DUP=0` `SCALE_STORE=0` `ACT_ISOLATE=0` | 8/6/4 位，子组 16/32/64，按命令/块，源 TMEM/VPU/MXU，保写，缓存 0/768/2048 字，门控/归一化，1/2 行，别名、尺度压缩、隔离开关 | 程序 |
| DMA | `DMA_DEPTH=128` `DMA_LDQ=1` `DSTEP=0` `SE_R=0` `DSTEP2=0` `ST16=0` `ST16S=0` | 深度 32/64/128，LD 队列 1/2，流引擎及专用路数，双路、状态 0/1/2、单侧 | 实现 |
| 访存 | `NCH=2` `CB=64` `CHASH=0` `NAT_FILL=1` `RD_DEPTH=32` `BURST_BEATS=1` `PREFETCH_SLOTS=0` `AHEAD_CHUNKS=0` `PF_ROWS=1` `B_POLICY=0` `MAX_GRANTS=4` `AGE_LIMIT=16` | 逻辑通道及字节，哈希和填充，返回队列，突发 1/4/8，预取 0…2 槽、0/8/16/32 块、1/16 行，仲裁 0…4，连授 4/8/16，年龄 16/32/64 | 布局 |
| 状态 | `HIST_ROWS=0` `HIST_FMT=0` `KV_TILE=0` `SW_MERGE=0` `MEM_ROUTE=0` `CONST_KIB=0` `CONST_POLICY=0` `CONV_MODE=0` `DMA_DESC=0` | 历史 0/6/7/14 行、FP32/BF16/INT8，KV 0/16/32/64，合并 0/2/4/8，路由 0…3，常量 0/1/11/32 KiB，替换、卷积和描述符见 DMA §10 | 板级 |
| Shell | `HP_COUNT=2` `HP_BITS=128` `AXI_AW=40` `FAST_CLK=0` `TRACE_DEPTH=0` | 物理 HP 1/2，128 位，40 位，2× 时钟可用标识，追踪 0 或 2 的幂 | undefined |

- 实现类优先保持 ISA 和布局不变，比较 RTL 逐位结果、队列停顿和布线。调度、程序类先重生成程序与等待表。分配类重跑最高地址及活跃区检查。布局类检查编译映射和相关权重或状态重打包。精度类另验真实任务和格式协商。板级类重验约束、CDC 和驱动。
- `PROFILE` 和 `HSA_SCAFFOLD` 是模块参数。`C` 可由集成测试上层的常量函数从 preset 覆盖，示例见测试探针。不得同时维护另一套默认值。A 的 `MXU_E=0` 推导两路，历史 Qwen 的 4 路需显式覆盖。`FIFO_DEPTH` 传 MXU，`DMA_DEPTH` 传 DMA，`RD_DEPTH` 属桥。
- 宏只在 [include/hsa_defines.svh](include/hsa_defines.svh) 约定。SYNTHESIS 由工具设置，HSA_ASSERT_ON 和 HSA_TRACE_ON 预留给后续观测，目前不产生逻辑。关闭时移除定义。`SYNTHESIS` 不得改变功能选择。
- 当前不开放改变物理接口的 WG>1、SE_R>0、ACT_BITS≠8、TM_PACK≠0、MEM_ROUTE≠0、PMP 模型等组合。WG=8 还要求 MCOLS=NCH=8 及 D=CB=128，并增加原生 W 通道。PL DDR 需另定义控制器和窗口。FAST_CLK 标志只检查参数声明，真实 2× 相位仍需时序验证。

## 5. 编译和运行侧协作

| 项目 | 软件选项与硬件边界 | 验证入口 |
|---|---|---|
| E1 | PROG_MODE 默认 static，可研究 decode/unified。pos、need_logits 只在 ABI 允许时运行时更新。LOOP、字典和模板布局由编译端管理 | 比较 LOAD 次数、历史 5/6 切换及零次循环 |
| E2 | WEIGHT_MODE 默认 W8，混合 WF 按矩阵重打包，PAIR_POLICY 默认 off。PAIR 逐命令检查四位格式、WG=1、2M≤MCOLS、k0 偶、尺度对齐和 ACT 副本 | 单行与两行对照，A/B 晚到、失效与回填信用分别计量 |
| E3 | PREFILL_M 默认 1，试 2/4。HIST_AHEAD 默认 0，试 1/2 行。TM_ALLOC 与 DRAIN_LAYOUT 默认原布局 | 复核重排后 WAITC、TMEM 高水位及整行重放所需 FIFO |
| E4 | Q_SOURCE 单选，先不删可见写。FSUM 生产和取回须配对。省写或改语义先定义能力和旧链回退 | 随机满停，按位比较码、尺度及写次数 |
| E5 | DSP_PACK 先固定 WG=1，分开评估共享激活和共享权重。原核 PK 与 WG>1 绑定 | 负值、进位、偏置和分段解包，比较 DSP 与布线频率 |
| E6 | HIST_ROWS 和 KV_TILE 默认不缓存。前端保留回填和版本管理责任，VPU 不独立提交游标 | 环回、QST 后立即读、异常冲刷及会话切换 |

上下文上限、词表输出策略、剪枝宽度、历史地址与模型 revision 归软件资产。B 的 1024 位置需要重新生成状态布局，不能照搬 A 的 128 位置程序。`QONCE` 同时影响 LDA 和 ACT 写口，`QUANT_XD` 在原 board 未直传。C8 原始条件为 DSTEP 且八路、D≥32。独立 C8 属研究选项，禁止提前发布 CAPS。

## 6. 并行开发示例

1. VPU 负责人阅读 VPU Spec §§3–4、10，锁定 `vpu/hsa_vpu.sv` 的输入输出、重放和完成语义。
2. 在 vpu/ 增加实现文件，将其列在独立和完整清单、core 清单的 wrapper 之前。把对应 g_reference、g_base 或 g_experiment 分支的报错替换为具名实例。保留其他分支拒绝和空壳默认值。
3. 单模块测试顶层令 HSA_SCAFFOLD=0，选正确 VARIANT。在整核混合联调时由集成负责人对该实例单独传 0，其他仍空壳，不要误把整核关闭空壳。顶层全部就绪后再统一关闭。
4. 先单模块 Lint，再按 Golden Model、ISA、上游 RTL 对照逐元素结果和地址。检查连续拒写、尾掩码、复位与 done。最后按相同模型和输入复测系统周期、资源、时序及能耗。未通过退回上个已验证实现。

## B 首轮接口冻结（2026-12-29 Profile B-v2 升级与开发路线）

> 建议统一采用 **Profile B-v2（64K TMEM / 64K IMEM / 双 HP）**，以 **`ISSUE_MODE=0` + W8** 作首次功能联调，面向 `campus-sim` 园区演示切换至 **`ISSUE_MODE=1/2` + `mixed-attn` FP4 + 选择性子词表 LM Head**。唯一配置源见 [configs/hsa-omni-b-campus.json](../configs/hsa-omni-b-campus.json)，多 Agent 协作规范见 [AGENTS.md](../AGENTS.md)。

- **接口契约与主干进展**：[FRZ-001～009](../docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract) 与[园区演示四端对齐 Spec](../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md) 规定模块交接时序。PR #16（Shell `VARIANT=1/2`）、PR #19（TMEM `hsa_tmem_base.sv`）、PR #20（VPU `hsa_vpu.sv`）与 PR #22（MXU W8 R1–R8 `hsa_mxu_w8.sv`）已合入 `main`；前端 `sw_wr_idle` 经 Core 的 `wr_idle_i` 同网反馈 DMA 和 QUANT（`FRZ-001` 仍为当前最高优先缺口修复项）。
- **Profile B-v2 配置升级待同步项**：按 2026-12-29 决议，将 `hsa_config_pkg.sv`、`hsa_contract.sv` 与 `hsa_config_probe.sv`（探针 23/24）中的 Profile B 参数从原 `32K TMEM / 32K IMEM / 单 HP` 升级为 **`TMEM_WORDS=65536`、`IMEM_WORDS=65536`（8,192 条指令）、`HP_COUNT=2`**，并同步更新 `tests/tmem/tmem_b.cpp` 与 `tests/vpu/tb_checks.sv` 的越界测试边界（`32768 → 65536`）。
- **先打通再替换上板路线**：对尚未完成 `VARIANT=1`（或 W4F）的模块（SEQ/QUANT/ACT/DMA 及 W4F MXU），先通过 `VARIANT=0` 封装上游成熟 OpenTPU RTL 并接入双 HP Shell 尽快生成 ZCU102 位流跑通 `campus-sim` 闭环，再逐模块替换为自研裁剪 `VARIANT=1` 并做同激励回归。结构检查不验证时序或执行模型。
