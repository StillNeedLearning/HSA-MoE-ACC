# HSA VPU 验证与复现

当前验收数据、接口边界、未覆盖内容见[交付记录](handoff.md)。联调命令及检查项见[联调说明](integration.md)。

## 首次运行

从仓库根目录运行。环境为 PowerShell 7、Python 3.11、NumPy 和 Vivado 2018.2。脚本将每次运行的文件放在仓库同级的 `vpu_runs`，TEMP、TMP 和 TMPDIR 在结束后还原。若使用浅克隆，team 用例需要先取回下列两个 Git 对象。

```powershell
git fetch --no-tags --depth 1 origin a78a2653b1ce32a82ead99bc1ba416752f70191f
git fetch --no-tags --depth 1 origin a41e2b41ef969a867ab1e0c1550133127737e15e
./tests/vpu/run_pc14.ps1 -Suite checks
./tests/vpu/run_pc14.ps1 -Suite pc14
./tests/vpu/run_pc14.ps1 -Suite vectors
./tests/vpu/run_pc14.ps1 -Suite stress
./tests/vpu/run_pc14.ps1 -Suite stress -LongLanes 1
./tests/vpu/run_pc14.ps1 -Suite routing
./tests/vpu/run_pc14.ps1 -Suite integration
./tests/vpu/run_pc14.ps1 -Suite integration -Conflict
./tests/vpu/run_pc14.ps1 -Suite integration -ConflictB
./tests/vpu/run_pc14.ps1 -Suite team
./tests/vpu/run_pc14.ps1 -Suite compare
./tests/vpu/run_ooc.ps1 -Argmax -Rmax -Route
```

- `checks` 读取 [check_cases.py](check_cases.py) 生成的 425 条命令，逐地址参考算法独立于硬件的行区间扫描。检查错误码、完成时刻、有效地址、读写副作用、性能计数与复位。
- `routing` 在 HSA 实例打开 ARGMAX，`integration` 用上游 SEQ 和 TMEM 检查短指令链。
- `team` 从固定的 Git 对象提取队友 TMEM、QUANT 和 ACT RAM 到临时目录，不切换分支。由 [chains.py](chains.py) 生成指令、输入、各次写回和 ACT 期望值。检查日志中的 `PASS TEAM`。
- 静态检查运行 `bash rtl/scripts/check_rtl.sh`。上游特定文件和行的警告说明在 [opentpu_vpu.vlt](../../rtl/vpu/opentpu_vpu.vlt)，HSA 模块继续接受仓库原有检查。

## 当前模块的延迟与实现

最后两条命令在 HSA 实例启用 ARGMAX 和 RMAX。第一条用 `-Suite compare` 运行单条 PC14 乘法，第二条运行模块独立综合和布局布线。配置为 LANES=8、CL=2、WBUF=1、HAS_SE=0、OUTER=0，时钟 10 ns。以接受命令的上升沿为第 0 拍，读取日志中 `PC14 latency` 的首次读、首次写、完成拍号及阻塞次数。独立实现目录内查看 `utilization.rpt`、`timing.rpt`、`route_status.rpt`、`routed_utilization.rpt` 和 `routed_timing.rpt`。报告仅覆盖模块内部时序。

## PC14 向量乘法

从仓库根目录用 PowerShell 运行 `./tests/vpu/run_pc14.ps1`。默认使用 Vivado 2018.2，可用 `-Bin` 指定其他 Vivado 的 bin 目录。脚本打印独立临时目录，保留日志。旧版 xvlog 要求声明在使用之前，脚本只在临时副本里提前声明 en 和 beg_c。

默认测试 [hsa_vpu](../../rtl/vpu/hsa_vpu.sv) 的 PROFILE_B、VARIANT=1、HSA_SCAFFOLD=0。脚本读取 hsa_vpu.f，正式仓库中的上游源码保持原样。Vivado 2018.2 直接用上游文件清单编译时仍需处理声明顺序。

每次仿真会在仓库同级的 `vpu_runs/pc14-<GUID>/` 下保存编译产物和日志。脚本运行期间将 TEMP、TMP 和 TMPDIR 指向该次运行的 tmp 子目录，结束后恢复原值。

## 从命令跟到写回

用例取自 [VPU 规格](../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_VPU模块设计Spec.md) 的 PC14。测试直接送入已解析的命令，用合成 FP32 数据代替真实模型输入。

