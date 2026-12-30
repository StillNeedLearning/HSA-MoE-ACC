# ZCU102 Shell：CSR、原生口桥接与排空

## 启用条件

真实实现由 `HSA_SCAFFOLD=0, VARIANT=1` 显式启用。默认仍为 scaffold；
`VARIANT=0` 非 scaffold 时保留 `HSA_MISSING_zcu102_shell_reference`，实验分支仍报缺失。
不改变端口、config 包、contract 或既有检查脚本。

本版只支持 **同一根时钟**连接 `clk/ctrl_clk/hp_clk`，不仅要求频率相等；
`COMMON_CLOCK=0` 拒绝 elaboration。没有实现异步 CDC，也不能把独立多位信号同步器当作替代。
后续异步 BD 必须增加 AXI Clock Converter/异步 FIFO、复位握手和对应时序约束。

固定支持两个 512-bit 原生逻辑通道、128-bit HP、40-bit AXI 地址。
每个逻辑通道各缓存一个命令和一条独立写数据；每个物理 HP 同时只处理一笔事务，优先清晰、可验证。
PROFILE_A/A_SEQ/X 分别连接两路 HP，PROFILE_B 的两逻辑通道轮转仲裁到 HP0，HP1 永不发起事务。

## CSR

4 KiB 窗口内使用字节偏移。AW/W 分别锁存，任意先后到达；两者齐备后仅执行一次，
BVALID/RVALID 及响应载荷在反压期间保持。支持按 WSTRB 合并普通寄存器；动作仅由低字节选通触发。
未映射地址、非 4 B 对齐地址、只读寄存器写入和非法控制组合返回 SLVERR，不产生动作。

| 偏移 | 名称 | 行为 |
|---|---|---|
| 0x000 | ID | 只读 `0x48534131`，标识本实现，不冒用历史板卡 BUILD_ID |
| 0x004 | ABI version | 只读 `0x00010000` |
| 0x008 | CTRL | bit0 RUN 电平；bit1 LOAD、bit2 CLEAR 为动作，三者互斥 |
| 0x00C | STATUS | HALTED[0]、ERROR[1]、LOADING[2]、WR_IDLE[3]、AXI_ERR[4]、CALIB[6:5]、RUN[7] |
| 0x010 / 0x014 | PROG_ADDR / PROG_N | 逻辑字节地址 / 指令条数，运行或装载期间拒绝改写 |
| 0x020 | ICOUNT | 核输入指令计数，只读 |
| 0x040 | Geometry | HP_COUNT[15:8]、HP_BITS[7:0] |
| 0x044 | Capabilities | bit0 common-clock、bit1 byte mask、bit2 ARG、bit3 snapshot |
| 0x060…0x07C | ARG0…ARG7 | ARG0 位于 rinit 低 32 位，运行或装载期间不可修改 |
| 0x080 | SNAP | 写 bit0=1 同时锁存 8 路完整 perf 记录 |
| 0x100+0x20i | perf i | 顺序为 seq/dma/mxu/quant/vpu/tmem/actram/mem_frontend |

各 perf 块：+0 valid，+4/+8 busy low/high，+0xC/+0x10 stall low/high，
+0x14/+0x18 commits low/high。读 0x100 也触发八路快照；后续读取保持该快照，直到显式 SNAP 或再次读 0x100。
性能数值来自核输入，不由 Shell 编造。

`CTRL=0` 停止优先，取消未提交内部任务并进入排空。
LOAD 必须在旧 RUN=0、校准就绪、内外全部空闲、程序范围合法时接受，输出单拍 load_req/ic_inv。
程序地址需 32 B 对齐，长度非零；非 ICACHE 配置长度不得超过 IMEM_WORDS/8，末地址不得超出两通道总窗口。
RUN 还要求复位后八个 ARG 均至少完整写入一次，输出 run **单拍**，CSR RUN 电平持续记录启动状态。
重复写 RUN=1 不重复触发。CHAIN 本轮明确拒绝并锁存控制错误，不静默伪造跨段执行。
CLEAR 仅在停止且排空后输出 clear_req 清核计数；**不清 AXI_ERR/n_err**，也不重置写完成债务计数。

