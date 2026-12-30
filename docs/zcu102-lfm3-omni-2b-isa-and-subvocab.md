# LFM3-Omni-2B：旧 OpenTPU 语言主干与受限词表

本适配器只在仓库外层构建语言主干，不修改上游、RTL 或驱动。
`evidence: isa-pc` 表示 Python ISA 模拟器执行结果；本文不提供 FPGA 延迟、吞吐或功耗。

## 固定资产与目标

- 模型：本机 `D:/workspace/moe_lab/model_assets/LFM3-Omni-2B`。
- 本地资产 revision：`e3569193dfed56dedd2e514d2104d77391798ffa`。
- `model.safetensors` SHA256：
  `76c0ec2c3e27832fb19f886d5eb0afe37f03c5c32c4a796a7ce08cef119d2763`。
- 配置：`configs/zcu102-qwen3-fp4-board.json` 指向的
  `configs/zcu102-qwen3-d128.toml`，S=1、D=128、MCOLS=2、ACT_ROWS=2，
  DRAM=1,073,741,824 字节，IMEM=4,096 条 256-bit 指令。
- 本机编译配置 hash 实测为 `0xc91f5dd6`，与已验收旧板配置一致。
- KV 容量固定为 1,024。完整词表仅作为 PC 侧 LM Head 数值参照；额外 PC
  内存不属于板端可部署镜像，不放宽板端 1 GiB 限额。

## 算子实现

24 层按原始 `text_config.layer_types` 排列：13 层 7-tap 门控短卷积、
6 层全局 GQA、5 层窗口 256 的 GQA；不载入视觉、音频和深度解码器。
每个算子及 FFN 输出均执行对应的 Sandwich RMSNorm，再与残差相加。
注意力的 sigmoid 是每个 Q 头一个标量，不能套用每维门控。

全局 RoPE 使用 theta=1,000,000、0.5 部分频率：在完整 128 维
`rotate_half` 的 64 项频率中将后 32 项置零，不能改成旋转前 64 维。
滑窗 RoPE 使用 theta=10,000、完整频率；超过位置 255 后以显式块和
首块掩码排除窗口外 KV。缓存仍保留完整上下文，未静默裁掉前缀。

每组 4 个 Q 头分为两个 MCOLS=2 的查询子组；硬件配置保持不变。
外部 `Spec.check` 只放宽上游对组宽的静态限制，实际编译始终使用 MCOLS=2。
重复层单元与 FFN 分块使用 ISA LOOP，且不将全局和滑窗层混入同一个循环体。

## 镜像与指令容量

下表为实际布局和编译结果，非综合或实板数据。两档共享 INT8 子词表 LM Head；
FP4 档卷积/注意力/门控/FFN 均用 FP4；Mixed 档仅注意力和逐头门控用 INT8。
嵌入行由主机从原始共享嵌入表提供，完整嵌入表不常驻板端 DDR。

| 量化档 | 镜像字节 | MiB | DDR 上限 | 已检查最长静态程序 |
|---|---:|---:|---:|---:|
| fp4-subvocab | 803,243,008 | 766.032227 | 1,024 MiB | 2,824 / 4,096 |
| mixed-subvocab | 858,166,272 | 818.411133 | 1,024 MiB | 2,824 / 4,096 |

两档位置 `0/6/15/16/255/256/1023` 的静态指令数分别为
`1462/1547/1552/1552/1768/2104/2824`。
动态指令数必须读取 ISA 实际执行的 `icount`，不能把静态数当作动态数。

## 子词表与逻辑读流量

输入清单：
`output/lfm3-gpu-ppa-20261221T083340712947Z/subvocab-candidates.json` 的
`complete_gbnf.token_ids`，共 385 个 ID，包含 EOS；补零到 512 行。
按清单顺序映射回原词表，补零行不可参加约束采样。
240 个已观察输出的 65-token 集合不足以证明全部合法输出覆盖，因此未使用它裁剪。

以下为打包矩阵的逻辑字节核算，不是板端 `DRAM_RD`。包含各 FFN 分块重复读取的
scale；不包含 KV、norm、总线补齐或控制器开销。执行轨迹另记录实际执行 MM 的
逻辑读取量；两种口径均不能替代真实 DDR 带宽。

| 档位 | 主干矩阵字节/step | 完整 LM Head 字节 | 512 行 Head 字节 | Head 节省字节 |
|---|---:|---:|---:|---:|
| FP4 | 787,140,992 | 264,704,000 | 1,058,816 | 263,645,184 |
| Mixed | 842,055,104 | 264,704,000 | 1,058,816 | 263,645,184 |