1. [otpu_vpu.sv](../../third_party/opentpu/rtl/vpu/otpu_vpu.sv) 在 start 和 rdy 握手后将命令放进 cq。队首 hc 的 w4 表示 1 行 2048 列，w6 的 func 为 3，bmode 为 0。
2. 对第 i 列，ta 和 tb 分别读 24580+i 与 28676+i。每组 8 列，共 256 组。测试台模拟同步读，ren 有效时更新两路返回。
3. mi、mi2 和 m0 传递指令信息，使其与返回数据对齐。MUL 使用第一个运算槽，相关浮点流水线见 [otpu_fpipe.sv](../../third_party/opentpu/rtl/vpu/otpu_fpipe.sv)。测试输入的尾数随列变化，第二个操作数交替取 ±2，因此可以直接按位构造精确期望值。
4. WBUF 开启。规格示例中的目标范围为 30725～32772，超过 B 版 32768 字容量。本测试把目标移到 20480～22527，输入地址不变。此布局只适用于独立单测，整网仍需重新分配地址。测试台在第 256 列和最后一组分别拒写 50 拍，逐拍检查地址与结果，检查全部写入被接受前不会报告 done。

## 验证范围

运行成功时应打印 `PASS PC14 2048 products, 50 blocked cycles, one done`。默认 HSA 模式还会打印 `PASS HSA B paired replay and disabled ARGMAX rejection`。

HSA 封装用 busy 限制单条在途。测试台在第 64 和 144 列分别模拟 VA 和 VB 冲突，成功侧保持，失败侧先返回未知值，下一拍补齐。默认 HSA 模式在乘法退休后再发送 B_W8_VOP_MASK 中未启用的 ARGMAX，要求只返回一次带 ERR_CONFIG 的 done，且无读写。公共 ISA 和默认空壳开关未修改。

## 算子逐位对照

在仓库根目录运行以下 PowerShell 命令。需要 Python 和 NumPy。两条命令均只运行新用例，数据和日志分别保存在仓库同级的 `vpu_runs/vectors-<GUID>/` 和 `vpu_runs/routing-<GUID>/`。

```powershell
./tests/vpu/run_pc14.ps1 -Suite vectors
./tests/vpu/run_pc14.ps1 -Suite routing
```

[golden.py](golden.py) 使用固定种子 20261223，调用仓库固定版本的 OpenTPU ISA 模拟器生成指令、输入和预期 FP32 位型。[tb_vectors.sv](tb_vectors.sv) 模拟同步读，按写地址逐字检查结果，拒绝越界、重复写和完成时缺字。

- 第一条命令运行 HSA B 版 50 组。RSSQ、RSUM 各覆盖 2048、63、64、65 列，另加 4 行连续 2048 列。分别在归约树输出有效时和写回时核对每行位型。首组采用 PC6 的单行 2048 列、输入字 0 和输出字 20480，检查不读取 B。ADD、SUB、MUL、MAX、COPY、FILL、EXP2、EXP2SUB、RECIP、RSQRT 各覆盖双行 1、7、8、9 列。
- 第二条命令在 HSA 实例启用 ARGMAX，运行 12 组路由测试。7、63、64、65、256、2048 列分别配索引基址 −7 和 1000。每组四行覆盖全负、尾列最大、正负零和并列最大值。逐行检查最大值和索引同时通过第 0、1 路按顺序写回。Python 另用手写期望值核对最大值和索引。

## B 版边界与连续指令

从仓库根目录运行 `./tests/vpu/run_pc14.ps1 -Suite stress`。此模式仅运行新用例。日志与输入保存在仓库同级的 `vpu_runs/stress-<GUID>/`。预期日志包含四个 reset phase OK 和 `PASS STRESS 269 commands, 4 resets`（数字前可能有空格）。

| 分组 | 覆盖 |
| --- | --- |
| 1～12 | 12 个基础算子逐位对照，输入含正负零、非规格化数、最小正规数、无穷、带载荷的 NaN、最大有限值和舍入边界 |
| 13～204 | ADD、SUB、MUL、MAX、FILL、EXP2SUB 各运行完整矩阵、逐行、逐列、标量四种 B 模式。每组 3 行，列数 1/7/8/9 与源行步长 0/129 全组合。逐组校验两路读和写回的地址、掩码和顺序，标量模式禁止读取 B |
| 205 | 2048 列 RSSQ 回流复位及重发，检查旧部分和不会进入新任务 |
| 206～269 | 长短流水线和归约交替，包含连续乘法。每条指令在上一条完成后下一拍发射，检查忙时禁止接收以及完成后恢复就绪 |

正式计数前，分三次中断首个双组 ADD，分别在入队后、首组读返回和末组拒写四拍后同步复位。检查复位后读写使能和 done 清零、无残留事务，并重新执行完整 ADD。已提交的写不要求回滚。

第 205 组先用全 2 的输入运行 RSSQ。在第 64 列确认第 0 路反馈值为 4.0，推进一拍后复位。随后以全 1 重新执行并检查唯一写回为 2048.0。此处固定使用上游快照内部信号，升级上游时需重新核对层次和时序。

stress 使用模拟读端口，每条命令独立装入输入。真实 TMEM 仲裁、写后可见性和 ACT 读回见 team 用例。