CALIB=11 表示三个复位输入均释放、复位排空完成；它不是 DDR PHY 训练测量。
与 Spec 的历史 PS DDR 板壳一致，平台仍必须独立进行预留区与 DDR 自检，不能只凭此字段证明 DDR 可用。

## 原生口与 HP 映射

默认 DDR_BASE=`0x20000000`，CHANNEL_BYTES=`0x20000000`（512 MiB）。
通道 ch 的物理地址为 `DDR_BASE + ch*CHANNEL_BYTES + (n_caddr << 6)`；
行范围与加法进位均检查，非法地址不发 AXI，锁存对应 n_err。
可通过参数配置窗口，必须 64 B 对齐且全部位于 40-bit 地址空间内。

每个 64 B 原生请求转换为 LEN=3、SIZE=4、BURST=INCR 的四拍 AXI 突发。
低 128 bit 对应最低地址，64-bit mask 按低到高切成四个 16-bit WSTRB；WSTRB=0 也保留该 AXI 拍。
AW 与 W 独立握手，最后一拍 WLAST，等待 B 后才累计对应逻辑通道 16-bit n_wdone（模 65536）。
失败 B 也结清一笔原生写债务，但同时置错、停发，绝不能用计数归零认定成功。
读收齐四拍且 RID/RRESP/RLAST 全合法后才单拍发布 n_rvalid，按通道保序。
非零 RID/BID、错误响应或错误 RLAST 均锁错；缺少末拍时保守等到 RLAST，不能猜测事务已经消失。

WR_IDLE 还检查外部 wr_idle、frontend_idle、桥内未确认写、命令/数据缓冲及当拍新写。
HALTED 直接反映核停发，独立于 WR_IDLE；所有读也必须排空后才能接受下一轮启动。

## FRZ-008 停止与复位

正常路径：IDLE → AR → READ → IDLE，或 IDLE → WRITE(AW/W) → RESP(B) → IDLE。
停止/错误立即拒收新的原生命令；已经断言的 AW/AR/W 不因软件停止而撤销。
对外在途事务继续完成，旧读被标记丢弃，未发出的原生缓冲取消。
待内外读写、装载与前端全部空闲，才退出排空并允许下一轮。

核/控制复位保留桥的已发事务账目和丢弃标记；复位后 ARG、程序和快照作废，
校准状态维持 00，直到旧响应全部排空；这时才清桥错和完成计数。
HP 复位期间 VALID/READY 不对外发出，账目仍保留，释放后继续排空。
**此策略要求 PS 侧仍能返回旧响应。** 若硬 AXI 复位把响应永久销毁，模块会保持拒收，
需要系统级协调重初始化；不能凭超时或清计数宣布成功。首次上电状态由 FPGA 可综合寄存器初值建立。

本版没有“忽略全部外部债务后重新编号”的捷径，因此不会把旧 R/B 当作新轮事务。
清除未发原生任务时，前端需遵守冻结合同取消这些任务，不能继续等被取消命令的 done。

## 验证

指定环境为 WSL Ubuntu-24.04、Verilator 5.020；仅 RTL 仿真，不涉及综合、时序收敛、位流或实板性能。
当前四种 PROFILE 的真实实现 lint、SYNTHESIS 预处理 lint，以及 PROFILE_A/B 的实际构建与仿真均通过，退出码 0。
原始 check_rtl.ps1 全套退出码 0，输出 `PASS structural checks only`；
按现有脚本实际执行为 26 次正向 lint、21 项配置拒绝和另外 3 项顶层负向拒绝，未删改任何检查。
初次构建因缺少 make/C++ 退出码 127，原始失败记录保留。
用户批准后已补齐依赖；最终工具为 Verilator 5.020、g++ 13.3.0、GNU Make 4.3，未修改检查脚本或上游文件。

| 场景 | PROFILE_A：双 HP | PROFILE_B：合流 HP0 |
|---|---|---|
| CSR AW/W 任意先后、B/R 反压、LOAD 单次动作、ARG 与八路快照 | PASS | PASS |
| HALTED=1、B 未确认时 WR_IDLE=0 | PASS | PASS |
| 四拍 128-bit 原生读写、64-bit 字节掩码、两逻辑通道、固定种子随机反压 | PASS | PASS，HP1 零发射断言启用 |
| 末笔 BRESP=SLVERR、读错误、地址越界、黏滞错误及拒收 | PASS | PASS |
| 在途停止/复位旧读丢弃，排空后新请求正常返回 | PASS | PASS |