LM Head 矩阵从 252.441406 MiB 降为 1.009766 MiB。
等价性只比较同一量化权重、同一隐藏向量上 385 个对应行的原始 FP32 二进制；
它不表示 FP4/Mixed 与原始 BF16 模型无量化损失，也不支持开放域生成。

官方冒烟的 `597`（The）和 `5205`（ capital）均不在冻结的 385 个 E7 ID 中。
因此该冒烟用同一量化主干后的完整词表 ISA Head 做真实 greedy argmax；
512 行 Head 同时用于受限行逐位核对，不能宣称它生成了这两个开放域 token。
没有把这两个 ID 偷加到补零行，也没有强行返回预期 token。

## ISA 实测结果与证据

真实镜像与封存程序目录：
`output/lfm3-opentpu-20261221T090932761887Z/`。

完整运行：`isa-1797845431853519400/report.json`，`passed: true`，退出码 0。
原生 chat template 的 16 个输入 token 为：

```text
124894,124899,5922,207,17366,1502,302,3980,39,124900,207,124899,63514,207,124901,124902
```

两档均以完整 Head 的真实 argmax 得到 `597 / 5205`，随后从清零的卷积/KV
状态重放 17 个消费位置（16 个提示 token 加第一个生成 token），逐位置 logits
和完整卷积/KV SHA256 一致。每档累计 51 次 Head 比较，均在全部 385 个对应行上
0-bit diff；其中含重复的 reset 校验，不能视为 51 个独立题目。

| ISA 项目 | FP4 子词表 | Mixed 子词表 |
|---|---|---|
| 官方短提示输出 ID | 597 / 5205 | 597 / 5205 |
| 完整 Head 对应 385 行逐位比较 | 全部通过 | 全部通过 |
| 17 位置 reset logits / 状态重放 | 全部通过 | 全部通过 |
| TB-001 原始 B-neutral 前缀 | 438 / 438 位置 | 438 / 438 位置 |
| 位置 15 静态 / 动态指令数 | 1,552 / 6,648 | 1,552 / 6,648 |
| TB 位置 437 静态 / 动态指令数 | 2,280 / 9,232 | 2,280 / 9,232 |

动态指令数包含 LOOP 重复执行，超过 4,096 不表示 IMEM 越界。
位置 255 / 256 的动态指令数实测分别为 7,432 / 8,696，完整前缀实际执行了滑窗
淘汰分支。位置 437 的 ISA MM 逻辑读取拆分为：FP4 主干 787,140,992 B、
Mixed 主干 842,055,104 B、两档子词表 Head 各 1,058,816 B、KV MM 各
9,523,776 B；这不包含 LD/QST 与控制器事务开销。

最终卷积/KV 状态 SHA256（包含所有缓存区及未用尾部）：

| 状态 | FP4 | Mixed |
|---|---|---|
| 官方 17 位置 reset | `dd2248d139d85419a0531438844e75116c9fef2a93042c479609ef0456cb6831` | `b894b09ba0751bab5b64f4524461e0dc514b6379e281205fcdb9c36077fa28d1` |
| TB-001 位置 437 | `82651c3157cf8426e0dd781c1215a4a9a8430c2bbede92718e743ae242ef1edf` | `1d3be6ec45c2f443a4099a319fc2c433d60ffcc2189e5c2ab95cd8556fc1d8f5` |

两种精度的状态不要求相互一致。TB 最后位置未加语法掩码的完整词表 argmax
分别为 13042（FP4）与 125019（Mixed）；这显示量化差异，不是工具任务准确率。
本次未宣称完成 TB-240 自主受限生成或准确率评测。

串行与分行线程执行的真实权重交叉检查：
`serial-threaded-1797845332616880100/report.json`，位置 0 的 logits 与完整状态
SHA256 一致。分行模式只将无跨行归约的 MM 输出行分配到线程，每行仍调用原始
ISA `_mm`；RMAX、ASCALE、分组及 split MM 保持串行。线程耗时是 CPU 仿真耗时，
不具有硬件性能含义。

TB 前缀中间位置保存隐藏状态及卷积/KV SHA256，最后位置再比较完整/裁剪 LM Head；
这是一条供真板核对的数值参考轨迹，不是 TB-240 准确率评测。

