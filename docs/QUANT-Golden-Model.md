# 用 Python 生成 QUANT 的标准答案

配合[模块设计 Spec §2](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md#isa)阅读。模型按 Omni 的 D=128、MCOLS=4、16 行、每行最多 128 块配置。运行[参考模型](../tools/quant_golden.py)只需 Python 和 NumPy。[自动测试](../tests/test_quant_golden.py)另外使用 pytest 和仓库内的 OpenTPU ISA 模拟器。

## 第一次运行

在仓库根目录打开 PowerShell，执行以下命令。再次运行会覆盖所选目录下同名的四个输出文件。

```powershell
python -B tools/quant_golden.py
```

默认输入共 128 个数，每 32 个数相同。观察每组的第一个元素。

| 组号 | 输入 | 偏移 da | INT8 码 q | 近似还原 |
|---|---:|---:|---:|---:|
| 0 | 1 | 0 | 127 | 1 |
| 1 | −0.25 | 2 | −127 | −0.25 |
| 2 | 0.0625 | 4 | 127 | 0.0625 |
| 3 | 0 | 0 | 0 | 0 |

本行的 Sa 约为 0.007874015719。把第 2 组的码代入 `q × Sa × 2^(-da)`，得到 `127 × (1/127) × (1/16) = 0.0625`。换成普通浮点数，量化会产生舍入误差。模型用 `reconstruct()` 展示误差。验证硬件时直接比较整数码和尺度位模式。

打开 `output/quant-golden/asc64.mem`，第一行是 `000402003C010204`。从左到右拆开看。

```text
00     04     02     00     3C010204
da3    da2    da1    da0    Sa 的 FP32 位模式
```

## 导出给后续 RTL 仿真的文件

| 文件 | 每行含义 | 默认样例行数 |
|---|---|---:|
| input_fp32.mem | 一个输入的 32 位十六进制表示 | 128 |
| act_int8.mem | 一个预期码，负数按补码表示，例如 81 表示 −127 | 128 |
| asc64.mem | 一个块的 64 位尺度记录 | 1 |
| writes.csv | 一次有效的 8 路写请求，首行为列名 | 16 次写入 |

前三个文本文件可分别用 SystemVerilog 的 `$readmemh` 载入 32、8、64 位数组。输出只含本次指令涉及的块，按行号、块号升序排列。起始块由 `--ab` 指定，默认 0。若启用 `--dup`，两份输出 mem 还包含副本行。CSV 只列原始请求，副本由 ACT RAM 同拍写入。最低 8 位对应第 0 路，`asc_we=0` 时相应的尺度字段留空。CSV 没有插入空拍或停顿。

以下命令使用固定随机种子 2026 生成与精简版 PC 12 同形状的一行 2048 项合成数据。轨迹只有地址和长度，未提供该行的实际浮点值。

```powershell
python -B tools/quant_golden.py --pc12 --out output/quant-golden/pc12
```

应得到 2048 个码、16 条尺度记录、256 次有效写入。需要换成自己的数据时使用 `--input my_input.npy`，输入为一维或二维实数数组，每行长度是 128 的正整数倍。使用 `--row-mode` 可关闭组偏移。

原版 W8 PC12 还会同时写一份副本。按[交接记录](QUANT-handoff.md#pc12)运行带权重的局部回放后，可对照 `output/pc12/p16/golden/` 中的预期结果和上一级的硬件记录。每行 2048 个码分 256 次写，RAM 同时存入两行，所以读回会看到 4096 个码和 32 条尺度。只比较第一个块时，`readback.csv` 的 `data` 从右向左每两位对应 `act_int8.mem` 中的一行。

## 在 Python 中调用

```python
import numpy as np
from tools.quant_golden import qact, qst

x = np.repeat([1, -0.25, 0.0625, 0], 32).astype(np.float32)
a = qact(x, ab=16)
print(a.q[0, ::32], a.sa, a.da)
for row, block, codes, record in a.blocks():
    print(row, block, codes[:8], f"{record:016X}")

dram = np.full(32768, 0xA5, dtype=np.uint8)
qst(x, dram, dst=0, sdst=16384, drs=1, es=128)
print(dram[:512])  # 前四个码分别写在字节 0、128、256、384，间隙保留 A5
```

- `qact` 的 `rscale` 和 `cscale` 可传入一维行因子和列因子，分别包含行数和列数个元素。计算顺序是先行后列。输入直接传有效元素，若 TMEM 行间有填充，先切片取出有效列。每个子块 32 项。
- `qst` 默认使用 ROW，输出写入传入的 DDR 数组。地址为 `dst + 行号 × drs + 元素号 × es`。K 连续存放时可用 `drs=128, es=1`。示例展示 V 的转置步长。每行尺度写入 `sdst + 4 × 行号`。普通非 ROW 模式每 128 项算一个偏移，偏移跟在每行 4 B 尺度后，并补零至 4 B 对齐。

## 复核结果

```powershell
python -B -m pytest -q -p no:cacheprovider --rootdir=tests tests/test_quant_golden.py
```

模型独立实现量化和布局。对照测试让原版模拟器执行 LD、QACT 或 QST，逐字节核对码、偏移、尺度和 DDR 内容。另有一个 W8 单位权重尺度的 MM 用例，选取四组的首元素来核对读取结果。该用例只检查特定输入的消费路径。

测试同时回放 B 版 XSim 的 26 组命令和输入，逐条比对完整 ACT 码、尺度、偏移和 DDR 镜像。覆盖带符号零、非规格化数、规范 NaN 和正负无穷。任意 NaN 载荷尚未逐一验证。QST 的 `half=True` 仅允许在 ROW 模式下使用，峰值取整行，仅写前半行码。模型不实现 QONCE、LDA、SPLIT、HL、分组写入和逐周期握手。时序与背压见[交接记录](QUANT-handoff.md)。