构建和仿真均使用 `--assert`，未关闭载荷稳定或功能断言；两个程序分别输出 `PASS ALL FIVE SCENARIOS PROFILE=0/2`。
这些结果只证明本测试台覆盖的同钟功能，不代表硬 AXI 复位能恢复被互连永久销毁的响应，也未验证异步 CDC。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_rtl.ps1 -Distribution Ubuntu-24.04
wsl.exe -d Ubuntu-24.04 --cd <repo> --exec verilator --lint-only --sv -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM --top-module hsa_zcu102_shell -f rtl/filelists/hsa_zcu102_shell.f -GHSA_SCAFFOLD=0 -GVARIANT=1
wsl.exe -d Ubuntu-24.04 --cd <repo> --exec verilator --binary --sv --timing --assert -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-TIMESCALEMOD --top-module tb_hsa_zcu102_shell -f rtl/filelists/hsa_zcu102_shell.f tests/rtl/tb_hsa_zcu102_shell.sv -Mdir output/hsa-shell-<UTC>/build-a -j 2
wsl.exe -d Ubuntu-24.04 --cd <repo> --exec output/hsa-shell-<UTC>/build-a/Vtb_hsa_zcu102_shell
```

PROFILE_B 在构建命令追加 `-GPROFILE=2`，使用独立 build-b 目录。
UNUSEDSIGNAL/UNUSEDPARAM 与既有结构脚本采用同一冻结 ABI 豁免；TIMESCALEMOD 仅用于 testbench 与无 timescale 的冻结包混编。
无全局关闭 WIDTH、握手断言或其他功能告警。

测试含固定种子 LFSR 反压、AXI 载荷稳定断言以及以下五类：
AW/W 先后及 CSR 反压/ARG/快照；HALTED 与 WR_IDLE 分离；四拍读写/逐字节掩码/单 HP 合流；
末笔 SLVERR 黏滞、读错及越界拒发；在途停止和复位旧读隔离与新轮请求。

最终结构回归及四配置/SYNTHESIS lint：`output/hsa-shell-20261219T040345667021Z/report.json`。
PROFILE_A 原始输出：`output/hsa-shell-20261219T040117695759Z/sim-a.log`，构建与运行退出码均为 0。
PROFILE_B 原始输出：`output/hsa-shell-20261219T040245774649Z/sim-b.log`，构建与运行退出码均为 0。
每次构建目录保留当时 RTL/testbench 副本，最终汇总核对副本与工作树 SHA256 一致。
构建环境缺失记录：`output/hsa-shell-20261218T170222062708Z/report.json`，失败证据保留。
上述仿真阶段没有进行综合或布局布线；后续 OOC 综合单独记录如下。未加载位流、修改驱动或测量硬件性能。

最终汇总：`output/hsa-shell-20261219T040558293348Z/report.json`，`passed=true`。汇总验证 10 条场景 PASS、全部命令退出码、两次构建副本指纹及模块端口未变；中间构建记录不代替最终验收状态。

## Vivado 2018.3 OOC 综合实测（xczu9eg）

器件为 `xczu9eg-ffvb1156-2-e`，工具为本机 Vivado 2018.3 / SW Build 2405991。
`rtl/zcu102_shell_ooc.tcl` 直接按原文件清单读入仓库源文件，使用非工程命令流；
只开启 `HSA_SCAFFOLD=0, VARIANT=1, PROFILE=0/2`，没有常量替代接口或裁掉真实实现。
每组独立运行 synth_design、report_utilization、report_timing_summary、check_timing、report_drc 并输出 DCP。
当前有效采集矩阵位于 `output/hsa-shell-ooc-20261219T043025836142Z/report.json`。

### 最小兼容修改与有效性检查

- Vivado 2018.3 对 `default_nettype none` 与原有 input logic/类型化输入组合报 Synth 8-6735。
  仅在 SYNTHESIS 预处理中采用默认 wire；仿真仍保持 none，不修改端口列表。
- 该版本对 `$countones` 报 Synth 8-639，但仍可能以零错误退出，并错误常量折叠 RUN/LOAD/CLEAR。
  三位动作检查改为 001/010/100 显式等价比较。发现此问题的旧网表未作为面积/时序基线。
- 脚本还核对 run/load_req/clear_req/ic_inv 的综合驱动，禁止控制脉冲被常量绑死或删除。
- 源码修改后完整结构回归及 A/B 十项 Verilator 仿真重新通过，原测试文件未修改。
  证据：`output/hsa-shell-ooc-regression-20261219T042824251645Z/report.json`。

### 资源与时序

| 配置 | 目标 MHz | LUT | FF | BRAM tile | DSP | Latch | 内部 WNS ns | 估算最大 MHz |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| PROFILE_A | 100 | 3042 | 6835 | 0 | 0 | 0 | +7.458 | 393.391 |
| PROFILE_A | 200 | 3042 | 6835 | 0 | 0 | 0 | +2.458 | 393.391 |
| PROFILE_A | 250 | 3043 | 6835 | 0 | 0 | 0 | +1.492 | 398.724 |
| PROFILE_B | 100 | 2204 | 5303 | 0 | 0 | 0 | +7.115 | 346.620 |
| PROFILE_B | 200 | 2204 | 5303 | 0 | 0 | 0 | +2.115 | 346.620 |
| PROFILE_B | 250 | 2207 | 5303 | 0 | 0 | 0 | +1.149 | 350.754 |

六组 Vivado 进程均退出码 0，全部 DRC 违规、黑盒与 Latch 计数为 0。
PROFILE_A 各组综合阶段有 224 条 Warning、PROFILE_B 为 208 条，Critical Warning 均为 0，未宣称零告警。
主要涉及冻结诊断分支的 elaboration $error、未使用 ABI 输入、常量元数据输出，以及 snapshot struct 无法推断 RAM 后使用寄存器。
没有继续保留不支持 $countones 的告警。
check_timing 报告 A/B 分别有 3,167 / 3,017 个输入端口未设置 input delay；内部无时钟和未约束内部端点计数为 0。

WNS 仅统计 core_clk 内部寄存器到寄存器路径；未设置外部输入/输出 delay。
本机该版本没有原生 check_design 命令，因此 `check_design.rpt` 汇总原生 check_timing 与 report_drc 的结果，
不会把未执行的命令记作通过。除 DRC/黑盒/Latch 统计外，完整保留未约束 I/O 等检查提示。

估算最大频率采用 `1000 / (目标周期 ns − WNS ns)`，只反映当前综合网表的内部路径。
没有设置 HD.CLK_SRC 来猜测顶层时钟源，Vivado 对 OOC 时钟延迟/偏斜估计不足给出警告。
结果不包含 PS、BD、互连、布局布线、实际时钟树或板级 I/O 约束，不能称为可达板频或时序收敛。
BRAM/DSP 统计只针对 Shell，不能当作整个 HSA 加速器的面积。

### 复现

Tcl 参数依次为 PROFILE、目标周期 ns、全新输出目录；用 10/5/4 ns 分别探索 100/200/250 MHz。
必须将 Vivado 进程工作目录也放入该输出目录，避免根目录产生 .Xil、journal 或临时工程。

```powershell
$repo = (Get-Location).Path
$out = Join-Path $repo ('output/hsa-shell-ooc-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffffffZ'))
New-Item -ItemType Directory -Path $out | Out-Null
Push-Location $out
try {
    & 'D:/Xilinx/Vivado/2018.3/bin/vivado.bat' -mode batch -notrace -source "$repo/rtl/zcu102_shell_ooc.tcl" -tclargs 0 10.0 $out
    if ($LASTEXITCODE -ne 0) { throw "OOC failed: $LASTEXITCODE" }
} finally {
    Pop-Location
}
```

PROFILE_B 将第一个参数改为 2；每个频点必须新建输出目录。
全部失败尝试均保留在旧时间戳目录中，不用其结果替代修正后的有效基线。

OOC 最终汇总：`output/hsa-shell-ooc-20261219T043746362900Z/report.json`，`passed=true`，包含六组实际命令、退出码、资源、WNS、控制驱动、报告指纹和回归证据。

## 真板 SNAP 访问修复与双路径验收

复用原位流，未改 RTL、BD 或驱动。HPM0 寄存器值 `0x800` 的
位宽字段为 `[9:8]=00`，对应 32-bit，与 BD 和历史配置一致。
不能把寄存器整体非零误读为 128-bit。

故障发生在主机访问层：Python 3.10.6 的 `ctypes.c_uint32.value`
setter 在写入前读取目标。GDB 捕获到 `_ctypes` 内的
`ldr w5, [x20]`，故障虚拟地址 `0xfffff7fed080` 对应 CSR 的
只写 SNAP 偏移 `0x80`；该地址没有读实现，读响应为 SLVERR。
同场隔离探针中，ctypes 写 0/1 均退出 -7，而固定 32-bit STR
写 0/1 均退出 0，STATUS 保持 `0x69`。
已布线 DCP 导出的 LUT 真值表也确认：提交合法 SNAP 写入时
BRESP 错误位为 0，写 1 的快照使能为 1，RUN=0/1 均成立。

修复仅替换 Python CSR 写入路径：固定 AArch64
`STR W1,[X0]; DSB SY; RET`，无目标预读；代码页先写后切换为 RX，
执行前以普通内存验证。所有 CSR 写入及退出 STOP 均复用该路径。
显式 SNAP 后先读其余 55 个字段，最后才读 `0x100`，避免后者的
读触发行为掩盖显式 SNAP 是否成功；再与读触发快照逐字段比较。

| 实板用例 | 每通道行数 | dma busy cycles | dma commits | 两种快照逐字段一致 |
|---|---:|---:|---:|---|
| HP0，全字节 | 4 | 190 | 4 | PASS |
| HP1，全字节 | 4 | 190 | 4 | PASS |
| 双 HP，全字节 | 8 | 803 | 16 | PASS |
| 双 HP，偶字节 | 8 | 766 | 16 | PASS |
| 双 HP，奇字节 | 8 | 777 | 16 | PASS |

五组源数据、变换结果、未写掩码字节、HALTED/WR_IDLE、ICOUNT
及八路 perf 记录均通过；仅 seq/dma 有效，其余六路保持 invalid。
实板命令 `sudo python3 -B accept_snap.py` 中 BIST 子进程退出码为 0，
报告 `full_shell_acceptance=true`、`known_limitations=[]`。
PC 与板端 `hsa_shell_selftest.py --self-test` 均 8/8 通过；
`pycodestyle --max-line-length=120 boards/zcu102/hsa_shell_selftest.py` 退出码 0。

证据目录：`output/hsa-shell-snap-fixed-20261220T0352272221863Z/`，
含汇总、原始实板报告、GDB 日志及可复现证据校验脚本。
网表诊断保存在 `output/hsa-shell-snap-investigation-20261220T0322549774662Z/`。
本次 boot_id 为 `810e3cdf-926f-487e-b345-0c579ab11912`；
板端日期仍为 2022 年，使用本机 UTC 采集目录与 boot_id 关联证据。
此处验收范围是 Shell/BIST 及两条快照路径，不代表 hsa_core 或模型推理性能。

## 多在途桥接：VARIANT=2

端口和 CSR 映射不变，参数新增 `MAX_OUTSTANDING=4`，允许 1～16。
`HSA_SCAFFOLD=1` 和 VARIANT=0 的缺失诊断保持不变。
两种实现共用 `g_base` 的 CSR、native 输入缓冲、校准门控和排空控制；
原单事务桥的完整代码保留在 `g_single`，新实现位于 `g_base.g_experiment`。
COMMON_CLOCK=1 仍要求三个接口实际同源，不提供异步 CDC 功能。

每个物理 HP 有独立的读、写 credit 池，默认可同时保留四笔读和四笔写：

- AR 使用保持寄存器，地址在反压期间不变；握手后进入读 owner/drop 环形队列。
  所有 AXI ID 固定为 0，依靠 AXI 同 ID 保序接收四拍 R，按 owner 发布完整 512-bit 数据。
  单个拼接器处理队首返回，不把一条突发的四拍拆成四个事务。
- 写槽保存地址、512-bit payload、64-bit 字节掩码及 owner。
  AW 发射、W 四拍发送、B 回收各有独立队首和计数。
  W 不依赖 B 才启动下一槽，AW 可以在 W 被阻塞时前进四槽；
  只有对应 AW/W 都握手完成才接收该槽 B，按 owner 更新 16-bit n_wdone。
- 正常 B 完成与范围错误完成若同拍命中相同通道，完成计数合并递增，避免 NBA 覆盖。
  地址越界不发 AXI，并保留既有错误完成语义；任何错误均不能被计数归零掩盖。
- PROFILE_B 的两个逻辑通道以 round-robin 合流到 HP0，共享该物理口的四个 credit；
  HP1 不发送 AR/AW/W，也不置 BREADY/RREADY。

FRZ-008：核/控制复位不清除外部债务。停止或错误后不再接纳新工作，
已经呈现的 AR 保持有效，已入槽的 AW/W/B 写义务继续排空。
所有旧读槽和待握手 AR 标记 drop，旧 R 只排空、不发布到下一轮。
直到读写槽、输入缓冲和上游 idle 全部满足后，才能恢复校准并接受新 RUN。
外部 PS AXI 硬复位若直接销毁响应，仍需平台协调重新初始化，不能凭空清账。
不同方向是独立 AXI 流，不提供读写地址相关性追踪；有数据依赖时必须等待
n_wdone/WR_IDLE 等完成屏障，不能以 AW 握手代替写入完成。

### Verilator 实测

WSL Ubuntu-24.04、Verilator 5.020，`--binary --sv --timing --assert`。
VARIANT=1/2 × PROFILE_A/B 均通过原五类场景，原 VARIANT=1 的十项断言场景未删改。
额外检查四笔读保序、读写队列同时各四笔在途、W 阻塞时四笔 AW 前进、
B 错误后写排空及旧读丢弃、四笔旧读跨复位隔离，单 HP 下始终断言 HP1 零发射。
默认深度 4 做完整功能验证；深度 2、8 本轮只做 lint，不宣称已做全部功能覆盖。

微基准每逻辑通道发 64 笔读，再发 64 笔写，每笔 64 B，
每方向共 8192 B。两种实现使用相同的排队 DDR 模型、相同地址/数据与输入次序：
AR 接收后 30 拍产生首个 RVALID，末拍 W 接收后 30 拍产生 BVALID；
R 每次传输后有一个空拍，W 可以连续，关闭随机反压。
周期统计包含 native 输入握手、流水填充及尾部排空；读写分开统计。
以下是该有限长度模型的 RTL 仿真结果，不能当作真板 DDR 带宽。

| Profile | Variant | 读周期 | 写周期 | 聚合读 B/cycle | 聚合写 B/cycle | 读提速 | 写提速 |
|---|---:|---:|---:|---:|---:|---:|---:|
| A，双 HP | 1 | 2499 | 2372 | 3.278 | 3.454 | 1× | 1× |
| A，双 HP | 2 | 651 | 608 | 12.584 | 13.474 | 3.839× | 3.901× |
| B，单 HP 合流 | 1 | 4995 | 4740 | 1.640 | 1.728 | 1× | 1× |
| B，单 HP 合流 | 2 | 1275 | 1200 | 6.425 | 6.827 | 3.918× | 3.950× |

微基准同时核对逐笔读数据顺序、最终写入数据和实际在途高水位，
不只用一次握手计数代替完成检查。固定 64 笔的生产循环保留为运行时循环，
避免 Verilator 5.020 在大量静态 fork 展开时生成缺少协程返回的包装函数；
首次失败生成代码、异常调用栈和反汇编均保留，未手工修改生成的 C++ 充当通过证据。

### Vivado 2018.3 同源 OOC A/B

器件 xczu9eg-ffvb1156-2-e，PROFILE_A、深度 4。
两种 VARIANT 都从本次相同最终 RTL 重新综合，未以历史数字替代本次 A/B。
WNS 是综合后 core_clk 内部寄存器路径的 slack；没有布局布线和外部 IO delay，
不能据此承诺真板 200/250 MHz 工作。

| Variant | 目标 MHz | LUT | FF | BRAM tile | DSP | Latch | WNS ns | DRC violations | Critical Warning |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 100 | 3042 | 6835 | 0 | 0 | 0 | +7.458 | 0 | 0 |
| 2 | 100 | 4258 | 11171 | 0 | 0 | 0 | +7.174 | 0 | 0 |
| 1 | 200 | 3042 | 6835 | 0 | 0 | 0 | +2.458 | 0 | 0 |
| 2 | 200 | 4258 | 11171 | 0 | 0 | 0 | +2.174 | 0 | 0 |
| 1 | 250 | 3043 | 6835 | 0 | 0 | 0 | +1.492 | 0 | 0 |
| 2 | 250 | 4262 | 11171 | 0 | 0 | 0 | +1.207 | 0 | 0 |

队列 payload 采用寄存器保存，本轮 BRAM 用量为零；并发收益伴随 LUT/FF 增加。
零 Critical Warning 不等于零普通 Warning，原有 elaboration-system-task 等普通告警保留在日志中。

### 命令与证据

检查脚本和 `rtl/zcu102_shell_ooc.tcl` 均未修改。
前者完整退出码 0，并输出 `PASS structural checks only`；当前仓库实际日志为
23 条正向检查、24 条 REJECT OK，另有最终 PASS 汇总行，与任务文字中的历史计数口径不同。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File rtl/scripts/check_rtl.ps1 -Distribution Ubuntu-24.04
```

