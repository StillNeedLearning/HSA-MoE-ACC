# LFM3‑Omni‑2B 在 OpenTPU 上的算子映射与专用加速器优化分析

适用配置为 ZCU102、单用户、batch=1、128 个位置。下文将固定提交的 ISA 结果、历史 Qwen 板测及拟验证方案分别注明。首期接口见[架构 Spec](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec.md)，跨文档问题及实验设计见[联合评审](LFM3-Omni-2B_ZCU102架构与优化方案评审.md)。

## 1. 结论与验证顺序

基于同一份真实权重的 INT8 ISA 运行，每个产生 logits 的 token 请求读取约 **1.747 GB 的矩阵权重码和尺度**。其中 FFN 的 INT8 权重码约 **1.132 GB/token**。对 FP4 混合精度指令复算，矩阵权重读取约 **1.048 GB/token**，但有效尺度字段从 18.11 MB 增至 52.47 MB。对整网先量程序装载和输出；在 PL 内优先验证现有 PS DDR 的权重供数，再比较其它存储或专用计算方案。这里的 GB、MB 使用十进制，KiB、MiB 使用二进制。

| 优先级 | 最值得验证的方案 | 首个实验的判定依据 |
|---|---|---|
| E1 | **先测网页关键路径** | 固定 INT8、16 个输入和相同的输出轨迹，分开测全词表／设备贪心、逐步上传／板端 DDR 程序缓存。记录 IMEM 装载与浏览器首个文本事件；通过后仍保留全量参考。 |
| E2 | **Decode 混合精度与确定性权重预取** | 已用真实权重运行 FP4 主干、INT8 词表与注意力门控，镜像由 1.753 GB 降至 1.057 GB。先在现有 PS DDR 双 HP 上校准码／尺度 FIFO 与等待，再评估第二物理 DDR 的收益。 |
| E3 | **保持 ISA 的编译调度与多 token Prefill** | 两行历史 LD 提前发射已有真实权重 ISA 对照。先测它是否把卷积等待移出关键路径，再验证 R=2、4 跨 token 共用同一权重流。串行 16 token Prefill 的矩阵逻辑读量约 23.97 GB。 |
| 条件候选 | **复用 VSIG／FSUM，再做非线性融合** | 短上下文优先试 SwiGLU 到 QUANT 的转发。较长的注意力块先测现有 FSUM 和指数流水配置。只有注意力仍限制整网，才做块级 Softmax 指令。 |

E1 的已有真实权重样例中，设备写出 4 B 的词号，与主机对 512,000 B 完整词表取 argmax 的结果相同。两条路径都必须读取 LM Head 权重。七抽头短卷积状态指令、专用 Softmax 和 DSP 打包保留为条件候选。调度和现有硬件能力验证后，用整层停顿来源确定投入顺序。

## 2. 基线与部署边界