最终封存报告：`acceptance-1797915348769753300/report.json`，退出码 0。
重新编译核对全部程序，重新从真实嵌入、双 RoPE 与窗口掩码构造输入，核验全部
输出摘要，共封存 2,928 个轨迹产物的 SHA256。权重、分词器及 E7 清单均通过来源核对。

离线载荷：`payload-1797915381641515600/`，2,839 个文件核验通过；
验证记录为 `payload-1797915381641515600-verification.json`。
载荷未上传，板端入口与功耗钩子尚未实板验证。

最终离线回归：
`output/lfm3-opentpu-validation-20261222T0456580876878Z/report.json`，
51 项 pytest、3 项内置自检、pycodestyle（120 列）均退出码 0。
Git 审计确认工作分支为 `wip/local-granite-and-agent`，已有受跟踪文件零差异。
另以 safetensors 元数据独立核对全部 286 个语言主干张量形状，退出码 0，记录为
`output/lfm3-opentpu-shape-audit-20261222T045943494746Z/report.json`；该检查未加载视觉/音频张量。

## 复现与后续上板

在仓库根目录执行，无下载、无安装：

```powershell
.\.venv\Scripts\python.exe -B boards/zcu102/lfm3_opentpu_baseline.py --self-test
.\.venv\Scripts\python.exe -B -m pytest tests/test_lfm3_opentpu_baseline.py
.\.venv\Scripts\python.exe -B -m pycodestyle --max-line-length=120 boards/zcu102/lfm3_opentpu_baseline.py tests/test_lfm3_opentpu_baseline.py
.\.venv\Scripts\python.exe -B boards/zcu102/lfm3_opentpu_baseline.py --prepare
.\.venv\Scripts\python.exe -B boards/zcu102/lfm3_opentpu_baseline.py --isa-check output/lfm3-opentpu-20261221T090932761887Z --representative
.\.venv\Scripts\python.exe -B boards/zcu102/lfm3_opentpu_baseline.py --acceptance output/lfm3-opentpu-20261221T090932761887Z/isa-1797845431853519400/report.json
```

重新 `--prepare` 会创建新目录，后续命令应替换为它实际输出的路径；以上固定路径
指向本次证据，不覆盖历史产物。旧的中断、未完成报告保留 `passed: false`。

完整 ISA 成功后，PC 侧准备并上传封存载荷：

```powershell
.\.venv\Scripts\python.exe -B boards/zcu102/lfm3_opentpu_baseline.py --stage output/lfm3-opentpu-20261221T090932761887Z
```

`--stage` 只有在完整 ISA 与输入/程序产物审计通过后才允许执行，并打印该次上传
对应的完整 root 命令。若要手动上传已核验的现成载荷，可在下一步使用：

```powershell
ssh -o BatchMode=yes ubuntu@192.168.2.99 "mkdir -p /home/ubuntu/opentpu-lfm3"
scp -r output/lfm3-opentpu-20261221T090932761887Z/payload-1797915381641515600 ubuntu@192.168.2.99:/home/ubuntu/opentpu-lfm3/
```

随后在用户自己的板端终端执行：

```sh
sudo python3 -B /home/ubuntu/opentpu-lfm3/payload-1797915381641515600/lfm3_opentpu_baseline.py --board /home/ubuntu/opentpu-lfm3/payload-1797915381641515600
```

手动上传不生成自动回收所需的 staging 记录；如需 `--collect`，使用前述自动
`--stage` 路线，并执行其打印的板端命令。

该命令输出含精确远端目录的 `sudo python3 -B ... --board ...` 命令，用户在自己的
板端终端执行；本次不连接或运行板卡。只有显式追加 `--load-hardware` 才允许
按既有流程加载已验收位流/驱动，绝不替换当前已加载的其他所有者或编译硬件。
板端依次执行停机排空、镜像 SHA 回读、128B 对齐程序装载、输入写入、LOAD、
RUN、HALTED/WR_IDLE、原始输出和完整状态哈希核对。
可选 `power_monitor.py` 保留传感器映射，采样所有可用轨、仅汇总 PL 核心三轨，
返回真实读数或 `null` 与缺失原因；采样窗口包含装载和回读，
不是独立 decode 稳态能效窗口。

```powershell
.\.venv\Scripts\python.exe -B boards/zcu102/lfm3_opentpu_baseline.py --collect output/lfm3-opentpu-20261221T090932761887Z
```

所有输出与镜像留在被忽略的 `output/` 下；不修改 `third_party/opentpu/` 或已有 RTL。