WSL 内从仓库根目录执行（每次使用新的 Mdir、日志和 REPORT 路径）：

```sh
verilator --binary --sv --timing --assert -j 2 -CFLAGS -O0 \
  -Wno-fatal -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-TIMESCALEMOD \
  -f rtl/filelists/hsa_zcu102_shell.f tests/rtl/tb_hsa_zcu102_shell.sv \
  --top-module tb_hsa_zcu102_shell -GVARIANT=2 -GPROFILE=0 -GBENCH=1 --Mdir "$OUT"
"$OUT/Vtb_hsa_zcu102_shell" +REPORT="$OUT/bench.json"
```

VARIANT 换成 1、PROFILE 换成 2、BENCH=0 可复现其他组合；BENCH=0 跑功能场景。
OOC 以原脚本运行 VARIANT=1；VARIANT=2 在忽略的 output 目录生成原脚本副本，
仅将源码根路径固定到临时 ASCII 映射、generic 的 VARIANT=1 改为 2。
以 Vivado `-mode batch -source 副本 -tclargs 0 10/5/4 独立输出目录` 运行，
不修改已验收入口，也不在仓库根目录留下 journal 或工程。

完整证据：`output/hsa-shell-v2-20261220T0433102677124Z/report.json`，
包含每次退出码、四组微基准、六组 OOC 原始报告及源码指纹。
本轮只验证 RTL 仿真与 OOC 综合，未构建新位流、未上板测试 VARIANT=2。

