# MXU 参考模型和数值向量

所有命令从本工作树根目录执行。Python 3.11、NumPy，无需安装 OpenTPU。R0、R1 和 R3 都可使用同一小样。`model/mxu_golden.py` 不依赖 ISA 模拟器，按 W8 的 32 项组累加、48 位有符号范围、FP32 RNE 和带符号 FTZ 工作，每次乘加分开舍入。`generate_vectors.py` 对同一输入执行固定版 Slice.step，比较整个 TMEM（含未写区域）和独立参考。该比较不提供硬件周期证据。

## 不依赖模型文件的复查

```powershell
python -B tests/mxu/vectors/generate_vectors.py --random 1000
$data='E:/LocalGitCode/HSA-MoE-ACC/web/LFM3-Omni-2B-Visual/public/data'
python -B tests/mxu/vectors/profile_mm.py $data --json output/mxu/traffic.json
```

固定种子 1225。首条命令重建三个小型 ASCII fixture，分别测非零 k0 和 ACC+RMAX、UNIT+ACC+ASCALE、RSC+RMAX。随机覆盖 M=1/2/4/5/16、KB=1..16、N=1..17、不同 ors/ab/k0，限 ISA 允许的组合。2026-12-25 实测 1,003 组合成向量通过。

第二条命令需要另备旧工作树的四份可视化数据。按动态 PC 还原静态形状、源/目的、flags 和步长，记录第一次出现的地址。MAC 包含尾部填充。逻辑读量未计 FIFO 命中、回压及总线对齐。

| 场景 | 全部静态/动态 | MM 静态/动态 | MM 逻辑 DDR 读取 B | MAC |
|---|---:|---:|---:|---:|
| p0-reduced | 3807/5463 | 490/922 | 1482544240 | 1469175808 |
| p15-reduced | 4079/5735 | 506/938 | 1747335360 | 1731657728 |
| p16-reduced | 4079/5735 | 506/938 | 1747341168 | 1731680256 |
| p16-fp4 | 4079/5735 | 506/938 | 1048743792 | 1731680256 |

p16 精简 W8 用 634 条 flags=00、216 条 02、44 条 84、44 条 0b。混合 FP4 另有 60 和 62，仅作为控制回放对照。M=4 的 QK 和 PV 是头分组。以上轨迹均不能作为 B 版 32K 编译通过的证据。

## 真实样本再生成

WSL OpenTPU-Ubuntu 在本工作树下执行。需要已有适配、24 层真实权重、对应历史记录和可视化数据。只向 Git 已忽略的 output 写入真实向量，保持生成文件在本机。

```bash
export OMP_NUM_THREADS=3 OPENBLAS_NUM_THREADS=1 HF_HUB_OFFLINE=1
/opt/opentpu/venv/bin/python -B -u tests/mxu/vectors/extract_lfm3_vectors.py \
  --adapter '/mnt/e/NJU课题组/D-Smart/MoE_FPGA/_spec_work/lfm3_omni_isa' \
  --model /mnt/f/OpenTPU/models/LFM3-Omni-2B \
  --data /mnt/e/LocalGitCode/HSA-MoE-ACC/web/LFM3-Omni-2B-Visual/public/data \
  --output output/mxu/capture
/opt/opentpu/venv/bin/python -B tests/mxu/vectors/generate_vectors.py --capture output/mxu/capture --output output/mxu/real
```

实测主权重 SHA-256 为 `76c0ec2c3e27832fb19f886d5eb0afe37f03c5c32c4a796a7ce08cef119d2763`，ModelScope 根权重 revision `e3569193dfed56dedd2e514d2104d77391798ffa`。OpenTPU 基线 `d84db55712aba0d40811d7762cb052f05d55b7e5`。精简 W8 64K 从 p0 到 p16，逐位置编译程序和最后两步 logits 的 SHA-256 均与历史记录一致。提取 p16 每类首次出现的矩阵，元数据见输出目录 origin.json。共 12 类，涵盖 inProj、outProj、gate、up、down、kProj、vProj、gateProj、qProj、qk、pv、lmHead。独立模型、局部 ISA 和完整 ISA 的前 5 个输出列逐位一致。保留 M、K 和输入，重映射输出地址、ors 和 N。RMAX 由裁剪后的列重算，不能视为原完整行最大值。首条 down 不含 ACC，ACC 另由合成向量覆盖。

## 测试台文件格式

每行一个十六进制数，数据低 lane 在低位。DDR 用字节，TMEM 用 32 位字。基址由测试台分配。先读 9 行 M、N、KB、k0、ab、flags、ors、rs、srs。随后按行优先读以下各段，各段没有空行。

| 内容 | 行数 | 每行位宽 |
|---|---:|---:|
| ACT 码 | M×KB | 1024 |
| ACT 尺度，低 32 位 Sa | M×KB | 64 |
| 权重码 | N×KB | 1024 |
| 权重尺度，流末补零 | ceil(N×srs/32) | 256 |
| old、alpha、输出 Y、行最大值 | M×N、M、M×N、M | 32 |

未用的 old/alpha 仍占位置。UNIT 的 srs=0。测试台应按标志判定读取行为，不能因数据段存在而增加 TMEM 事务。

## R0、R1 与 R3 同输入 RTL 比较

在 Linux/WSL 仓库根目录执行，需 Verilator 5.020、C++ 编译器与 Python 3。省略 `--real` 时仅使用仓库中的 3 组合成向量。可单独指定 `--dut r0`、`--dut r1` 或 `--dut r3`。

```bash
python3 -B tests/mxu/reference/run_r0.py --real output/mxu/real
```

2026-12-25，三套实现各测 15 条独立 W8 MM。以同一组向量和 `tb_hsa_mxu.sv +clean` 检查 TMEM 写回地址、逐位数据、未完成事务与 done。发射 start 后下一拍 go，ACT、TMEM 和 A/B 端口均按一拍响应，不插入随机回压。计数包含 start 和 done 所在拍。周期数仅适用于这个模型化存储和裁剪宽度。实际时钟、整层性能和板端带宽需另测。

| 样本 | M×N×K | R0 上游 | R1 基础 | R3 跨 K 重叠 |
|---|---:|---:|---:|---:|
| gate 等 9 类 | 1×5×2048 | 139 | 1539 | 1014 |
| down 首块 | 1×5×768 | 79 | 639 | 464 |
| qk | 4×5×128 | 58 | 418 | 418 |
| pv | 4×5×128 | 62 | 462 | 462 |

R0 直接例化上游 `otpu_mxu`，沿用 B 的 D、MCOLS、ACT_ROWS、LANES 和 FIFO_DEPTH，选 WG=1、TQ=1、generic 技术库。测试台在副本里将单端口 bank 检查改成所有有效读 lane 的掩码并集，逐项核对地址。R0 没有 HSA 命令错误端口，故仅比较合法请求，不套用 HSA 专用断言。R1、R3 分别选 HSA 的 VARIANT=1 和 2。

Verilator 5.020 无法直接解析上游局部变量 `mk` 与同名包函数，以及断言里对函数返回值的直接索引。脚本在 `output/mxu/r0_compare` 的副本中将局部变量改名并用等宽连线接出返回值。上游文件不动。R0 的 38 项 WIDTHEXPAND 和 4 项 WIDTHTRUNC 保留在日志里，后者涉及排空及行最大值处理时的数组索引。脚本仅对上游包及核的这两类告警放行。检查控制台和 `output/mxu/r0_compare/summary_all.csv`，通过时应有 45 条数据。A、B 为读请求次数，不直接等于实际 DDR 流量。