## ZCU102 真板实测结果（944 步逐比特验证 + 12 题 `TB-240 B-neutral` 对照）

在已验收旧版 100 MHz 双 HP OpenTPU 位流（`BUILD_ID=0xB183D201`、`CFG_HASH=0xC91F5DD6`；Vivado 布局布线资源：LUT `105,758` [`38.59%`]、FF `87,590` [`15.98%`]、BRAM `540.5` [`59.27%`]、DSP `447` [`17.74%`]、URAM `0`，WNS `+1.846 ns`）上完成两轮真板实测：

1. **944 步真板逐比特验证**（`output/lfm3-opentpu-20261221T090932761887Z/collected-1797917821041676500/run-1662750351377255095/report.json`，`passed=true`、`boot_id=0691e733-4634-45a6-9a51-7a971a89b4dc`）：
   - `fp4-subvocab`（`766.03 MiB`）与 `mixed-subvocab`（`818.41 MiB`）两档合计 **944 步**（每档含官方短提示 17 步、清零重放 17 步及 `TB-001` 438 步完整滑窗前缀）与 ISA 仿真全部 `0-bit diff`，实测有效 DDR 读带宽 `1.77–1.79 GB/s`。
2. **12 题 `TB-240 B-neutral` 真板 vs RTX 4060 同口径对照**（`boards/zcu102/lfm3_board_eval12.py`，冻结 commit `5df138d`，统一 E7 GBNF 受限解码，报告 `output/lfm3-board-eval12-20261222T062015727982Z/comparison-20261222T083856971136Z/summary.md`）：

| 配置 | warm TTFT (ms) | host (ms/step) | decode (tok/s) | 显存 / DDR (MiB) | 功耗 / 能耗 | 12 题意图匹配 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **RTX 4060 / BF16** | **`84.44`** | `32.51` | **`30.763`** | `3,343.57` (进程峰值) | `54.13 W` / `1.746 J/tok` *(独立窗口)* | **`10/12`** |
| ZCU102 / `fp4-subvocab` | **`25,328.44`** | **`451.02`** | **`2.217`** | **`766.03`** (DDR 镜像) | `1.376 W` *(PL 核心三轨)* | `9/12` |
| ZCU102 / `mixed-subvocab` | `27,078.47` | `480.17` | `2.083` | `818.41` (DDR 镜像) | `1.370 W` *(PL 核心三轨)* | **`10/12`** |

- ZCU102 `warm TTFT` 为恢复 388-token 共享前缀缓存（`46.3 ms`）后逐 token 执行 suffix 至首词产出的实测墙钟耗时；PL 功耗为推理窗口内 `VCCINT + VCCBRAM + VCCAUX` 时间加权均值（其余 15 路 INA226 已逐轨记录，不含 12 V 整板入口）。
- `mixed-subvocab` 在 12 题上取得 `10/12` 追平 RTX 4060 BF16（修复了 `fp4-subvocab` 在 `TB-021` 低电量题的误派单），且 DDR 镜像不到 GPU 进程峰值显存的 1/4。

## 向 HSA-Omni-ACC-v1（Profile B-v2）园区演示的衔接（2026-12-29）

本文记录的 100 MHz 旧 OpenTPU（`MCOLS=2, R=1`）真板数据是 **HSA-Omni-ACC-v1 园区演示的官方性能基线**（`warm TTFT 27.08 s`、`2.083 tok/s`）。依据 [园区演示四端对齐 Spec](HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md) 与 [configs/hsa-omni-b-campus.json](../configs/hsa-omni-b-campus.json)，后续迁往 HSA Profile B-v2（`MCOLS=4, TMEM=65536, IMEM=65536, 双 HP 280 MHz`）时的对齐项如下：

- 延续本文已验证的 1024 KV、256 滑窗淘汰、全局部分 RoPE 与 `model.safetensors` SHA-256（`76c0ec2c...`）锁定机制；
- 子词表打包同时支持本文的 **`subvocab_512`**（`complete_gbnf` 385 ID 补零至 512 行，1.01 MiB）与面向 `campus-sim` 紧凑预设的 **`selective_70`**（`carrier-source.gbnf` 70 ID，有效输出 280 B），均走现有 `MM → ST` 无需 `RLD`；
- 在 `MCOLS=4` 上叠加 **E3 `R=2/4` 多行 Prefill**、**E1 程序常驻**与 **双 HP 280 MHz**，目标将单次园区派单从当前 ~46 s 压至 ~8–10 s 级（以实板复测为准）。