## 2026-12-29 Profile B-v2 园区演示对齐要求

按 [园区演示四端对齐 Spec](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md) 与 [configs/hsa-omni-b-campus.json](../configs/hsa-omni-b-campus.json)，ZCU102 Shell 后续演进需对齐以下四点：

1. **Profile B-v2 启用双 HP 与多在途**：Profile B 升级为 **`HP_COUNT=2`（双 128-bit HP，280 MHz 目标起步）**，优先采用本模块已仿真的 **`VARIANT=2`（`MAX_OUTSTANDING=4`）**，不再强制 B 走单 HP 合流。
2. **IMEM 上限同步至 8,192 条**：随 `IMEM_WORDS=65536`，Shell 的 `LOAD` 长度检查（`IMEM_WORDS/8`）及配套 `boards/zcu102/hsa_shell_runtime.py` 的默认 `max_instructions` 同步放宽至 **8,192 条**。
3. **异步时钟与 CDC 补齐**：本模块当前 `COMMON_CLOCK=1` 仅支持同源同频；升级至 280 MHz HP 异步档时，须在 `boards/zcu102/build_hsa_shell.tcl` 的 BD 中补齐 AXI Clock Converter / 异步 FIFO、跨域复位与时序约束。
4. **DDR 窗口选择**：默认 1 GiB 窗口（`DDR_BASE=0x20000000`）可容纳 `mixed-attn` 子词表镜像（~818–843 MiB）与 1024 状态/前缀快照；若在同位流执行 W8 全词表联调（~1.75 GiB），须配置 2 GiB 高窗（`0x8_0000_0000`）或由清单显式区分两套内存映射。