- OpenTPU 本地 Git 基线为 `d84db55712aba0d40811d7762cb052f05d55b7e5`。模型适配见 [isa_text.py](_spec_work/lfm3_omni_isa/isa_text.py)，网页入口见 [omni_web.py](_spec_work/lfm3_omni_isa/omni_web.py)。实验通过 WSL 中 `/opt/opentpu/OpenTPU` 运行。Windows 仓库与 WSL 中的 `compiler.py`、`isa.py`、`isasim.py`、`llm/lfm2.py` 和 `llm/qwen3.py` 的 SHA‑256 一致。
- 主权重使用 LiquidAI ModelScope 文件版本 `e3569193dfed56dedd2e514d2104d77391798ffa`，4,333,941,640 B，下载时 SHA‑256 为 `76c0ec2c3e27832fb19f886d5eb0afe37f03c5c32c4a796a7ce08cef119d2763`。音频 codec 主文件的目录清单版本为 `1ce7ffbfecae5f20543b28d4f26540cd6aedc24e`。实验沿用此前核验的本地快照。[LiquidAI 模型仓库](https://modelscope.cn/models/LiquidAI/LFM3-Omni-2B)
- **语言主干是稠密模型**。宽度 H=2048，SwiGLU 中间宽度 F=7680，词表 128,000，嵌入与词表投影共享权重。24 层含 13 层七抽头门控短卷积、5 层窗口 256 的滑窗注意力、6 层全注意力。注意力使用 16 个 Q 头、4 个 KV 头、每头 128 维及每 Q 头一个 Sigmoid 门控。滑窗层用全旋转且基数 10,000，全注意力用部分旋转且基数 1,000,000。模型报告列出的 Omni 上下文、配置字段的理论位置上限和本次适配的 128 token 容量是三个独立口径。[LFM3 技术报告 §3、§10](https://arxiv.org/html/2612.00514v1)
- ISA 配置是单 slice，`D=128`、`MCOLS=4`、`ACT_ROWS=16`、`ACT_BLOCKS=128`、`TMEM_WORDS=65536`、`IMEM_WORDS=131072`、`DRAM_BYTES=2 GiB`、`LANES=8`、`WG=1`。基线 `OUTER` 开启，`PAIR/DSTEP/STREAM/SEQ_WC/FSUM/VSIG/VMAC/QONCE` 关闭。仿真器配置的 IMEM、内存容量和可选能力应在 FPGA 选型时独立核对。[board_config](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/isasim.py#L156)
- **主机和加速器分界**。主机做 tokenizer、词嵌入或媒体编码、位置相位准备与默认贪心选择。ISA 执行 24 层和 LM Head。网页的语音回复通过另一轮 CPU 原生 TTS 和 LiquidCodec 解码产生。已有图像和音频问答验证覆盖 CPU 投影后送入 ISA 的短输入。整套视觉、音频和原生语音生成的 FPGA 迁移属于独立阶段。[网页执行代码](_spec_work/lfm3_omni_isa/omni_web.py) · [官方模型卡](https://huggingface.co/LiquidAI/LFM3-Omni-2B)

### 2.1 ZCU102 的两套 DDR、现有接入和资源

| 存储与资源 | 物理规格或本地构建 | 可用范围与证据 |
| --- | --- | --- |
| PS DDR4 | 随板 4 GiB、64 位 SODIMM，DIMM 额定 2666 MT/s。DS925 表 3 对相应配置给出的 PS 控制器上限为 2133 MT/s，理论引脚带宽 17.06 GB/s | 历史工程核的逻辑 `[0,0x80000000)` 映到 PS 高窗口 `[0x800000000,0x880000000)`，逻辑 `[0x80000000,0xA0000000)` 映到 PS 低窗口 `[0x60000000,0x80000000)`，合计 2.5 GiB。`0xA0000000` 另在 PS HPM 地址域作为 AXI-Lite 控制入口。物理 4 GiB 中未分配给加速器的空间还受 PS 系统布局约束。历史上板沿用 PS DDR 初始化和训练，本次使用的数据率为规格上限。 |
| PS DDR 读写口 | 核约 112.1 MHz，两条 512 位异步 AXI 分别做 512→128 位转换，再经全寄存器切片进入 HP0/HP1，约 332.8 MHz | 原生地址按 64 B 条带拆到两路 HP，两路汇入同一 PS DDR 控制器。现有桥以 ARLEN=0、ARSIZE=6 发出单个原生 64 B 读，位宽转换后对应 4 个 128 位 HP beat。合并成更长 burst 需要单独修改和验证。两路接口理想读带宽合计 `2×16×332.8e6=10.6496 GB/s`，共同受控制器与访问模式约束。历史上板 AFI 每路读发射上限读回 16。 |
| PL DDR4 | Bank 64 的独立 DDR4 颗粒，容量 4 Gb，位宽 x16，即 512 MiB。DS925 的 -2、0.85 V 对应上限 2400 MT/s，x16 引脚理论 4.80 GB/s | 当前构建没有 PL DDR4 控制器或连到该 DDR 的通路，物理容量不能加入现有地址预算。接入需要 MIG、板级引脚和时序约束、独立 UI 时钟与 CDC、校准状态、BIST、访问地址段和独立装载路径。条件具备后 PL 可独立向 PS DDR、PL DDR 发起请求。 |
| 布线后资源 | LUT 106,524/274,080，FF 96,175/548,160，BRAM Tile 322/912，DSP 725/2,520 | 算术差额分别为 167,556、451,985、590 和 1,795。差额用于预估，不纳入时序承诺。基线 setup +0.329 ns、hold +0.010 ns，HP 最小脉宽余量按报告精度为 0.000 ns，周期检查余量 +0.002 ns。MIG、跨域 FIFO 及 bank 并发线网需要在目标布线重新签核。 |

同一历史 Qwen3.5‑4B 构建的 32 MiB `LD→TMEM` 为 3.550 GB/s，MXU 的 INT8／FP4 权重读取为 9.692／6.797 GB/s，含尺度等流量的总读为 9.808／7.281 GB/s。该版 Qwen 单用户短提示 Decode 的有效 DDR 读为 6.156 GB/s，实板 FPGA 部分 2.352 token/s。将这些量用于选微基准和校准带宽假设。LFM3 尚需单独构建与测量。历史 Shell 的 `IMEM_WORDS=32768` 为 4,096 条 256 位指令，本机 ISA 统计用 131,072 个 32 位字。位置 15 基线已约 4,079 条静态指令，评审时先验收目标配置的编译容量和运行表布局。 [ZCU102 UG1182](https://docs.amd.com/api/khub/documents/rt6tROKcAceWoROXFPMY5w/content) · [DS925 PS 性能](https://docs.amd.com/r/en-US/ds925-zynq-ultrascale-plus/Processor-System-PS-Performance-Characteristics) · [DS925 PL 性能](https://docs.amd.com/r/en-US/ds925-zynq-ultrascale-plus/Programmable-Logic-PL-Performance-Characteristics) · [DDR4 IP PG150](https://docs.amd.com/r/en-US/pg150-ultrascale-memory-ip) · [历史构建 Tcl](_spec_work/zcu102_eval/max_hp_4b/build_max_hp.tcl) · [地址解码](_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_native_axi.v) · [Shell 参数](_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_shell.v) · [资源](_spec_work/zcu102_eval/max_hp_4b/utilization.rpt) · [时序](_spec_work/zcu102_eval/max_hp_4b/timing.rpt) · [脉宽](_spec_work/zcu102_eval/max_hp_4b/pulse_width.rpt) · [历史板测](_spec_work/zcu102_eval/max_hp_4b/README.md)

首期用 280 MHz HP 对照。两路合计上限 8.96 GB/s，历史构建布线后 106,064 LUT、94,529 FF、322 BRAM Tile、725 DSP，setup/hold/脉宽余量 +0.456/+0.010/+0.284 ns。上表 332.8 MHz 档另有寄存器切片。相同 Qwen 微基准中，升档仅使 FP4 权重码读取从 6.781 变为 6.797 GB/s。开发 LFM3 时固定一个构建，计量码、尺度、消费断流和能量，再决定是否改时钟。[280 MHz 布线](_spec_work/zcu102_eval/wide_hp_4b/timing.rpt) · [双档板测](_spec_work/zcu102_eval/max_hp_4b/README.md)

## 3. 从模型算子到执行单元

| 算子或子图 | 张量与现有指令映射 | 执行位置和主要开销 |
|---|---|---|
| 输入与嵌入 | 主机查词表，或把媒体占位替换成 2048 维 FP32 向量。每步写入 8192 B 嵌入和两套 sin/cos 半向量，共 1024 B 相位数据。随后 `LD` | 主机 → DDR → TMEM。图像和音频投影由 CPU 执行。 |
| Sandwich RMSNorm 与残差 | 两个分支分别执行 `x += norm(mixer(norm(x)))` 与 `x += norm(ffn(norm(x)))`，各有独立 γ。用 `VOP RSSQ → MUL/ADD → RSQRT → 广播乘`，有些位置的 γ 和行缩放已折入 `QACT`。 | VPU 归约及广播，QUANT 将激活写入 ACT RAM，γ 从 DDR 进入 TMEM。不能把分支末的归一化移到 residual add 后。 |
| 门控短卷积 | 一次 `MM` 得到 `B,C,X`，总输出宽 6144。计算 `z=B×X`，读最近 6 行，按当前到历史顺序逐 tap 乘加，乘 C，再 `QACT→MM` 输出 2048。 | MXU 做两次投影。VPU 做逐通道运算。13 层的状态和 tap 系数在 DDR，循环状态写入目前最多两份。 |
| GQA 投影、RoPE 与门控 | 每层的 Q/K/V 和门控投影共享一次输入归一化和 `QACT`。Q/K 做每头 RMSNorm 与 rotate-half。Q 16×128，K/V 各 4×128，门控输出 16 个标量。 | MXU、VPU、QUANT 与 TMEM。部分 RoPE 可跳过恒等子段，需要保留正确的半向量配对 `i ↔ i+64`。 |
| KV 与在线注意力 | K 以 token 为主、V 按维度转置存放。追加由 `QST` 实现。分块读 K 和 V，`MM` 计算 QK 和概率乘 V，VPU 保持在线 max、分母及累加状态，最后按头归一化并乘 sigmoid gate。 | DDR ↔ MXU 与 QUANT，VPU 在 TMEM 维护中间状态。V 的步进写入可能带来比逻辑写入量更高的 AXI 代价。现有短上下文按因果注意力执行，超过 256 的滑窗淘汰需开发。 |
| SwiGLU | `QACT→MM gate/up→SILU→MUL→QACT→MM down/ACC`。两个上投影共享已量化输入，FFN 宽度 7680 按块执行。 | MXU 读三份矩阵，TMEM 放分块中间量，VPU 做激活与逐元素乘，已有分块和硬件 LOOP。 |
| LM Head 与选词 | 最后 RMSNorm 后，`QACT` 加 16 个词表分块 `MM`，原适配写出 128,000 个 FP32 logits。主机执行 argmax。 | 最大 250 MiB 的 INT8 词表权重码步读量，输出 512,000 B。已有 Greedy sink 可在设备端归约成单个索引。 |

源码入口：[适配模型层和权重](_spec_work/lfm3_omni_isa/isa_text.py) · [VPU 算子库](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/lib.py) · [SwiGLU 分块](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/mlp.py#L40) · [KV 写入](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/language.py#L483) · [在线注意力](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/attention.py#L299) · [PL 顶层](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/top/otpu_slice.sv)

**代表性指令链**。位置 15 的首层短卷积程序，PC 6–13 执行 `RSSQ/MUL/ADD/RSQRT/MUL/MUL → QACT → MM(1×2048, 6144×2048)`。PC 14–38 中先保存 `B×X`，依次执行历史 `LD/MUL/ADD`，乘 C 后启动输出投影。PC 48–52 观察到后续 FFN 的 RMSNorm 缩放进入带行缩放和列缩放的 `QACT`。注意力路径按一个 KV 头的查询组展开，代表链为 `QACT → MM(Q/K/V 和门控) → VOP(QK RMSNorm/rotate-half) → QST(K、Vᵀ) → QACT(Q) → MM(QK) → VOP(EXP2SUB/RSUM) → QACT(P) → MM(PV) → VOP(归一化/门控)`。实际程序跨多个头交错发射，链中列的是数据依赖。[编译采样记录](_spec_work/lfm3_omni_isa/profile_isa_variants.log)

第一层注意力的实编译片段中，PC 236 是 16 行门控投影，PC 254/255 是第一组 K/V 的量化写，PC 311 是带行最大值的 `MM(4×128, 16×128)`，PC 320 是 `EXP2SUB(4×16)`，PC 325 是带累加缩放的 `MM(4×128, 128×128)`。这里 4 是同一 KV 头对应的 Q 头数，16 是当前位置的有效历史长度，后者的 128 是量化矩阵内维填充。矩阵形状和 QST 的物理 AXI beat 仍需用 RTL 波形核对。[注意力指令记录](_spec_work/lfm3_omni_isa/profile_isa_variants.log)

## 4. ISA 实验与开销

在 WSL CPU 上用官方模板输入 `Capital of France?`，16 个输入 token，执行完整 Prefill 和一个后续 Decode 步骤，输出首两段为 `The`、` capital`。运行中按模拟器实际到达的 PC 统计动态指令，硬件 LOOP 主体按真实功能模拟推进计数。TMEM 峰值取编译器分配器记录的同时占用字数。静态位置 127 只做编译。原始数据见 [逐步 JSON](_spec_work/lfm3_omni_isa/profile_isa.json)，采样器见 [profile_isa.py](_spec_work/lfm3_omni_isa/profile_isa.py)。

| 步骤 | 静态指令数 | 动态指令数 | VOP | MM | QACT / QST | LD / ST |
|---|---:|---:|---:|---:|---:|---:|
| Prefill 第 1 token，pos 0 | 3,807 | 5,463 | 3,441 | 922 | 400 / 88 | 198 / 26 |
| Prefill 中间，pos 7 | 4,041 | 5,697 | 3,597 | 922 | 400 / 88 | 276 / 26 |
| Prefill 最后一位，pos 15 | 4,079 | 5,735 | 3,601 | 938 | 401 / 88 | 277 / 42 |
| 下一步 Decode，pos 16 | 4,079 | 5,735 | 3,601 | 938 | 401 / 88 | 277 / 42 |

动态数量包含控制指令。位置 15 的 VOP 中有 1,628 次乘、628 次加、152 次平方和、152 次 RSQRT、251 次 EXP2、88 次 EXP2SUB 和 44 次 RSUM。分配器峰值为 **43,012 / 65,536 个字（约 168 / 256 KiB）**，多行方案还需要验证碎片、额外临时张量及 ACT RAM 压力。运行权重准备约 21.1 秒，Prefill 的 ISA 执行约 58.3 秒，后续一步 ISA 执行约 3.55 秒。这些是带统计钩子的 CPU 时间。

| pos 15 的逻辑流量 | 读写 B | 来源 |
|---|---:|---|
| 主干矩阵权重码 | 1,466,269,696 读 | 动态 MM，剔除 KV 使用的矩阵视图和词表 |
| 词表矩阵权重码 | 262,144,000 读 | 128,000×2048，实际相对不写 logits 的差分 |
| 矩阵尺度 | 18,107,840 读 | 行尺度与 K 块偏移。含主干 15,547,840 B 和词表 2,560,000 B |
| 短卷积 tap、历史状态、状态写入 | 745,472 读、638,976 读、212,992 写 | 对 `LD/ST` 按有效地址归类 |
| 注意力 KV 矩阵、尺度及附加尺度读取 | 811,008、2,816、2,816 读 | 逻辑 MM 和 LD，含 K 块或 V 转置布局所需的范围 |
| KV 追加 | 11,264 量化码、352 尺度写 | 动态 QST。量化存储覆盖的字节含指令所写的区段 |
| logits 与其他 LD | 512,000 写、819,712 读 | logits 另有 512,000 B 主机读取。其他 LD 含嵌入、γ 和相位 |

统计按指令请求的有用字节及显式写入计数，未计 AXI 对齐、粒度、跨通道重放、DDR 缓存和控制流量。IMEM 指令容量及 DDR 镜像大小也与单步流量独立。量化统计口径基于该单 slice、`WG=1`、INT8 运行。长上下文、FP4、并行行数增加后的字节和性能需分别测量。

### 4.1 编译与数值对照

| 改动 | 已验证 | 解释 |
|---|---|---|
| FP4 主干，INT8 门控和词表 | 真实权重已跑通同一提示词的 16 个输入 token 和前两个输出 token（ID 597、5205），与 INT8 和 FP32 参考的贪心选择一致。编译位置 15 的静态指令总数仍为 4,079，镜像 1,752,720,512 → 1,057,232,000 B（−39.7%）。 | 两步与 FP32 参考的 logits 余弦相似度为 0.999572 和 0.999510，MAE 为 0.274 和 0.269。短提示词仅验证功能和局部误差。CPU 模拟中 FP4 有额外的解包及量化模拟开销，板端收益需要单独测量。[FP4 探测日志](_spec_work/lfm3_omni_isa/profile_isa_fp4_probe.log) |
| VSIG 等已有能力 | 位置 15 启用 VSIG 后静态指令 4,079 → 3,662，按常量 LOOP 展开 5,735 → 4,742。另用真实 INT8 权重在 pos 0–2 逐步强制输出，基线与 VSIG 的 128,000 个 FP32 logits 在每步均逐位一致，每步少执行 993 条指令。仅 FSUM 在 pos 15 的短尾块未触发，在 pos 127 有 44 个融合 producer 与 44 个取出指令，总指令量不变。 | VSIG 可减少激活指令和显式 TMEM 往返。采用前核对目标 CAPS 和 RTL 依赖，单独测 VPU 周期与 Fmax。FSUM 仍有显式取出语义。 |
| 静态位置短卷积仅写主环 | 位置 15 的 ST 42 → 29，静态指令 4,079 → 4,066，少写 106,496 B。位置 6 无额外镜像写，结果不变。 | 当前静态索引读主环。运行时位置、多行 Prefill 或回滚路径复用前需重新检查寻址。 |
| 设备端 Greedy | 同一真实权重和相同 16 token 前缀，位置 15 原序列和候选均选 token **597**。动态指令 5,735 → 5,742。 | 使用现有 `generate.Greedy`，把输出 ST 和主机读回各由 512,000 B 降为 4 B，矩阵权重读取不变。四种合成 logits 向量的边界及相等最大值用例另与 `np.argmax` 对照通过。 |

Greedy 实验在同一个模拟器中先运行 pos 0–14，再用同一输入分别执行 pos 15 原序列与候选，候选给 `text_step` 的描述符设置 `lm_sink` 并把 `sink.token()` 写入一个字。VSIG 用带该能力的同一模拟器执行两种编译流，防止差异来自机器配置或输入。完整词表可继续用于调试、抽样和未来验证。等值索引、带符号零、非有限值的行为按支持的接口规则明确。[原版 Greedy](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/llm/generate.py#L251)

**完整程序与输出传输。** 近目标 INT8 编译下，pos 15 全量程序和 WAITC 为 163,192 B；设备贪心在两种精度各 128 个位置上重编并打包 WAITC，峰值均为 4,086 条、163,504 B，IMEM 余 10 条。全量模式 pos 15 的 TMEM 峰值 43,012 字，贪心为 43,044 字；后者 128 个位置的 ACT 活跃分配峰值均未超过 48 块。单 slice 也需要 `RLD` 和带寄存器偏移的 COPY，读回的 4 B 为 FP32 表示的词号。按该步重新上传程序，单向输入 9,216 B，全量／贪心的双向应用载荷分别为 684,408／172,724 B。若板上 DDR 已驻留这两套程序，分别剩 521,216／9,220 B，LOAD 和状态轮询仍需计时。这里不含 TCP、协议头和握手。全位置验收须按输出模式分别生成 WAITC。[板端装载](_spec_work/zcu102-live/zcu_backend.py) · [设备归约](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/llm/generate.py#L245-L281)

### 4.2 本次复算的权重请求和矩阵形状

按实际编译结果展开常量 LOOP，解析每条 MM 的有效 `M,N,K`、权重格式和尺度标志。在 pos 7、15、16，用 INT8 重算结果逐项对照既有真实权重 ISA 统计的动态指令数、权重码、尺度和 KV 读取，断言通过。FP4 一列来自混合格式指令解码，短文本数值结果仍见 §4.1。[复算脚本](_spec_work/lfm3_omni_isa/ppa_revision_check.py) · [完整复算结果](_spec_work/lfm3_omni_isa/ppa_revision_mm.json)

| 逻辑 MM 读取 | INT8 基线 | FP4 主干、INT8 词表与注意力门控 |
|---|---:|---:|
| pos 7 Prefill 中间步，矩阵码＋有效尺度 | 1,481,817,536 B | 783,220,160 B |
| pos 15 首输出步／pos 16 Decode，矩阵码 | 1,728,413,696 B | 995,459,072 B |
| 同上，有效矩阵尺度 | 18,107,840 B | 52,465,088 B |
| 同上，矩阵码＋有效尺度 | 1,746,521,536 B | 1,047,924,160 B |
| pos 15 KV MM 码／尺度 | 811,008 / 2,816 B | 811,008 / 2,816 B |
| pos 16 KV MM 码／尺度 | 816,640 / 2,992 B | 816,640 / 2,992 B |

有效字段计数不含尺度记录中的保留字及对齐空洞。在 `WG=1` 的受测 FFN 形状中，INT8 读每行 `4+KB` B 尺度，FP4 读 `4+4×KB` B，打包步长仍按完整记录计算。以同一 Decode 为例，FP4 降低矩阵逻辑请求约 **40.0%**，有效尺度开销占矩阵逻辑字节约 **5.0%**，而 INT8 约 **1.0%**。因此 burst 统计需把权重码和尺度通道分开。

### 4.3 新增编译和 ISA 对照

重新核对 Windows checkout 为 `d84db55712aba0d40811d7762cb052f05d55b7e5`。WSL 运行环境使用同一版本的源码快照，历史 ZCU102 构建的 `SEQ_WC=1, WIN=16, AW=32`。原功能基线 `SEQ_WC=0`，在实验中另为每个编译版本静态生成符合历史配置的 WAITC 表，按字段和 VPU mask 位计数。两种模式的证据分别用于数值对照和依赖分析。 [历史 Shell](_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_shell.v) · [WAITC 生成](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/waits.py#L777)

| 位置和阶段 | 有效历史 T / 输出 | 静态 / 展开指令数 | 启用 FSUM 后发射的 producer / take | 两行预读的 TMEM 峰值和 WAITC 诊断 |
|---|---|---:|---:|---|
| pos 7，16-token 提示词中间 | 8 / 无词表输出 | 4,041 / 5,697 | 0 / 0 | 43,012 → 49,156 字，诊断值 12,161 → 12,427 |
| pos 15，Prefill 末步 | 16 / 完整词表 | 4,079 / 5,735 | 0 / 0 | 43,012 → 49,156 字，12,471 → 12,691 |
| pos 16，真实 Decode 首步 | 17 / 完整词表 | 4,079 / 5,735 | 0 / 0 | 43,012 → 49,156 字，12,470 → 12,691 |
| pos 63，静态长序列探测 | 64 / 完整词表 | 4,079 / 5,735 | 44 / 44 | 43,012 → 49,156 字 |
| pos 127，静态长序列探测 | 128 / 完整词表 | 3,991 / 5,647 | 44 / 44 | 43,012 → 49,156 字 |

batch 为 1，INT8，矩阵与 ACT 配置同 §2。首层输入投影是 `MM(M=1,N=6144,K=2048)`，前移两条 `LD(1×2048 FP32)` 到该 MM 后、首次使用投影输出的 VPU 前。pos 15 原版首层是 MM(PC13) → VOP(PC14) → ST(PC15/16)，历史 LD 在 PC18、21。候选将两个 LD 移到 PC14、15，WAITC 的七个计数字段与 VPU mask 都为零，首个依赖 MXU 完成的 VOP 在 PC16。13 个卷积层每步前移 `13×2×2048×4 = 212,992 B` 的历史读请求，逻辑字节和指令数均相同。分配器报告多 6,144 个字，即 24 KiB，包含活跃区与布局变化。位置 15 的基线与候选都距历史板壳 4,096 条容量上限仅 17 条。WAITC 诊断值是展开前逐指令的非零计数字段数加 mask 的置位数，候选增多意味着 TMEM 生命周期或依赖范围有变化。关键路径是否缩短须观察 DMA 在首次需历史结果前完成多少，以及是否抢占 MXU 的 DDR 服务。

真实权重对照重放原 16-token 提示词和一个 Decode 步骤，在 pos 7、15、16 从同一 DDR 状态分别运行基线和候选。每次对比短卷积状态、K/V 与尺度、logits 区域共 3,489,792 B，逐字节一致。pos 15 和 16 分别得到 token 597 和 5205，pos 7 不写词表。合成的 FP64 在线 Softmax 检查另覆盖 90 组不同分块、首块遮挡和尾块用例，最大绝对误差约 `2.66e-15`。这项数学检查绕过了 FP32、QACT 和 MXU 的硬件舍入。 [实验脚本](_spec_work/lfm3_omni_isa/explore_arch_isa.py) · [结果 JSON](_spec_work/lfm3_omni_isa/arch_isa_exploration.json)

在 WSL 的 `_spec_work/lfm3_omni_isa` 中复现：

```bash
PYTHONPATH=/opt/opentpu/OpenTPU PYTHONDONTWRITEBYTECODE=1 \
OPENBLAS_NUM_THREADS=4 OMP_NUM_THREADS=4 /opt/opentpu/venv/bin/python explore_arch_isa.py \
  /mnt/f/OpenTPU/models/LFM3-Omni-2B profile_isa.json arch_isa_exploration.json
```

pos 15 主干多数 MM 的 `M=1`，FFN 两路上投影合计 480 次 `N=768,K=2048`，下投影 240 次 `N=2048,K=768`。词表另有 15 个 `N=8192,K=2048` 和一个 `N=5120,K=2048`。注意力每个 KV 组计算四个查询头，出现 `M=4` 的 QK/PV。这里的 M 代表头并行，语言主干的 Prefill 仍按 token 串行。FP4 编译的指令数、KV 形状和本次模拟 TMEM 峰值沿用基线值。

## 5. 三类候选设计与适用条件

### 5.1 Decode 的混合精度与权重供数（E2）

先保持 ISA，将最大权重组 FFN 切到 OpenTPU 原生 FP4 格式，LM Head、门控和对精度敏感的层保留 INT8。随后将投影逐类放入测试矩阵。现有 INT4、FP4、NVFP4 具有不同的编码和尺度布局，应各用相应打包器和 MXU 格式。LiquidAI 的 QAD/Q4_0 GGUF 是不同的格式和训练配置，结果应单独对照。[OpenTPU ISA 权重格式](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/isa.md) · [LFM3 量化报告](https://arxiv.org/html/2612.00514v1)

```text
权重池 [连续分块的码和尺度] → AXI burst / FIFO → MXU 权重解码
                                 ACT RAM → MXU → TMEM
                        计数器记录权重 beat、空 FIFO 周期和运算周期
```

**最小实验**。先对固定三组典型形状比较 W8/W4。FFN 用 `2048→7680`、`7680→2048`，词表用 `2048→8192` 分块。保存 FP32 参考、INT8 logits、W4 logits 和逐层误差，再扩大到短文本、图像、音频问答以及低 margin 的 token。数值上报告 NLL、生成一致率、任务准确率和 top‑k 重合度，结合质量目标冻结混合精度。硬件上固定内存与时钟，记录读 beat、突发分布、MXU starvation、token 周期及每 token DDR 字节。若字节减少而周期持平，继续定位解码、尺度通道或 FIFO，检查 HP/HPC 端口与共享 DDR 仲裁和资源。能力允许且实验确认收益后再尝试已有 `PAIR` 或 grouped 权重流。**优先采用能同时保留质量并缩短固定模型步骤的组合。**

#### 5.1.1 容量和访问预算

| 对象 | 本机 `D=128, WG=1` 的容量与有效流量 | 顺序、重用与放置 |
| --- | --- | --- |
| 24 层 FFN 矩阵码 | 全 INT8 为 `24×3×2048×7680=1,132,462,080 B`。混合精度下同一形状的 FFN FP4 矩阵码为 `566,231,040 B`，还需独立尺度 | 层序固定，gate/up/down 按 tile 读取。当前单行 Decode 读过后，下一次重用在下一 token 同层。多行 Prefill 能在同一矩阵指令内复用 tile。起点放在 PS DDR。 |
| 11 层注意力矩阵、13 层短卷积投影 | 全 INT8 矩阵码分别是 `115,703,808 B` 和 `218,103,808 B`。FP4 混合版本保留宽度为 16 的注意力门控矩阵为 INT8。另计 K/V 和卷积状态 | Decode 顺层及头读取，专门的注意力参数和卷积 tap 有不同的短期复用。视 PL DDR 版本的性能把完整矩阵静态分到另一 DDR。 |
| LM Head | 完整词表归约时 INT8 矩阵码 `262,144,000 B`、尺度 `2,560,000 B`，约 252.44 MiB；关闭词表输出的普通提示词步骤不读输出矩阵 | 先按真实 trace 区分提示词中间步与生成首 token 的末步。Decode 每步遍历整词表时访问近乎顺序。单独放 PL DDR 容量可行，有效带宽要与 PS 侧可重叠的请求一起验证。 |
| 矩阵尺度与格式填充 | 位置 15 含词表输出，INT8 码和尺度 `1,728,413,696 + 18,107,840 B`，混合版 `995,459,072 + 52,465,088 B`。总镜像约 `1,752,720,512`／`1,057,232,000 B`，含静态张量和运行时布局 | 码与尺度分别有基址及行步长，最好由一个 tile 描述符绑定。按有效字节、目标物理地址对齐和实际总线 beat 三种口径记录。 |
| INT8 KV | 当前 128 token 容量，11 层满配分配 `1,486,848 B`。位置 15 的逻辑 KV 矩阵读为 `811,008 B` 码和 `2,816 B` MM 尺度字段，KV 追加写为 `11,264 B` 码和 `352 B` 尺度。V 尺度的附加 `LD` 单列计量 | 当前在 PS DDR，K 以 token 为主、V 分 tile 按维度转置。全注意力上下文越长，扫描范围越大；滑窗只读活跃窗口。按层和头设置 BRAM 暂存。 |
| 短卷积状态及 tap | 六历史行 `13×6×2048×4=638,976 B`，每层七 tap 的系数共 `745,472 B`。现有两份环形存储分配为 `13×14×2048×4=1,490,944 B` | 每步读最近六行，写当前行并维护镜像。优先比较减少镜像写与按层/按通道组缩小状态缓冲。低重用的全网状态可放 DDR。 |
| 激活、程序和输入 | 基线 `TMEM_WORDS=65,536`，按 FP32 字为 256 KiB，`ACT_ROWS=16, ACT_BLOCKS=128`。位置 15 的程序容量约 `4,079×32=130,528 B`。主机每步准备输入嵌入 8 KiB 与两套相位 1 KiB | 激活放 TMEM 与 ACT RAM。指令由主机装载到 IMEM，硬件按目标容量检查。输入缓冲通过 DDR 窗口写入，由 `LD` 引入 TMEM。 |

统计采用位置 15、真实权重、batch 1、完整词表输出。对比早期 Prefill 指令时需分别选择去掉 LM Head 的中间步、产生首 token 的最后一步，以及候选一次处理 4 或 8 行的版本。候选的多行矩阵应核实 ACT RAM、TMEM 峰值和注意力因果关系。 [矩阵载荷统计](_spec_work/lfm3_omni_isa/ppa_revision_mm.json) · [原 ISA 统计](_spec_work/lfm3_omni_isa/profile_isa.json) · [LFM3 适配](_spec_work/lfm3_omni_isa/isa_text.py) · [OpenTPU 量化布局](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/quant.py#L287-L311) · [LFM2 状态与权重布局](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/llm/lfm2.py)

#### 5.1.2 三种缓存与访存方案

| 方案 | 接入方式 | 性能来源与约束 |
| --- | --- | --- |
| A · PS DDR 双 HP + 权重码与尺度双缓冲 | 从编译后的矩阵基址、行范围、码/尺度步长生成确定性 tile 请求；在现有 MXU 流读端旁增加或调整预取队列与缓冲 | 当前 tile 计算时取下一 tile，保持同一 DDR 容量与原有效请求量；收益来自填补 AXI 等待、稳定连续供数。原桥同一 HP 的相邻原生行物理起址相隔 128 B。单纯加深 FIFO 不改变每次请求的 64 B 长度；减少事务数须另测条带或地址重组。现有流水与 FIFO 已提供部分重叠，应测出队列满、空、BRAM 端口竞争的增量变化。 |
| B · PS DDR + PL DDR 共同供权重 | 首先按层/矩阵静态放置，固定的基址交给编译器或装载器；需要均衡流量时再把同一矩阵按行范围或 tile 切分，用两组请求器与带来源标签的 FIFO 合流 | 按层改动小，单层只访问一个 DDR 时难以利用两路并发。按矩阵便于跨算子预取。分块能并发填充，需为 `MM` 内部行号、码和尺度建立重组顺序。两套控制器独立且 MXU 可连续消费时，区间时间下限可写作 `max(B_PS/r_PS, B_PL/r_PL, T_compute)`，共享 MXU 和 AR/R 合流可成为瓶颈。镜像一次性分装和加载单列测量。 |
| C · PL DDR 存较长状态 + BRAM 暂存窗口 | 全注意力 KV 以层、头和分段索引存放。滑窗层使用环形槽，优先做当前窗口/相邻片段缓冲。短卷积状态从按通道组的静态缓冲开始 | K/V 访问随上下文而变，Prefill 多查询重用历史，Decode 单用户每步重扫全注意力历史。整层重用前先测有用字节、时钟与热点层。若状态流与权重流共享 MXU，独立 DDR 仍可减少控制器竞争，但计算时间要按同一 MXU 排程。 |

以历史接口理论值粗算，若两路均能达到各自接口上限并且重叠充分，均衡分块的 PL 数据约占 `4.80/(10.65+4.80)=31.1%`。按实际有效带宽重新计算。首轮可把约 252.44 MiB 的 LM Head 独立放到 PL DDR，或者把 FP4 FFN 的部分整矩阵选择性放到 PL DDR，分别验证可跨执行相位预取及剩余窗口。全主干 FP4 码已超过 512 MiB，任何布局都须同时给尺度和运行状态留空间。若实际长上下文与词表读取在同一 DDR 竞争，记录合流冲突及尾部延迟再决定分配。当前整体建议采用 A，B/C 由实测等待和长上下文需求触发。

```mermaid
flowchart LR
    L[PC 或 PS 装载器] -->|当前权重和读写状态| D0[PS DDR]
    L -.->|候选独立装载| D1[PL DDR]
    D0 -->|权重码 尺度 KV| H[两路 HP0 与 HP1]
    D1 -.->|权重或长 KV| M[MIG 与独立 AXI 端口]
    H --> R[桥接 CDC 和读响应合流]
    M -.-> R
    R -->|按描述符消费| A[权重码与尺度双缓冲]
    R -->|按层 头 逻辑位置消费| K[KV 缓冲]
    A -->|码与尺度对齐| X[MXU]
    K -->|K 行与 V 转置 tile| X
    V[VPU 与 TMEM] -->|K 与 V 激活| Q[QUANT 和 QST]
    Q -->|追加写掩码和写响应| W[DDR 写队列]
    W --> D0
    W -.-> D1
    X -->|得分与加权结果| V
```

图中实线连接已知 PS 接入和拟复用的数据路径，双缓冲与 KV 缓冲表示候选放置。PL DDR 虚线路径需新接入。地址策略应将 PS 现有两段及 PL MIG 段写成同一份加载器/RTL 配置，PL 的逻辑窗口必须显式解码，不能沿用高低两个 PS 窗口直接运算。写队列保留控制器和地址标签，状态读只在当前 session 对应写入可见后发起。

**可复算的双缓冲样例。** 取实际 FFN `MM(1×2048, 768×2048)` 的一个 32 行子块，每行 `K/D=16`。INT8 行码和尺度为 `2048+20 B`，FP4 为 `1024+72 B`。将两区基址和 tile 尾对齐在 64 B，示例不用尾部填充。码区与尺度区独立走存储流，以下 HP beat 采用现有 512→128 位宽转换，真实读可能包含额外的对齐、重复读和控制开销。

| 格式 | 每 tile 权重码 + 打包的尺度区 | 64 B 原生 beat / 16 B HP beat | 两页容量和 BRAM36 容量下界 | 假设有效带宽 8 GB/s、首次响应 250 ns |
| --- | ---: | ---: | ---: | ---: |
| INT8 | `65,536+640 = 66,176 B` | `1,034 / 4,136` | `132,352 B`，总量下界 29 块，独立两页至少 30 块 | `8.522 μs`，至少提前 956 核周期 |
| FP4 | `32,768+2,304 = 35,072 B` | `548 / 2,192` | `70,144 B`，总量下界 16 块，每页至少 8 块 | `4.634 μs`，至少提前 520 核周期 |

FP4 每行的 72 B 尺度区包含 68 B 有效字段和 4 B 保留字，因此此 tile 的有用载荷为 34,944 B，完整连续打包区为 35,072 B。表内 beat 按后者读完计算。提前量为 `ceil[(Lfirst+Btile/BW)×112.1 MHz]`。若消费 6 GB/s 且连续响应空隙 250 ns，维持连续流需至少 `ceil(6e9×250e-9/64)=24` 个已到达的 64 B 行，即 1,536 B。最终 FIFO 依据板上长尾设定。双缓冲切换由 tile 标识、码区和尺度区的接收计数及 slot 就绪共同决定。回压冻结在整行或既定读取粒度，旧页有在途 R 时不可重用。4 KiB 边界、尾块、两路不对称返回和不足量重试均单测。该 BRAM 是理想容量下界，真实计数还要考虑双端口、512 位并行 bank 及跨域结构。FP4 的 8 GB/s 为示例假设，历史 Qwen FP4 总读为 7.281 GB/s。[真实矩阵形状](_spec_work/lfm3_omni_isa/ppa_revision_mm.json) · [OpenTPU 码及尺度步长](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/quant.py#L287-L311)

两个 FP4 页 70,144 B 的 16 块 BRAM36 是容量下界。例如 512 位 SDP 页按 8 个 72 位宏拼宽，35,072 B 的一页深 548 个 64 B 行，高于单排 512 行。整页独立映射示例需 32 块，两页共享深度示例需 24 块。实际需对码、尺度分银行综合。历史层次报告已含 ACT 的 68 个 RAMB36 和 TMEM 的 64 个；与新增页合计时应按同一层次汇总。[层次用量](_spec_work/zcu102_eval/max_hp_4b/utilization_hierarchical.rpt) · [BRAM 配置](https://docs.amd.com/r/en-US/ug573-ultrascale-memory-resources/Block-RAM-Summary)

#### 5.1.3 KV Cache 的位置、布局和可见性

设 `T` 为逻辑上下文长度，`U=256` 为规划 tile 高度，`A` 为每个码区或尺度区的分配对齐，`a(x)=ceil(x/A)A`。现有 `WG=1` 后端在容量是 256 的倍数时以 256 分 tile；当前 `cap=128` 使用一个 128-token tile。规划长上下文时，对全注意力取 `C_K=ceil(T/U)U`，滑窗取 `C_K=ceil(min(T,256)/U)U`，两者 `C_V=ceil(C_K/U)U`。填充 head dim `d'=ceil(head_dim/D)D`，K/V 的每元素位宽为 `bK/bV`，每 token 每头尺度 `sK/sV` 字节。每层容量为 `nKV×[a(C_K d' bK/8)+a(C_K sK)+a(C_V d' bV/8)+a(C_V sV)]`。这里 `nKV=4`、`d'=128`、`bK=bV=8`、`sK=sV=4`，恰为每 token 每层 1,056 B，样例对齐区都已按 128 B 对齐。

| 配置 | 六层全注意力 | 五层滑窗 | 常驻总量 |
| --- | ---: | ---: | ---: |
| 现有短上下文 `C=128` | 811,008 B | 675,840 B | 1,486,848 B |
| 规划 `T=4,096`，滑窗 256 | 25,952,256 B | 1,351,680 B | 26.039 MiB |
| 规划 `T=32,768`，滑窗 256 | 207,618,048 B | 1,351,680 B | 199.289 MiB |

双缓冲另算：每头两个 256-token K/V tile 连尺度共 `2×256×264=135,168 B`，容量下界 30 块 BRAM36。并行缓冲同一层四个头时为 540,672 B、至少 118 块。只靠 BRAM 常驻五层全部滑窗原始需至少 294 块，与权重预取争用 BRAM 和布线。先做单头或单 tile 双缓冲，并用延迟计数判断是否扩大。一次性将短卷积六行和全部 tap 都常驻需 1,384,448 B，且现有状态布局的镜像配额另计。优先对比仅让固定层或当前通道块驻留。 [KV 布局与步长](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/compiler.py#L553-L636) · [LFM3 使用的短上下文限制](_spec_work/lfm3_omni_isa/isa_text.py)

- **K 和 V 追加。** `K[t,d]` 的当前 token 行连续 128 B，另写该头 FP32 尺度。V 的转置布局将 tile 内 token 放在每个维度行的列，当前 token 写地址为 `base+⌊t/tb⌋×d'×tb+(t mod tb)+i×tb`，`i` 是维度下标，`tb` 是实际 tile 高度（128 或 256）。在 128 或 256 token tile 中，同一头的 128 个 V 码字节可落入 128 个不同的 64 B 原生行。若每行都发一个 64 B 带掩码的写事务且无合并，V-only 上界为该头 8,192 总线字节或 512 个 128 位 beat。实际 QST 是否在取整、银行、桥接处合并要从 RTL 波形和 WSTRB 直方图核实。
- **写合并。** 先做当前页的转置行缓冲，累积 16 或 64 个 token 后按维度逐段写，随后验证 WSTRB 密度和 beat 变化。Decode 紧随追加执行因果读，未落 DDR 的最新 K/V 需要从同一缓冲旁路，或者等待写响应再读。不能因为写已进入 FIFO 就把它当作可见。小窗口可允许每头未提交的片段留片上，记录标识及 session/layer reset；基线回退为原有 QST 后等完整的写入可见性。
- **滑窗与全注意力。** RoPE 和因果掩码保留单调逻辑位置。滑窗的物理位置 `t mod 256`，跨物理环回时按逻辑顺序拆两段，V 转置地址按每片实际边界生成；首次装填时不读旧 session。全注意力保留分段表与已提交 token 长度，最后部分做有效长度掩码。在线 Softmax 保持参考遍历顺序或显式采用误差预算。用短卷积独立验证第 6/7/8 个 token 的状态翻转，避免把它与注意力的 KV 缓冲当作同一种记录。

**128 位置基线的收益上界。** T=16 时 44 组 QK 读 K 码 90,112 B，PV 按填充读 V 码 720,896 B。若消除全部无效 V 码，最多省 630,784 B，约为该步 INT8 矩阵码和尺度的 0.036%。更值得先测 QST 转置散写是否挡住下一次矩阵读。128 B 行步长使单头当前列集中到同一 HP；44 头若分别缓存 16/64 个 token，仅 V 码需 90,112/360,448 B。先用每 HP 的 WSTRB、等待 B 响应和 QST→MM 停顿判断是否值得分配这些 BRAM。

**ISA 可见性与最小实验。** `LD/ST` 搬运一般 DDR 与 TMEM 张量，`MM` 的权重码、尺度和 INT8 KV 从 DDR 流读，`QST` 负责量化后追加。先用现有地址和步长描述静态布局；用原生 AXI/TMEM 侧回压和写完成定义 `QST→MM` 的可见性，统计核已完成、`HALTED`、以及 DDR 写响应三者的实际时刻。确定性顺序预取优先保留 `MM` 的可见语义。只有程序需要显式发起异步搬运或等待某一槽，才考虑带 `(address, length, slot, epoch)` 的描述符和等待扩展。此时要同时定义槽是否可写、读后何时释放、错误或超时完成、打断和回退到需求读取的规则，确认旧二进制在原配置能按旧语义运行。 [OpenTPU ISA 访存和同步](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/isa.md)

验证先用相同真实张量和逻辑 token 序列在 ISA 查地址生成、码/尺度分离、环回与掩码、逻辑访问量及 logits。再用 RTL 对照 `AR/R` 与 `AW/W/B`、64/16 B beat、WSTRB、有用字节、队列高水位、回压、`MXU starve` 和 `QST→MM` 可见性；给测试加独立读延迟、重排和短写尾块。最后在同一模型、精度、上下文、温度区间与测量口径对比板端周期、墙钟速度、资源与能量。若方案 A 减少等待但同频整层周期无可复现改善，优先缩减缓冲或回退。在 A 通过且测到 PS 饱和、候选 PL 资产容量符合、MIG 独立工作时再接入 B。C 首评 255/256/257 及长上下文逻辑顺序，只有确定有读/写 beat 降幅、数值对照通过且 BRAM 和时序有余量时才扩大状态缓存。功耗报告注明板测取样窗和空闲基线，估算则注明时钟与活动率，算出每生成 token 的时间积分能量。

### 5.2 Prefill 多行化与权重复用（E3）

先移植 OpenTPU 上游 LFM2 的多行卷积和 Qwen 多行注意力组织，补齐 LFM3 的分支输出 RMSNorm、每头门控和两套 RoPE。现有编译目标的 `MCOLS=4`，先测 R=2、4，R=8 单独检验分批或权重重放。将批内 token 在投影和 FFN 的并行矩阵行上复用权重。卷积和注意力按真实位置维护因果依赖。只对需要生成答案的最后位置执行词表投影。模型内图像与音频向量沿用同一入口，但也要测试媒体段和文字段交界。[LFM2 多行卷积](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/llm/lfm2.py#L959) · [多行注意力](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/llm/qwen3.py#L2115)

```text
R 个输入按列宽组成 tile → 共享权重的投影 → 卷积状态或 K/V 追加
                        → 因果混合与分块 FFN → 下一层
                        → 最后有效位置 → LM Head
```

**预算示例**。以串行 W8 为基准，每次主干逻辑读量 1,481,817,536 B，末位置再读词表 264,704,000 B。16 token 串行读量为 23.97 GB。如果 R=4 且每组主干权重能只读取一次，矩阵部分为约 6.19 GB。这是权重复用上界的简化假设，实际还会受多列 replay、分块尾部、容量和访存重叠影响。

**最小实验**。固定权重，比较串行与 R=2、4 的输出、每层历史向量、KV 数据/尺度及末 token logits。用长度 1、3、7、16、32、64、127 及混合媒体输入，覆盖残块、跨组和首 token 零状态。若精度需要允许不同归约顺序，先给出误差预算。按矩阵块实际动态权重读量、TMEM 生存期、ACT 复用、首 token 延迟及 RTL 周期评估。若 R=4 超占用，优先缩短活跃窗口或沿用较小分块，避免把中间量写回 DDR 抹掉权重收益。

### 5.3 非线性算子与融合指令（条件候选）

#### 硬件能力与现有映射

本机 ZCU102 构建 `0x5a434d33` 的 shell 显式配置 `D=128`、`LANES=8`、`DSTEP=1`、`SEQ_WC=1`、`OUTER=1`。从构建源核对，`VPU_SIG`、`VPU_FSUM` 和 `VPU_MAC` 继承 `otpu_board` 默认值 0，因此 `CAPS2[19]`、`[16]`、`[20]` 按源码应为 0。应在候选 bitstream 上读回 `CAPS2`、核对构建 ID 后再选择指令。主线已有 `SIGMOID/SILU`、`FSUM` 和向量 MAC 的硬件路径，启用前分别确认组合路径、TPU 资源和时序。历史 WSL 仿真中的 INT8 与开启 VSIG 的逐位对照仅证明受测前缀的功能。现有 ZCU102 默认 `VPU_CNS=3`，规格中的 VSIG 在此配置内部仍走六次 composite pass。省掉的动态指令不能折算成同等 VPU 周期比例。[构建 shell](_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_shell.v#L193) · [VPU 能力默认值](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/shell/otpu_board.sv#L128) · [能力寄存器](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/observability.md#L38) · [ISA 实验](_spec_work/lfm3_omni_isa/profile_isa_variants.log)

同一条 ISA 轨迹已经采用 `RSSQ` 与 `QACT` 行列缩放完成部分融合。位置 15 的首个 FFN 输入归一化为 `RSSQ → MUL(1/H) → ADD(ε) → RSQRT → QACT(RSCALE+CSCALE)`；首次注意力层也走同一条链。短卷积输入、残差前的分支归一化和 128 维 Q/K 的归一化有 FP32 结果消费者，需要分别分析。RoPE 首先考虑绕过全注意力的恒等配对，保留 `i ↔ i+64` 和滑窗的不同频率。词表 argmax 已有功能验证，适于缩小接口写回。此前静态位置去除短卷积镜像的试验每步可少写 106,496 B（位置 15），后续再用状态 RAM 或 `SCSTEP` 评估，可沿用 §5.5 的规格和通过条件。[编译器缩放折叠](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/compiler.py#L2266) · [模型适配](_spec_work/lfm3_omni_isa/isa_text.py) · [编译采样](_spec_work/lfm3_omni_isa/profile_isa_variants.log)

#### 优先验证的三条融合路径

以下节省量指在单 slice 上避免的**逻辑 TMEM 访问**。基线 QUANT 在可容纳一行时已把 pass 0 预缩放的行保存在内部缓冲，pass 1 从该缓冲取数。计算节省时只对比基线实际存在的 TMEM 写入和读回。电路的端口冲突、旁路效果、控制传输和 DDR beat 各自测量。[QUANT 数据流](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/vpu/otpu_quant.sv#L1) · [slice 缓冲参数](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/top/otpu_slice.sv#L61)

| 候选 | 现有指令链 | 建议的融合链与可节省访问 |
|---|---|---|
| **SwiGLU 尾部 → QACT，非线性候选首选** | `MM gate/up → SILU → VOP MUL → QACT → MM down/ACC`。按历史板壳默认能力编译时，SiLU 由多个 VOP 完成，模型已将 gate/up 投影和上一块的尾部交叠。 | 设 `VSIG` 为独立 A/B 基线。随后尝试 `SILU → MUL → QUANT 行缓冲/amax → ACT`，让尾部边算边送入 QUANT。兼容旁路保留乘积写回，先少读 `768×4=3,072 B`/块。若证明乘积没有别的读者，并明确定义省写语义，才可合计少 `2×768×4=6,144 B`/块。按 `24×(7680/768)=240` 块估算，约 **1.406 MiB/token** 的逻辑 TMEM 访问上界。若进一步融合 SiLU 与乘法，可验证是否消除 SiLU 中间量的另一对访问。两种计数分开。 |
| **RMSNorm → QACT，先找准归约回读** | `RSSQ → MUL → ADD → RSQRT → QACT(RSCALE+CSCALE)`。缩放已融合进量化，合格路径无需写出完整归一化向量。 | 归约读取 `x` 时把原行旁路进本地缓冲，取得缩放因子后重放 `x`，乘 γ 后用现有 QACT 的预缩放、amax、舍入及输出流程。理论上可少读 `2048×4=8,192 B`/条合格的宽行路线，且可以本地转发 1 个 RSCALE 标量。根据适配结构，24 个 FFN 输入、11 个注意力输入及末词表归一化最多形成 36 条候选，合计 **288 KiB/token** 的输入回读上界。逐条从实际 ISA 指令和张量活跃区确认是否合格。 |
| **在线 Softmax 的 EXP2SUB 与行和，长上下文后测** | `MM(QK, RMAX) → VOP MAX → EXP2SUB → RSUM`，另一路 `QACT(P×Vscale) → MM(PV, acc_scale)`，再更新分母与累加状态。 | 首先按能力启用既有 FSUM，`EXP2SUB(FSUM) → RSUM(FSUM take)`。后者是取和与完成语义，保留显式同步。以 4 个查询头、128 个有效元素的一个块为例，省下独立 RSUM 对 `P` 的 `4×128×4=2,048 B` 读取。QACT 仍读或接收概率，基线的 K/V 码和尺度仍从 PS DDR 的状态区读取。位置 15 的 16 元素块达不到 FSUM 的最小 64 列，位置 127 的编译日志才出现 44 组配对。 |

第一条的基数是 LFM3 适配和当前矩阵块尺寸，第二、三条的数字是逐对象的逻辑上界。单步时量化读写与 MXU 交叠，实际能回收的周期取决于原本发生的停顿。将 `R=1/2/4` 分别测试。若每拍能接收 8 个元素，一行 768 或 2,048 元素的单次理想输入分别至少 96 或 256 拍，再计函数流水、缩放归约、回放、输出和仲裁。对于 `R=1` 单行 Decode，转换端仍要等到行或块的缩放就绪后写 ACT。以分段 FIFO 支持多行逐层发射时，ready 由槽位、行信息和 ACT 目的端的信用共同控制。[FFN 双缓冲](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/mlp.py#L138) · [在线 Softmax 实现](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/attention.py#L332) · [指令采样](_spec_work/lfm3_omni_isa/profile_isa_variants.log)

#### 实现梯度与最小候选规格

先比较**编译器已支持的融合**和**保持 ISA 的 RTL 优化**。前者包括 VSIG/FSUM lowering、缩放折叠、形状分块和合并不必要的物化。后者可单独验证已有 `QUANT_R1=1` 缓存行因子，或在生产者与 QACT 之间实现带标签的值转发。若原指令仍写到软件可见 TMEM，兼容版应保持写语义，旁路先节省消费者的重新读取。要同时取消写回，必须证明临时量的所有读者与写入者都被融合命令覆盖，并以可见性明确的子功能或独立命令表达。没有足够的实测端口占用和关键路径收益时，优先保留原 ISA。

| 候选点 | 输入、输出与处理阶段 | 数值、完成、能力与回退 |
|---|---|---|
| `SWIGLU_Q` | 两个 FP32 TMEM tile 的基址和步长，行数、块宽、有效列、ACT 行与块范围。先做 SiLU，再与 up 相乘，推入现有量化行缓冲，得到逐行尺度、分组偏移及量化码后写 ACT。首轮只支持 `C=768`、`D=128`、`R=1/2/4`，尾部按现有整块补零和量化分组。 | 复用现有 VSIG 的 EXP2/RECIP 和逐操作舍入；保持每个 down 块的 Sa、da 计算域及 MXU 累加顺序。声明双源 TMEM 读和 ACT 目的写；完成必须覆盖最后一笔数据与元数据写入，同块的 `MM` 等待完成。冲突 ACT 槽先去重或停发，流水 stall 保持成对 gate/up 数据，非法跨度、重叠、范围或无能力位时编译回退为 VSIG/VOP＋QACT。候选编码待分配。 |
| `NORM_Q` | TMEM 的 `x/γ` 地址和步长、行数、`H`、`ε`、目的 ACT 行与块地址。以原 RSSQ 顺序扫描并缓存 x，计算 `r=rsqrt(add(mul(ss,1/H),ε))`，再重放并按 `(x×r)×γ` 送现有 QACT。原行暂存按至少 8 KiB/并发宽行预算，一行容量下界为 2 个 BRAM36，宽度、端口和 bank 分配另计。 | 保留乘积和归约中间舍入点，保留现有 FTZ、RSQRT、零行和 q8 饱和行为。只用 ACT 的结果才能省去 FP32 出口。明确 TMEM 恰好读 `x/γ` 的范围、ACT 数据和元数据提交条件、停顿时缓冲所有权。广播 lane 不变；非法行数、未对齐范围或没有能力时回退为 `RSSQ…QACT(RSCALE+CSCALE)`。候选编码待分配。 |
| `SMX_UPDATE`，条件性备选 | 仅在 FSUM 仍留显著瓶颈时考虑。输入为分数块及 mask、有效长度、旧最大值 `m`、旧分母 `l`。用 `m'=max(m, block_max)`、`p=exp2(s−m')`、`a=exp2(m−m')` 和 `l'=l×a+sum(p)` 生成概率块、累加缩放与状态。这里 MXU 的分数已用以 2 为底的尺度。PV、Vscale 和 KV cache 仍按现有路径执行。 | 需明确全掩码块维持旧状态、有效长度和因果尾块屏蔽、初始状态、NaN/Inf 与舍入，以及概率和标量状态的可见性。禁止在后继读取前仅公布一半状态，限制 TMEM 原地读写别名。先复用已有 FSUM producer/take；新增能力位和编码待定，回退为原在线 VOP/QACT/MM 序列。 |

可先在 QUANT 子功能中引入明确的描述符及能力位，只有现有指令字段装不下状态、访存范围或完成信息才分配新 opcode。任何新能力需要同时更新主机能力识别与编译器、ISA 模拟器和 WAITC/scoreboard footprint。容许的源/目的重叠、reset 或 abort 中途的 ACT 块失效策略写入规范。

按 8 lane × 32 bit 的单读单写带宽做 `NORM_Q` 原行缓冲时，纵深为 `2048/8=256` 拍。即使单个 BRAM36 使用简单双口的 `512×72` 配置，仍需至少 4 块做位宽拼接。这是单行、无 ECC、无复制的布局示例；并发多个独立行、ECC 或额外读口需重新预算。优先检查能否复用既有 QUANT 行缓冲，同时确保 `x` 重放与已缩放结果的消费者不会抢同一槽。[AMD UG573 BRAM 配置](https://docs.amd.com/r/en-US/ug573-ultrascale-memory-resources/Block-RAM-Summary)

#### 如何判定融合值得实现

先用既有轨迹对同一权重和输入比较 `无 VSIG/FSUM → 开能力 → 加旁路 → 加专用指令`。ISA 或 Python 参考先逐比较量化码、Sa、da、输出 FP32 及 logits，覆盖零行、极值、带符号零、FTZ、尾块及连续多行。允许近似时单独设误差门槛。RTL 在同一 `H=2048/C=768` 和注意力块 16/128 上测正常与乱序 backpressure，插入 DMA、MXU、VPU 对同一 TMEM bank 的竞争。记录 VPU/QUANT busy、端口冻结、待发射周期、实际 ACT 写入、外存 beat 和完整 token 周期。旁路会引入新的跨单元布线、额外缓冲和时序压力，带 QUANT 启动及结束的用例要覆盖持续吞吐与首块延迟。用相同 XDC、时钟和板级配置比较综合／布线后 LUT、FF、BRAM、DSP、setup、hold、Fmax，功耗估算附活动率来源。若只能减少局部逻辑流量，或导致 Fmax 损失超过整层周期节省，保留已有指令和转发方案，停止扩展 ISA。[OpenTPU 计数器定义](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/observability.md#L105)

### 5.4 MXU 与 DSP48E2 打包

**硬件基线。** ZCU102 的历史 `0x5A434D33` 构建配置为 `D=128、MCOLS=4、WG=1、ACT_ROWS=16、NCH=2、CB=64`，`clk_f=clk`。单 slice 的 `u_mxu` 布线后占 20,830 LUT、23,205 FF、48 RAMB36、1 RAMB18、574 DSP48E2。PE 阵列中 4×128 个位置各使用一个 DSP，此外有列末端的组缩放和行累加、结果整理。历史单行流式矩阵微基准为 `M=1、N=1024、K=16384`，同一板级镜像的 INT8、FP4 仅权重码吞吐分别为 9.692、6.797 GB/s，总原生读吞吐分别为 9.808、7.281 GB/s，二者均与其 ISA 参考位精确一致。FP4 数据量不同，两条吞吐数字不能直接解释为同形矩阵的计算速度或 LFM3 的 Decode 性能。[板壳配置](_spec_work/zcu102_eval/max_hp_4b/rtl/otpu_zcu_shell.v) · [布线后层次资源](_spec_work/zcu102_eval/max_hp_4b/utilization_hierarchical.rpt) · [INT8 微基准](_spec_work/zcu102_eval/max_hp_4b/board_mxu_int8.log) · [FP4 微基准](_spec_work/zcu102_eval/max_hp_4b/board_mxu_fp4.log)

**算术与现有复用方式。** DSP48E2 的核心是有符号 27×18 乘法器、27 位预加器和 48 位后加/累加。TWO24/FOUR12 仅分段后加器，在这两种 `USE_SIMD` 模式下乘法器须禁用。OpenTPU 的 PE 显式采用 `USE_SIMD="ONE48"`。`WG=1` 普通模式从低/高权重流中选一路送乘法器，INT4/FP4 的两个 K 半块通常分两次消费。已有 `MM PAIR + QACT DUP` 在同一权重输出行上用两组物理列并行累加 K 偶/奇块，适用于 `WG=1`、4-bit、`2M≤MCOLS` 等配置，末尾合并两列的整数结果。历史板壳的固定版 RTL 由 `WG==1` 提供 PAIR 能力。历史权重微基准的 `wprogram` 发射普通 MM，本次 LFM3 ISA 统计也关闭了 PAIR。其他程序是否实际发射需核对板端 `CAPS[5]` 和 MM flags。[AMD UG579 §2–3](https://docs.amd.com/v/u/en-US/ug579-ultrascale-dsp) · [DSP48E2 PE](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/tech/xilinxus/otpu_tech_dsp.sv#L19) · [MM 数据流](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/mxu/otpu_mxu.sv) · [微基准指令生成](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/tools/board_perf.py#L259) · [CAPS 与编译配置](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/host/board.py#L1964)

| 权重格式 | 进入乘法器前的权重值 | 独立缩放路径 |
|---|---|---|
| INT8 | 8 位有符号，范围 −128…127，A 口符号扩展。分组实现可拆为无符号低 nibble 与有符号高 nibble，按 `W=16h+l` 重组 | 组整数乘积独立于行尺度和块偏移 |
| INT4 | nibble 按有符号二补码解释，范围 −8…7，RTL 先符号扩展成 8 位 | 块内另取缩放尾数与偏移 |
| FP4 / NVFP4 | E2M1 解码成整数 `0, ±1, ±2, ±3, ±4, ±6, ±8, ±12`，数学上需 5 位有符号，RTL 承载为 8 位。正负零同为 0。 | FP4 的缩放尾数及偏移与 NVFP4 的 E4M3 尺度由独立列末端解码。累加后按原数值规则应用 Sw/Sa。 |

缩放介入点是打包可行性的关键。MXU 先计算 `D/8=16` 元素的组内整数和，再乘按格式解码的组尺度，累计成 48 位行和，最后执行原有的 FP32 舍入及 epilogue。如果两个权重输出行对应不同尺度，必须在组和解包后分别缩放。[元素与尺度解码](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/mxu/otpu_mxu.sv#L1147) · [MM 参考算术](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/isa.md)

**可复算候选：共享激活、打包两行 W4。** 固定版上游的 `WG>1` 已有这种 PE，可复用其算术。把同一 K 位置的两个已解码权重放进同一个加法形成的有符号 A 操作数，B 口放共享激活。每次 16 元素级联的组内点积只在首个 PE 加入一次 `2^15`。整个表达式使用符号扩展后的有符号算术，避免把负的低段直接当成正的无符号字段拼接。

```text
A[26:0] = sign_extend(w0) + (sign_extend(w1) << 16)
B[17:0] = sign_extend(a)
P       = 2^15 + Σ(a × A) = S1 × 2^16 + (S0 + 2^15)
                             └──── 高段 ────┘   └── P[15:0] ──┘
组和解包   S0 = unsigned(P[15:0]) - 2^15
          S1 = signed(P) >>> 16
后续       两路分别做块缩放、48 位行累加及现有 Sw/Sa 尾处理
```

例如 `a=-5、w0=3、w1=-6`，A=−393,213，乘积为 1,966,065，加入偏置后 P=1,998,833。P 低 16 位为 32,753，高段为 30，解出 `S0=-15、S1=30`。按 FP4 的最大绝对值 12 和 INT8 激活范围，一个乘积幅度不超 1,536，16 个乘积同号相加也最多 24,576，小于 32,768，故偏置后低段始终在 0…65,535 内，既无负数借位也无向高段进位。A 在 W4 档的最坏情况用 21 位有符号数可容纳，组的打包结果用 32 位有符号数可容纳。若延伸到 128 元素，组和界变为 196,608，16 位低段会跨段进位。应在每个 16 元素组后解包，使列末端独立缩放与累加，避免引入饱和、截断或级联间串扰。两个输入都同时打包还会产生交叉项，不能沿用这套拆分公式。[已有权重分组打包](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/weight_groups.md#L115)

本次仅运行 Python 整数算术检查。覆盖全部 256 个激活值、两个 W4 操作数的全部编码、单项和 16 次重复相同项共 262,144 组，另加 10,000 组固定种子随机 16 项和 1,048,576 组共享 FP4 权重与两个激活的重复项，合计 **1,320,720 组通过**。这验证了公式、符号解包和上述幅度约束。[整数对照脚本](_spec_work/lfm3_omni_isa/check_dsp_pack.py)DSP 原语映射、时序、数值链及尾块仍需 RTL 对照。

| 实现 | 适用场景与资源取舍 | 最小对照 |
|---|---|---|
| B0，现有 `WG=1` | 每个活动 PE 每周期一个原始整数乘法。自然模式复用同一权重给多个 ACT 行，4-bit 可选 PAIR 提升 K 维阵列利用率。 | `M=1/2/4`，比较原始 4-bit、PAIR 点及 INT8，锁定块尺度与相同格式。 |
| B1，共享激活 × 两行低比特权重 | 双结果/PE DSP/有效周期是理想上界。维持四列情况下，若每列需要第二套完整现有组缩放/累加链，结构估计额外约 **36 DSP**，即 `4×(8+1)`，另计解包、FIFO、ACT/TMEM 仲裁及 drain 的 LUT/FF/BRAM。作为静态的同吞吐结构比较，若直接增加四列等价单乘则需要额外 512 个 PE DSP，另计列端资源，两者均需综合确认。 | 借鉴已有 `WG>1`，先在单列或两行小模块验证算术。上游组口约束为 `WG×D=NCH×CB`，此板壳 2×64 B 仅供 128 B/核周期的原生宽度。迁移要验证由缓存进行组装、放宽每拍带宽目标或重构通道，并处理 grouped MM 与 GALL 对权重、尺度和 KV 打包的影响。 |
| B2，共享权重 × 两个 Prefill 激活 | 对 W4 可将 `a0+a1×2^16` 放入 A，最坏需要 25 位有符号数。B 放解码后的 W4，组和同样可解包，之后保留两路激活指数及尺度。ACT 读口和后级写回可能先饱和。已有 `MXU_PUMP` 则是更快时钟上按拍交错激活行，需独立时钟和跨域验证。 | 先在 R=2/4 的自然模式确认权重新读、MAC 利用率，再和同样 R 的打包候选比较。避免把原本由两列同时处理的两行再计为额外吞吐。 |
| B3，LUT/DSP 混合或提高 Fmax | 小位宽乘法可评估 LUT 映射以让出 DSP，但须关注寄存器扇出、路由和切换功耗。打包的预加、解包和列尾增加路径，若压低计算时钟或引入更长反压，理想吞吐会下降。 | 在同器件同比时钟下构建单列 OOC，再放到全板实现，记录 DSP、LUT、FF、RAM 和关键路径。若有效 MAC/s 或每 token 能量无优势，保留原阵列。 |

**ISA 和决策。** 若在内部把相同格式和载入方式转为两路乘积，优先保持 `MM` 的地址、数值、输出和完成语义。若采用固定版已有的 grouped MM，可沿用其描述符和能力检查，同时在编译器选择与目标一致的镜像。自然布局继续用于 WG=1 的后备路径。若需要支持自然和 grouped 布局同时运行，须明确硬件接收、缓存装配和旧镜像兼容，避免让同一个 MM 编码在不同板上解作不同物理布局。

最小验证用真实 `K=2048,N=7680` 的 SwiGLU 上投影和 `K=7680,N=2048` 的下投影，分别测 `M=1、2、4`，同时覆盖非整块和奇数输出行。按层比较组整数和、尺度、48 位累加、ACC、最终 logits。RTL 记录发射间隔、FIFO 空转、ACT/DDR/TMEM 争用、有效 MAC/DSP/cycle，另报全 MXU DSP 与 PE DSP 两种分母。布线后记录 Fmax、关键 CDC、setup/hold 及脉宽，按同一条件报告总 MAC/s 与能量。若单用户 Decode 的 MXU starvation 仍由 DDR 主导，应把打包定位为 Prefill 吞吐候选或节省 DSP 的面积优化，优先做低比特权重流与多行复用的板级对照。

### 5.5 条件候选 · 状态流指令 SCSTEP 与等价实现

第一步只改静态路径去掉镜像写。矩阵投影前已共享的量化继续复用。再对照目标可用的 `VSIG`、`VMAC` 和 TMEM 旁路，确认 RTL 中是否仍存在可见的状态等待。现有 `DSTEP` 和 `STREAM` 可借鉴状态、描述符和完成握手，但七抽头环形状态、多个历史行读取与门控乘积须按本模型语义验证。[状态流与 VOP ISA](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/isa.md)

| SCSTEP 候选规格 | 设计草案 |
|---|---|
| 指令与能力检测 | 候选名，编码待分配。首版固定 H=2048、K=7、FP32 中间向量。优先评估现有 SE 接口的描述符扩展，再决定独立 opcode。目标公布能力位，编译器在能力缺失或配置不支持时发原序列。 |
| 输入输出 | 输入 TMEM 上 B/C/X 的基址和步长，系数在只读 DDR 或 coefficient RAM，状态用显式 session/layer、当前环位置和有效历史数寻址。输出在 TMEM，写入门控后的 Y。后面的量化和 MXU 投影保持原流程。 |
| 数值 | `z=B×X`，先当前 tap，再按 lag 1→6 累加，最后乘 C。保持各乘和加的既有舍入及状态精度。FMA、树形重排或压低状态精度需要单独的近似路径验证。 |
| 依赖与完成 | 发射前输入和系数可读。声明 TMEM 读写范围及状态读写冲突。同一 session/layer 按顺序执行。若只存六个历史槽，先读完最旧槽再覆盖。输出与状态同时对后继可见才完成，DDR 型状态还要等待写响应。 |
| 边界与错误 | 首 token 历史视为零，跨环、清空和上下文切换显式测试。地址对齐、非法步长、越界和 reset/cancel 沿用既定非法指令或执行接口，同时单独定义未提交状态的处理。 |

```text
MXU 输入投影 → TMEM [B | C | X] → B×X
                       环形历史 + tap RAM → 逐 tap 累加 → ×C → TMEM Y
                                                ↘ 提交当前环槽
```

**资源与实验**。若 13 层同时保留六行历史，原始状态 638,976 B。再常驻全部系数 745,472 B，合计约 1.32 MiB，理想容量已经需要约 301 块 BRAM36，分 bank 和端口复制还会增加资源。先做小段分块或有限常驻层，比较主环写去冗余、片上状态池和完整状态单元。8 路通道、每路每周期一个 tap 的理想累加为 1,792 周期/层，另计启动、移位、仲裁和读写。它是结构估算。先用 FP32 Golden Model 对比单算子及连续状态，再在 ISA 模拟器加功能语义，随后做 ready/valid、环绕、乱序回压和异常测试。在同频与各自收敛频率下分别报告吞吐与 LUT/FF/BRAM/DSP。**整层或整网计数若显示 VPU／TMEM／等待周期未显著下降，保留已有 ISA。**

## 6. RTL/ISA 决策与 PPA 验收

### 6.1 编译调度与 Softmax 专用化

#### 编译器先试可逆的局部重排

当前 FFN 已由 `_swiglu_down_loop` 交替使用 A/B 两组 gate/up 缓冲。注意力 `_attend_heads` 已预发后续块或头的 QK，和当前块的 VPU、QUANT、PV 错开。适合继续搜索的是复用距离、前瞻深度和发射窗口的组合。先做 §4.3 的短卷积前移，保留历史索引、镜像写和乘加顺序。固定位置的当前槽与最近两行历史在七槽环中互异。移植到运行时位置或批内多 token 时，需要重新证明槽别名、会话隔离和写后读依赖。 [LFM2 的历史预读](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/llm/lfm2.py#L882-L907) · [FFN 双缓冲](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/mlp.py#L131-L169) · [注意力调度参数](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/attention.py#L357-L393)

- **WAITC 和回压。** 每种发射顺序独立生成 WAITC。总表字段数即使增加，先发的 LD 仍可能和投影 MM 重叠。以 trace 观测 LD 接受、AXI 响应、行写回 TMEM、依赖 VOP 解除的时间。用 `waits.Checker` 和 RTL 覆盖槽位翻转、同 bank 重放、读写别名和 DDR 回压。生成等待表时固定 `AW/WIN` 与 bitstream 能力。QST/DDR 写回完成和下一次 MM 读取的可见性仍按 §5.1.3 检查。
- **TMEM 与 MXU。** 对本轮单行 INT8 跟踪，基线与两行提前读均未触发 `slow_drains` 的单条 MM 写回步长诊断。跨单元仲裁需另看 DMA/MXU/VPU/QUANT 的整组授予、拒绝与重放。先动分配器的临时地址和存活区，再评估新增 bank、读口或旁路的成本。R=2/4 改变行形状后重做检查。编译前瞻深度取 1、2、3，分别看静态 IMEM、TMEM 峰值、ACT 槽占用和 `PV` 前等 `QACT` 的周期。 [单指令写回检查](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/compiler.py#L2913-L2948) · [上游 Qwen3‑0.6B 的 TMEM 重放实验](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/tmem_nocopy.md#L540-L580)
- **单行短卷积的乘 C。** 现有代码先发 VOP 乘法再量化。可把每行的 C 改以列尺度交给原生 `QACT CSCALE`，在同一 FP32 舍入边界比较 ACT 码和尺度。若 13 层全部匹配，理论少发 13 条 VOP，短卷积末乘产物少一次写和读，约 `13×2048×4×2 = 212,992 B` TMEM 逻辑量。多行时 C 随 token 变化，回到原二维乘法或单独验证逐行量化排程。分六次的历史乘加即便支持已有 VMAC，列模式每条最多覆盖 256 元素，直接切 8 片可能增发指令。优先完成编译器和量化器已有能力对照。 [QACT 列尺度折叠](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/compiler.py#L2266) · [短卷积实现](_spec_work/lfm3_omni_isa/isa_text.py) · [VMAC 格式](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/isa.md#L554-L565)

#### Softmax 先测块内归约和跨单元供给

当前 INT8 的 `MM(Q,K)` 输出已按 `log2(e)/sqrt(128)` 的比例生成 score，并在适用时由 MXU epilogue 同时产生行最大值。掩码或预填 tile 在 score 路径应用，保留因果、滑窗与尾块的有效元素语义。一组包含 4 个 Q 头，共用 1 个 KV 头。以位置 15 第一组为例，PC 319–329 的执行顺序为：

```text
MAX → EXP2SUB(P) → EXP2SUB(α) → FILL/MUL(V scales) → QACT(P)
    → MM(P,V; acc_scale=α) → COPY(m′) → MUL(l,α) → RSUM(P) → ADD(l′)
```

每行以 `m` 表示已处理块的最大值，`l` 为按 `m` 缩放的指数和，`o` 为未归一化的 PV。块内有 `m′=max(m,max(s))`，`P=2^(s−m′)`，`α=2^(m−m′)`，`l′=αl+sum(P)`，`o′=αo+P·V`。实际 `P·V` 路径先折入 V 的尺度、量化 P，再由 MXU 使用转置的 V cache。最后用 `o/l` 并乘 attention gate。一个 block 末尾无效列的零填充只服务于矩阵内维，不应进入归约；位置 15 的 `4×16` 评分块填充到 `4×128`。定长块可用 QACT 列缩放，短尾块显式填零和乘尺度。新设计应维持现有概率舍入和每块量化域。 [score 与块更新](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/opentpu/kernels/attention.py#L299-L354) · [门控与分母读出](_spec_work/lfm3_omni_isa/isa_text.py) · [实际指令片段](_spec_work/lfm3_omni_isa/profile_isa_variants.log)

| 实现层级 | 优先实验与潜在收益 | 成本、兼容和退出条件 |
|---|---|---|
| 编译器和已有 VPU | FSUM 将概率行和并入 EXP2SUB，后续 `RSUM+FSUM` 取和。T=64/128 各 44 个 producer/take 对，理论各减少 45,056/90,112 B 的独立概率行读取，静态指令数相同。T=16/17 的尾块未选用 FSUM。 | 概率写回、QACT 读回仍在。配置须匹配板上 CAPS，且现有规约共享资源可能使下一条规约等待。保留禁用 FSUM 的编译路径。 |
| 保持 ISA 的 RTL 调整 | 对现有指数复合流水对照 `VPU_CNS=3/5`，再按目标是否支持打开 FSUM。QACT/PV 可在归约晚些完成时提前启动，记录两者各自的就绪时间。 | 增加 stage 的寄存器、mux 与跨单元路径会改变首块响应和 Fmax。先做 `CNS×FSUM` 四组 RTL 微基准，用短尾块和多个连续长块分开判定。 |
| VOP 扩展候选 `SMX_UPDATE` | 每组七个更新相关 VOP 理想合并为一次发射。T=16 的 44 组最多少 264 条动态指令，占 5,735 条的 4.6%。这项上界假设无额外等待或取出指令，且保留 QACT/PV。 | 以描述符加小型流水实现，复用 EXP2 与行规约。早期概率与晚期行和若需两阶段发布，会缩小指令收益。优先比较旧指令下的等价流水，通过整层周期门槛再扩展 VOP。 |
| 独立的 Softmax 或注意力核 | 在长块供给确成瓶颈时评估专用指数/规约流水，并尝试把 P 直接送 QUANT。按行最多免除 P 写回和读回，K/V 外存读、PV 以及最终除法仍需要。 | 两路消费者的前后压、量化行缓冲和 QK→Softmax→PV 的跨单元布线是主要成本。另写完整 Softmax opcode 的路径优先级最低，完整 score 缓冲会改变本来分块的数据流。 |

FSUM 的形状约束、能力位及 `take` 对同一中间结果的配对均来自固定版代码。历史 ZCU102 构建未启用该能力。独立功能模拟用 `Q=[16,128]`、`K/V=[4,T,128]`，在 `T=16/63/64/127/128/257` 的 FSUM 开关对照中，每组 2,048 个 FP32 输出逐位一致。T=257 用于通用注意力的 256+1 跨块检查，是合成场景。独立掩码微测试检查部分掩码和全掩码的概率及行和，不覆盖最终除法。 [功能对照脚本](_spec_work/lfm3_omni_isa/check_fsum.py) · [原始结果](_spec_work/lfm3_omni_isa/fsum_check.json) · [VPU 实现](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/vpu/otpu_vpu.sv#L82-L109)

**`SMX_UPDATE` 最小规格草案，编码待分配。** 初版为 TMEM 内的单组块更新。描述符包含 FP32 score 基址、行步长、组行数、每行有效列数、FP32 行最大值及旧 `m/l` 地址，以及 `P/α/m′/l′` 的目的地址。基址和步长以现有 TMEM 字为单位。每拍接收的元素由 VPU lane 和 EXP2 流水决定，行最大值先稳定后发指数，同步规约并按基线的归约次序算行和。复用已有掩码表示和有限初始哨兵。空行把可见概率和行和置为正零，保留旧状态。全行始终无有效项时应在最终归一化边界另定义行为，兼容模式先回退到原路径。FP32 舍入、渐进下溢或 FTZ、NaN/Inf、极值和初始块均与 ISA 基线逐项对照，近似指数另建数值模式。

描述符一经接受应保持稳定，公布对齐后的读写 footprint，禁止输入输出重叠的未定义用法。候选在所有可见结果写回后发布完成，等待机制须覆盖整个指令写集。若此语义延后了 P/`α` 的消费者，改为显式 producer/take 两段，分别描述 P 和行和写回及顺序，延续 FSUM 的依赖模型。输出回压期间保留块标识、最大值、部分和、概率队列及未发布状态，复位取消在途并清除队列。目标无能力位、形状超出范围或非法别名时，编译端生成既有 EXP2SUB/RSUM/QACT/MM 序列。加 VOP 子功能可保留现有解码框架。只有描述符布局、任务独立发射或双重完成语义无法由 VOP 表达时，才评审独立 opcode 和独立单元。

#### 公开研究如何用于迁移

| 来源和实验条件 | 对 OpenTPU 的用法 |
|---|---|
| FlashAttention‑2，ICLR 2024，GPU 分块注意力，A100，含 GPT 类训练。FlashAttention‑3，NeurIPS 2024，H100 上对照 BF16、FP8 与 Hopper 的 Tensor Core 和 TMA 异步机制。 [FA2](https://proceedings.iclr.cc/paper_files/paper/2024/file/98ed250b203d1ac6b24bbcf263e3d4a7-Abstract-Conference.html) · [FA3](https://proceedings.nips.cc/paper_files/paper/2024/hash/7ede97c3e082c6df10a8d6103a2eebd2-Abstract-Conference.html) · [作者代码](https://github.com/Dao-AILab/flash-attention) | 参考块处理和首尾发射的时间关系。固定版 OpenTPU 已应用这一思想，增量实验应比较头前瞻深度、QACT 与 PV 消费、TMEM 活跃字数和 DDR 争用。 |
| Allo，PLDI 2024，GPT‑2 355M，Alveo U280，Vitis HLS 2022.1，250 MHz 板测，W4A8。单批次，输入 32/128、输出 1–256。 [论文 §8.4 与图 14](https://www.csl.cornell.edu/~zhiruz/pdfs/allo-pldi2024.pdf#page=21) · [作者代码](https://github.com/cornell-zhang/allo) | 借鉴将数据布局、流水、FIFO 做成可分别比较的调度选项。其空间流水、器件资源、HBM 和模型均与 ZCU102 上共享 MXU 的方案不同。需要在本项目目标下校准生产与消费速率。 |
| Softermax，DAC 2021，Transformer 的 Softmax 专项硬件研究，采用低精度、换底及在线归一化。 [作者页面](https://research.nvidia.com/publication/2021-12_softermax-hardwaresoftware-co-design-efficient-softmax-transformers) | 本版本已经采用 EXP2 和在线归一化。候选增量是旁路或实测后选择更低精度。论文的硬件能效数字没有并入 ZCU102 预算。 |
| AMD PG059 AXI Register Slice 与时钟转换规范。 [原始文档](https://docs.amd.com/r/en-US/pg059-axi-interconnect/AXI-Register-Slice) | 权重/状态并发方案应同时记录读请求、返回带宽、各 channel 握手和 CDC/FIFO 等待。切片的延迟和资源数据只用于定实验变量，保留同一构建下的时序与板测对照。 |

### 6.2 其余候选与接口边界

| 候选 | 当前证据和建议 |
|---|---|
| RMSNorm + 量化 | 现有 RSSQ 和 QACT 行／列缩放已覆盖部分路径。先基于同一 rounding 规则融合可证明等价的临时写回。若 VPU/TMEM 归约往返仍显著，再考虑 QUANT 前端加入 reduce/scale 广播描述。 |
| SwiGLU + 量化或残差 | 当前已共享归一化后的激活，gate/up 由多个 MM 发射。先试权重连续打包、VSIG 和门控输出直接转发到 QUANT。分支末 RMSNorm 与残差保持原依赖，融合接口需支持回压和广播。 |
| Softmax 与注意力 | 现有在线 max、分母及输出累加已避免完整得分落 DDR。先比较 FSUM、头门控 epilogue，以及 `Vᵀ` QST 在尾块的写合并。以实际分母的更新顺序、掩码与有效长度验证。未测到注意力成为主要瓶颈前，专用完整 Softmax opcode 置后。 |
| 长上下文滑窗 | 为滑窗层设置 256 token 环，当前 token 先提交 K/V。注意窗口跨物理边界时拆成两个顺序片段，保留单调逻辑位置和位置相位。验证 255/256/257、掩码、尾块、session 重用和 QST→MM 可见性。全注意力层继续扩展上下文存储。 |
| 部分 RoPE、Embedding、词表 Top‑k | 部分 RoPE 首选按有效配对减少恒等运算。Embedding 可复用已有查表/加载路径并保留外部视觉向量注入。贪心复用设备端 ARGMAX。只有抽样确实成为瓶颈后才考虑专用词表 Top‑k，并保留 logits 调试路径。 |

**RTL 观测**。复用 SEQ、DMA/SE、TMEM、QUANT/ACT、MXU 和 VPU 的接口。先给权重 FIFO、TMEM 授予及读取等待安排独立计数。优先看 DDR 实际读写 beat、MXU busy/MAC/starve、VPU cycle、QST backlog、指令发射阻塞和 TTFT。涉及不同 DDR 窗口或时钟域时对照 AXI burst、FIFO 跨时钟同步、读写响应及计数器跨域采样。两种实现用同一 workload 和约束，分别记录布线后的 setup、hold 和最小脉宽。报告静态时序及布局条件后再比较周期到时间的转换。[OpenTPU 可观测性](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/observability.md)

若 LFM3 的基线矩阵码和尺度每步全部经这两路 HP 从 PS DDR 读一次，按首期 280 MHz 的双 HP 峰值，INT8／混合 FP4 的纯读时间下界分别为 194.92／116.96 ms；332.8 MHz 档相应为 164.00／98.40 ms。若实效带宽按对应格式的矩阵有用字节计，FP4 需保持 INT8 带宽的 60.001% 以上才提高该部分速度。这个下界依赖读取路径和常驻假设，可用于判断某个优化能否影响总延迟。

### 6.3 优先级与阶段准入

下表的百分比是**原型筛选建议**，可在测得波动范围和资源预算后调整。增加 ISA 语义的候选先通过单算子数值及顺序回归，再与同 ISA 实现比对。

| 候选 | 瓶颈证据 | 改动层级 | 适用阶段 | 预期收益与代价 | 最小验证 | 采用条件 |
|---|---|---|---|---|---|---|
| **E1 · 输出与程序缓存** | 位置 15 已复算两种载荷 | 协议、主机及既有 ISA | 三段分别测，贪心只对输出步 | 网口回传下降，静态程序增 7 条，PS DDR 暖缓存占容量 | 2×2 比较全量／贪心与板端程序未缓存／已缓存，记录上传、LOAD、RUN、排空、读回和浏览器 TTFT | token 与完整词表 argmax 一致，无旧程序误命中；仅在暖态墙钟改善且保留采样回退时启用 |
| **E2 · W4 与顺序预取** | 新旧格式矩阵码与尺度为 1.0479／1.7465 GB/生成步，历史 FP4 码通道的字节吞吐偏低。 | 原 ISA。先改读请求队列、码／尺度 FIFO、slot credit。PL DDR 另做 MIG。 | Decode 为主，Prefill 重复加载也受影响。 | 混合精度已减少约 40% 逻辑请求。重叠效果随突发、尺度节拍和回压变化。FIFO/跨域引入 BRAM、FF、布线及切换能量。 | 先做同频同形 `N=768,K=2048` 的四组对照（INT8／混合 FP4 × 原读取／候选预取），按同一板级约束构建，保存有用字节、AR/R beat、首返回和饥饿周期。再测 `N=2048,K=768` 与 `N=8192,K=2048`，固定输出模式。 | 同频 Decode 提速建议达到 10% 或吞吐持平且每 token 能量下降。精度不达标的层保留 INT8。单路改动若只增缓冲或能量则回退需求读取。 |
| **E3 · 编译调度与多行 Prefill** | 13 层卷积可将历史读提前。16 token 串行主干矩阵读约 23.97 GB，当前 M 大多为 1。 | 原 ISA。先试 0/1/2 行前移，再做 `R=2/4` 走现有 MXU。DSP 打包待确认计算受限。 | 静态步调度覆盖 Prefill 和 Decode，多行为 Prefill。 | 历史前移增加 24 KiB 的编译分配峰值，但无额外逻辑搬运。假设 4 token 合并一次主干权重读取、全词表仍仅在末步执行，16 token 的理想逻辑矩阵码／尺度为 `4×1,481,817,536+264,704,000=6,191,974,144 B`，KV、投影拆分、AXI 重放另计。 | 首先对 pos 15 的卷积层做同一 WAITC 核的 0/1/2 行 RTL 比较。其次对真实 `H=2048,F=7680,Ktap=7`，用 R=1/2/4 运行长度 7/16/64，对照末词表、K/V 与环槽。逐 token INT8 作为对照。 | 前移须减少卷积整层周期且 MXU 饥饿未恶化。多行须降低 TTFT 且实测权重重放下降。若超出 TMEM/IMEM 或端口压力上升，按层保留单行或降为 R=2。 |
| **按热点启动 · 现有非线性能力与小范围融合** | VSIG 同输入已少 993 条动态指令。FSUM 在 T=64/128 各 44 组可复用。 | 先比较现有 VPU／QUANT 参数与指令，再做同 ISA 转发。必要时用 `SWIGLU_Q` 或 `SMX_UPDATE` 子功能。 | 短上下文先看 FFN，较长块或多行时评估注意力。 | 对 240 个 768 元素块，SwiGLU 到 QACT 的旁路如仍写 TMEM，最多省 737,280 B 逻辑读。可证明乘积只供 QACT 时省读与写共 1,474,560 B。量化的 amax 域、尺度与 down MM 累加顺序不变。行缓冲、规约和旁路 mux 可能增加 BRAM/LUT/FF 并压缩时序。 | 首轮在同一分块对照 VSIG 和旁路，记录 TMEM grant/replay、QACT drain 和下投影首拍。Softmax 并行测 `CNS 3/5 × FSUM 0/1`，用 4×16、4×64、4×128 及通用 256+1 尾块。RMSNorm 先验证已有行/列尺度折叠。 | 建议热点整层周期改善至少 5%，或等吞吐的资源或能量显著变好。只有端到端仍存在可测瓶颈才新增编码。回退到 VSIG／RSSQ＋QACT 或原 EXP2SUB／RSUM。 |

新增子功能是否值得做，先用整网的关键路径份额估上限。若在线更新的非重叠周期份额为 `s`，即使完全移除，最高速度比也只有 `1/(1-s)`。若测得占比为 3%，则上界约 1.031。原型与基线的时间比按 `(C候选/C基线)×(f基线/f候选)` 计算，周期收益必须覆盖布线后时钟下降。现有 ISA 的转发或编译变更可以先独立验证。

**质量对照。** 吞吐试验让两种格式消费相同 token 前缀，另设自由生成试验衡量量化后的行为。固定参考提示集、模态比例、模型版本和采样参数，逐层按同格式 ISA 核对位精确结果，再按共同的 FP32 或 INT8 参考报告 logits 误差、首选词一致率及任务质量。§4.1 的量化结果只覆盖已有短样例；先登记允许的质量下降再选择保留 INT8 的层。

**统一 PPA 测量口径。** 分别保存固定时钟下的周期和候选各自布线后频率下的时间。对每种模式重复同一模型、精度、输入与输出长度，报告 TTFT、Decode token/s、PS 与 PL 口各自的 beat、MXU/VPU/QUANT 等待及缓存命中条件。资源使用报告同时列总数、增量和分层用量，检查 CDC、setup、hold、脉宽和未约束路径。若用 SAIF 做功耗估算，注明载入的层次、覆盖率、模拟 workload、采样时段、时钟与温度。板测用同一供电侧和负载窗口积分功率，报告总能量/token，另可同时报告扣除同配置空闲功率的增量能量/token。短时板测范围和持续稳定性单独记录。

## 7. 多模态迁移与交付关口

- **视觉输入**。官方视觉主干有 14 层，组合二维门控深度卷积与双向 GQA，并包含轴向 2D RoPE、2×2 合并和投影 MLP。先用 MXU 验证 patchifier／线性投影／FFN，在像素输入尺寸固定后再评估行缓冲深度卷积和双向注意力。现有语言短卷积的环不能直接替代二维邻域。
- **音频输入**。以 16 kHz 波形为输入，CPU 先完成 log-mel 及下采样。优先把投影和宽度 768 的编码层映射到已有 MXU，配合实测判断 3 tap 状态是否值得复用 §5.5 的状态访问设计。跨处理边界固定特征、帧移、历史和 mask 语义。
- **原生语音输出**。按官方每秒 12.5 帧的架构，每帧预算约 80 ms，还要处理深度解码器、音频码反馈和 codec。若每帧需把 1.466 GB 主干 INT8 权重码全量流过一次，单码流的简化带宽需求约 18.33 GB/s。如果主干权重码整体理想减半，约 9.16 GB/s，尚需加尺度、深度解码与实际访问代价。这是实时性筛查条件。初版保留 CPU 语音链，把精力放在短文本与视觉、音频输入的语言推理。[官方多模态架构 §4、§10](https://arxiv.org/html/2612.00514v1)

| 关口 | 通过证据 |
|---|---|
| 固定基线 | 固定模型 digest、代码 commit、仿真 target、输入长度和输出策略。保存参考张量、现有 ISA 及统计。 |
| 同 ISA 优化 | 先验收 E1 的装载、输出和恢复，再独立完成 E2 的格式与供数对照、E3 的短序列等价和权重复用计数。用相同系统配置测首 token、后续 Decode 和数据量。 |
| 专用路径 | 先量化非线性或状态更新占整网的非重叠耗时。配套验证所选单元的 ISA 回退、数值和时序；短卷积 SCSTEP 与非线性融合分别决策。 |
| FPGA 验证 | 综合与布线通过，按同一模型和精度对照数值及延迟，核实 DDR、接口和状态回写。视觉、音频迁移可独立交付。 |

## 8. 复查与参考资料

在 Windows PowerShell 从工作区运行该命令，复用已有 WSL 环境。输出中 `steps` 为实执行指令统计，`static` 为各位置的编译数据。

```powershell
$dir = (Resolve-Path '_spec_work/lfm3_omni_isa').Path
$linux = wsl -d OpenTPU-Ubuntu -- wslpath -a ($dir.Replace('\','/'))
wsl -d OpenTPU-Ubuntu -- env PYTHONPATH=/opt/opentpu/OpenTPU HF_HUB_OFFLINE=1 OTPU_IMAGE_CACHE=0 OTPU_BUILD_JOBS=2 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 /opt/opentpu/venv/bin/python -B -u "$linux/profile_isa.py" /mnt/f/OpenTPU/models/LFM3-Omni-2B "$linux/profile_isa.json"
wsl -d OpenTPU-Ubuntu -- env PYTHONPATH=/opt/opentpu/OpenTPU OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /opt/opentpu/venv/bin/python -B -u "$linux/profile_isa.py" /mnt/f/OpenTPU/models/LFM3-Omni-2B --compile-variants
wsl -d OpenTPU-Ubuntu -- env PYTHONPATH=/opt/opentpu/OpenTPU HF_HUB_OFFLINE=1 OTPU_IMAGE_CACHE=0 OTPU_BUILD_JOBS=3 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=3 MKL_NUM_THREADS=3 /opt/opentpu/venv/bin/python -B -u "$linux/isa_text.py" /mnt/f/OpenTPU/models/LFM3-Omni-2B --chat --prompt 'Capital of France?' --max-new 2 --format fp4 --reference
wsl -d OpenTPU-Ubuntu -- env PYTHONPATH=/opt/opentpu/OpenTPU OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /opt/opentpu/venv/bin/python -B -u "$linux/ppa_revision_check.py" /mnt/f/OpenTPU/models/LFM3-Omni-2B "$linux/profile_isa.json" "$linux/ppa_revision_mm.json"
```

- 官方模型报告用于核对语言层、模型配置和视觉语音结构。[LFM3 Technical Report](https://arxiv.org/html/2612.00514v1)
- OpenTPU 固定版用于核对 ISA 定义和板端模块。[ISA](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/docs/isa.md) · [RTL 顶层](https://github.com/FeSens/openTPU/blob/d84db55712aba0d40811d7762cb052f05d55b7e5/rtl/top/otpu_slice.sv)
- 在线 Softmax 和 FlashAttention 提供运行中更新归一化状态及降低中间访存的方法。具体吞吐由本设计检查。[Online normalizer calculation for softmax](https://arxiv.org/abs/1805.02867) · [FlashAttention, NeurIPS 2022](https://proceedings.neurips.cc/paper_files/paper/2022/hash/67d57c32e20fd0a7a302cb81d36e40d5-Abstract.html)
- FlightLLM 提供 FPGA 片上激活及低精度映射的设计参考，模型、器件和存储系统采用各自实验条件。[FlightLLM, FPGA 2024](https://arxiv.org/abs/2401.03868)
- AMD 的器件手册用于核对 PS/PL DDR、BRAM 和 DSP48E2；Sommer 等的研究用于对照低精度打包的误差及修正成本。[UG1182](https://docs.amd.com/v/u/en-US/ug1182-zcu102-eval-bd) · [PG150](https://docs.amd.com/r/en-US/pg150-ultrascale-memory-ip) · [UG579](https://docs.amd.com/v/u/en-US/ug579-ultrascale-dsp) · [DSP‑Packing, FPL 2022](https://ieeexplore.ieee.org/abstract/document/10035188)

本次修订复查了固定版源码与原有真实权重试验，重新编译并校验了 INT8/FP4 的常量循环和矩阵有效读量，完成 FIFO/KV 容量算术复核和 1,320,720 组 DSP 整数算术对照。LFM3 的实际 DDR beat、PL DDR 接入、RTL 周期、布线后时序及功耗均待验证。历史综合、布线和板测数字来自 §2.1 链接中的 Qwen 构建。
