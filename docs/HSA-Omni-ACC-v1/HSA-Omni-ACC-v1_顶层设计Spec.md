# HSA-Omni-ACC-v1 顶层设计 Spec

**设计评审稿 · 2026-12-08 · 上位机 + AMD ZCU102（PS + PL）**

## 1. v1 目标和验收范围

用 **LiquidAI/LFM3-Omni-2B** 的真实权重，在 ZCU102 PL 跑通全部 24 层主干和文本词表投影。**上位机**处理交互、媒体输入、语音深度解码和 Codec。**PS**装载镜像、提交任务、管理会话并推进文本生成。**PL**执行主干计算，PS DDR 保存运行期权重和会话状态。

| 项目 | v1 约定 |
|---|---|
| 必验路径 | 文本→文本、文件语音→文本、文本→短语音。三条路径均须有 PL 执行记录。先跑通纯文本，再接音频输入和语音反馈。图像+文本→文本为可选，带声轨视频、实时麦克风、交错生成和工具执行后续评估。 |
| 模型及精度 | 官方 BF16 checkpoint `8a1db8d1217a2d50931d2b2e65038c9b362e2a83`，使用同版 `AutoProcessor`、`Lfm3OmniForConditionalGeneration` 和 `audio_tokenizer/`。初选 FP4 主干矩阵、INT8 LM Head、BF16 Embedding 和状态，按 §7 冻结。 [模型卡][M] · [固定配置][CFG] |
| 初始负载 | 单用户、batch 1、最多 1,024 个主干位置（含模板、媒体和生成）。文本用 32 和 128 个输入位置，各生成至少 8 步。音频用 1 s 和 4 s 的 16 kHz 单声道样例，含非整块尾部。短语音测至少 2 个有效帧及 EOS 或长度上限。实际位置数取 Processor 输出。 |
| 功能验收 | 记录 Processor 输出、三类层的边界张量、KV Cache（历史 K/V）、卷积历史、logits、token 和语音反馈。同一数值及打包格式下，ISA、RTL 与实板的可观察结果按 §7 对照。 |
| 性能验收 | 测文本首 token 延迟、prefill 吞吐、逐 token P50/P95，及语音首 PCM 延迟、帧间隔和 RTF（生成耗时 ÷ 音频时长）。分别报告输入可用和提交完成两个起点，并注明冷装载、热态及 I/O 范围。扩展版在同配置下须有可重复的端到端收益。 |

该方案基于单 slice OpenTPU。先建立可对照的复用版，再验证 ISA/RTL 裁剪和专用数据通路。本稿中的 Omni 容量为估算，性能待上板测量。

## 2. 模型与实际数据流

目标 checkpoint 为约 2.17B 的 Omni 版本，发布上下文上限为 32K，支持文本、图像、视频、16 kHz 音频输入，以及文本、24 kHz 语音和交错输出。部署范围见 §1。**Prefill** 批量处理输入位置并建立会话状态，**decode** 消费上一轮反馈并生成下一个 token 或语音帧。 [技术报告 §3–4、§10][R] · [配置][CFG] · [Omni 实现][OM]

```mermaid
flowchart LR
    T["文本"] --> E["模板、Tokenizer、Embedding"]
    A["16 kHz PCM"] --> AE["Log-Mel、因果语音编码、投影"]
    V["图像或视频"] --> VE["视觉编码、2x2 patch 合并、投影"]
    E --> P["按模板和时间戳合并 H=2048 输入"]
    AE --> P
    VE --> P
    P --> B["24 层主干 prefill / decode"]
    B <-->|"按会话读写"| S["全局 KV、滑窗 KV、短卷积历史"]
    B -->|"文本位置"| H["词表投影和 token 选择"]
    H -->|"文本 token"| O["Detokenizer"]
    H -->|"下一文本位置的嵌入"| B
    B -->|"语音位置的 hidden"| D["并行深度解码器"]
    D -->|"每帧 12 个码"| C["LiquidCodec 解码和 iSTFT"]
    D -->|"12 路码本嵌入求和，作为下一帧输入"| B
    C --> W["24 kHz PCM"]
```

| 子网 | 实现要点 |
|---|---|
| 语言主干 | 隐藏维度 2048，24 层均调用稠密 SwiGLU FFN，宽度 7680。混合子层为 13 层门控短卷积（核长 7）、5 层滑窗 GQA（窗口 256）和 6 层全局 GQA。Q/KV 头数 16/4，头宽 128。计算顺序按参考实现保留 Q/K RMSNorm、head gate 和 sandwich RMSNorm。 [配置][CFG] · [主干实现][LM] |
| 文本 | 词表 128,000，Embedding 和 LM Head 共享训练权重。输出是 128,000 个 logits，板端按块求 top-1，也可回传完整 logits 用于调试。 |
| 音频输入 | 16 kHz PCM → 128 维 log-Mel（窗长 25 ms，hop 10 ms）→ 三次 stride-2 下采样（stride 即步长）→ H=768 的 17 层因果编码器（10 层 k=3 卷积、7 层窗口 32 的注意力）→ `[T_audio,2048]`。约每 80 ms 对应一个主干位置。 |
| 视觉输入 | 宽度 1024 的视觉塔按输入分辨率生成可变数量的 token，再合并 2×2 patch 并投影至 2048。带声轨视频的采样和时间交织遵循 Processor。 [固定配置][CFG] · [Processor][PROC] |
| 语音输出 | 三层双向注意力深度解码器（H=1024）每帧三趟生成 12 路码，每码本 2,016 个音频码及 EOS 类。12 路码本嵌入聚合后回馈主干。LiquidCodec 经 iSTFT 输出 24 kHz PCM，名义 1,920 样本/帧，首尾遵循 Codec 缓冲。 [Omni 实现][OM] · [报告 §4.3–4.4][R] |

全局层只旋转 64 维，RoPE 频率指数的分母仍为 128。滑窗层旋转全头。短卷积按参考实现对三路投影门控，将门控后的卷积输入写回历史，再完成输出投影。状态布局见 §4.2。

## 3. 一次请求如何执行

| 顺序 | 执行位置和交接 | 数据与检查点 |
|---|---|---|
| 初始化 | PS 校验模型清单和设备能力，加载程序、权重并分配会话缓冲。 | 首次运行或换模型才装载。BF16 Embedding 表和 INT8 LM Head 来自同一套权重，记录两个布局及校验值。 |
| 整理输入 | PC 排模板和位置。纯文本发 token ID，PS 查 BF16 表。音频或可选图像由 PC 编码、投影和合并后发送。基础 ISA 路径由 PS 将输入行展开为 FP32。 | PC→PS 每个输入块传 ID 或 `[T,2048]` BF16 行（4 KiB/行）和位置。与 Processor 的 ID、标记、位置及投影对照。连续音频约 50 KiB/s 特征载荷。 |
| Prefill 与 decode | PS 发布输入和位置，PL 执行短卷积、滑窗/全局 GQA 和每层 FFN。 | 卷积三路投影 `[T,6144]`，Q `[T,16,128]`，K/V `[T,4,128]`，FFN 中间宽度 7680。层间优先复用 TMEM，状态经 PS DDR 跨步保存。首个输出从末有效输入位置取得。 |
| 文本分支 | PL 运行最终 norm、LM Head 和块内 `ARGMAX`。PS 按词表索引合并 top-1，识别 EOS 并查下一输入行。PC 解码 token。 | 生成反馈走板内，PC 每步接收 token ID、结束和计数。调试时可取 FP32 logits。并列规则见 §4.1。 |
| 语音分支 | PL 送出当前 `[1,2048]` hidden。PC 做深度解码、采样和 Codec，并回传聚合后的码本嵌入。PS 按帧号推进生成。 | 每帧两个方向各约 4 KiB BF16。播放可与后续计算重叠，下一主干步等待当前帧反馈。用 trace 确认纯语音路径能否跳过 LM Head。调试可用 FP32 对照。 |

PS 侧 NEON 仅作为格式展开或布局变换的候选，比较时计入 CPU Cache 同步和搬运。

```mermaid
flowchart LR
    PC["上位机：交互、Processor、音频/视觉、Codec"]
    subgraph Z["ZCU102"]
      PS["PS：运行队列、会话、DMA 映射、文本反馈"]
      DDR["PS DDR：驻留权重、程序、KV Cache、卷积历史、I/O 环"]
      CTRL["AXI-Lite 控制及 IRQ"]
      PL["PL：OpenTPU 单 slice 派生执行核"]
      PS <-->|"分配、发布、回收缓冲"| DDR
      PS <-->|"RUN / 完成与计数"| CTRL
      CTRL <-->|"命令 / 事件"| PL
      DDR <-->|"HP：程序、激活、权重、状态及写回"| PL
    end
    PC <-->|"带顺序号的请求、特征、token 或语音反馈"| PS
```

```mermaid
sequenceDiagram
    participant P as 上位机
    participant S as ZCU102 PS
    participant F as ZCU102 PL
    P->>S: BEGIN，指定输出模态并申请 session 与 epoch
    loop 每个可提交输入块
      P->>S: PREFILL，位置、有效长度、ID 或 BF16 行
      S->>F: 发布缓冲并启动，等待完成
      F-->>S: 状态更新与完成事件
    end
    P->>S: END_INPUT，最后有效位置及语音提示边界
    S->>F: 读取末输入位置的输出，按参考完成必要的模态提示步
    F-->>S: 首个 top-1 或语音 hidden
    loop 当前输出及后续反馈，直到 EOS 或上限
      alt 文本
        S-->>P: token ID 或 EOS
        S->>S: 板内查下一 token 的输入行
      else 语音
        S-->>P: frame_seq 和 hidden
        P->>P: 深度解码，采样并启动 PCM 解码
        P->>S: 同一 frame_seq 的反馈嵌入或 EOS
      end
      opt 未到结束条件
        S->>F: DECODE，消费当前反馈并推进位置
        F-->>S: 排空写回，返回下一个 top-1 或 hidden
      end
    end
    S-->>P: END 或 ERROR，附阶段计数
```

### 3.1 提交、可见性与恢复

| 事件 | 公共接口规则 |
|---|---|
| PC 提交 | 通过板载以太网传 `abi_version/session_id/epoch/seq/op/position/count/dtype/shape/stride/payload_bytes`，`buffer_id` 引用由 PS 校验并映射为 DMA 地址。首版每会话仅一个主机请求在途。请求内部允许多条 PL 指令在途。I/O 可双缓冲，槽按 `FREE → FILL → READY → RUN → DONE/ERR → FREE` 转移。队列满时 PC 等待，同一会话按 `seq` 去重。 |
| PS 启动 PL | 验证 DMA 描述符的 64 位地址、长度、窗口和对齐。跨 4 KiB 的 AXI 传输按边界拆 burst。PS 使数据和描述符对 PL 可见后再写 RUN。Linux 用 DMA 映射/同步，裸机用 clean/invalidate 与内存屏障。控制寄存器含能力及 build ID、指令/参数基址和长度、运行状态、完成号、错误和计数，偏移由板级接口 Spec 固定。 |
| PL 完成 | 各执行单元接收命令后返回 `accept`，在本地结果可读时返回 `done` 或报告错误。最终客户端可读完成由 Shell 发布，须等写回及 AXI 写响应排空，PS 执行 DMA 同步后再读结果。HALT 表示程序停止发射。 |
| 输入和反馈 | 语音输入先用文件模式，尾部掩码和 EOS 对照参考。`END_INPUT` 取末有效位置的输出，按参考处理语音提示位置。若已得到首输出，直接进入反馈阶段。语音回传须匹配 `frame_seq`，缺反馈时停在帧边界。流式输入须先验证增量编码和尾部 flush。 |
| 错误与恢复 | 分别上报 AXI/内存错误、超时与取消。排空或复位隔离后提升 `epoch` 并丢弃迟到数据。发生部分状态写入时废弃会话状态并重做 prefill。只有模型版本、完整已提交前缀和位置匹配时才跨轮复用状态。 |

## 4. PL 模块与存储

### 4.1 模块接口

```mermaid
flowchart LR
    AXIL["AXI-Lite / IRQ"] --> C["控制寄存器、运行与错误状态"]
    C --> SQ["Loader、IMEM 与精简 SEQ"]
    SQ <-->|"命令 / 接受与完成"| M["MXU + 片上权重 FIFO"]
    SQ <-->|"命令 / 接受与完成"| V["精简 VPU，可选专用短卷积"]
    SQ <-->|"命令 / 接受与完成"| Q["QUANT"]
    SQ <-->|"命令 / 接受与完成"| D["DMA LD / ST"]
    D -->|"装载程序"| SQ
    D <-->|"激活、历史和结果"| T["TMEM 工作区"]
    V <-->|"向量 / 归约 / 更新"| T
    T --> Q
    Q -->|"INT8 码值及尺度"| A["ACT RAM"]
    A --> M
    M -->|"FP32 分块输出"| T
    DDR["片外 PS DDR：权重与会话状态"] <-->|"HP，AXI burst 与响应"| AXI["DDR 访存仲裁 / AXI 桥"]
    D <-->|"LD / ST 事务"| AXI
    M <-->|"MM 发起权重 / 尺度读取"| AXI
    SQ -->|"写回排空后的完成 / 错误"| C
```

| 模块 | 输入 → 处理 → 输出 | 验收 |
|---|---|---|
| [SEQ/IMEM](../third_party/opentpu/rtl/seq/otpu_seq.sv) | `ISSUE_MODE` 独立选 0 串行、1 硬件记分牌、2 WAITC 窗口，B 默认 0，可选 1/2，其他模块裁剪不变。Loader 按模式写指令和参数。SEQ 取指、译码、执行短循环并向各单元发命令。单元回送接受、完成或错误。 | 验证寄存器别名、循环、背压、非法指令和等待规则，见 §6。 |
| [MXU](../third_party/opentpu/rtl/mxu/otpu_mxu.sv) | 读取权重/尺度流与 ACT RAM 激活，执行低比特解码、乘加、尺度恢复，向 TMEM 写 FP32 tile（分块张量）。 | 验证 `N=2048/6144/7680` 与尾块。词表 128,000 超过 `MM` 的 N 字段，分块后 `ARGMAX` 带全局索引。PS 合并相同最大值时选择最小索引。 |
| [VPU](../third_party/opentpu/rtl/vpu/otpu_vpu.sv) | 从 TMEM 读取按形状、stride 和掩码寻址的数据，执行门控、归约、旋转和残差，再写回 TMEM。候选 `CONV7_STEP` 走同组端口仲裁。 | 对照短卷积、两类 RoPE、softmax 和 RMSNorm 的边界值及最后一次写回。 |
| [QUANT](../third_party/opentpu/rtl/vpu/otpu_quant.sv) / ACT RAM | `QACT` 从 TMEM 读 FP32 tile，按 ACT RAM 行和块写 INT8 码、尺度与偏移。写完发布 MXU 可读。`QONCE` 首版关闭。 | 覆盖块边界、极值、舍入、背压及位宽。BF16 状态格式转换单独对照。 |
| [TMEM](../third_party/opentpu/rtl/mem/otpu_tmem.sv) | 各单元按地址请求读写，TMEM 按物理 bank（可独立访问的存储分区）仲裁，保留整组授予、固定读延迟和写掩码。重放随配置验证。 | 检查 bank 冲突、请求保持、读返回、写掩码和前进性。按资源与冲突测量确定端口和副本数。 |
| [DMA/SE](../third_party/opentpu/rtl/dma/otpu_dma.sv) | DMA 执行 `LD/ST`。MXU 自行发起权重和尺度读取，与 DMA 经板级访存路径仲裁。SE 和 `WAITW` 为裁剪候选，见 §6.2。 | 验证首尾、混合读写、回压、响应错误和 §3.1 的完成规则。 |
| [Shell/COLL](../third_party/opentpu/rtl/shell/) | PS 经 HPM→AXI-Lite 控制，PL 经单路 128-bit HP 访问 PS DDR。跨域用受约束的 AXI Clock Converter/异步 FIFO，复位按域同步释放，DDR ready 后才允许 LOAD/RUN。单 slice 裁剪跨 slice 联接。 | 核对 CDC、IRQ、错误恢复、WNS/WHS、脉宽和实测持续带宽。多路 HP 或 PL DDR 单独比较。 |

各单元共享同一 `target/ABI`。编译器与模拟器报告读写范围，RTL 断言检查每条已接受命令有对应完成或错误、背压时保持请求、无越界及无跨 `epoch` 写入。

### 4.2 专家缓存与存储位置

**Omni v1 无专家池、专家 Cache 或缺失回填。** 固定配置只有卷积、滑窗注意力和全局注意力三类主干层。参考 `Lfm3DecoderLayer` 固定调用 `Lfm3MLP`，门控属于注意力或稠密 FFN。上游 OpenTPU 的 Qwen3.6-35B-A3B 可用主机 `ExpertServer` 给板载 DDR 的专家槽回填，设备端通过 mailbox 和 `WAITW` 等待发布。该模式仅用于相应 MoE 部署。 [模型配置][CFG] · [主干代码][LM] · [上游专家流送说明](../third_party/opentpu/docs/offload.md) · [ExpertServer](../third_party/opentpu/opentpu/host/offload.py)

| 存储 | 物理位置与内容 | 管理和更新 | 生命周期 |
|---|---|---|---|
| 驻留权重 | 片外 PS DDR。打包的主干矩阵、尺度、LM Head 和 Embedding 表。 | PS 按模型清单装载，MXU 通过 HP 取流。 | 同版模型跨请求复用，切换资产时重装。 |
| MXU 权重／尺度 FIFO | PL 片上。当前 `MM` 的权重块和尺度。 | MXU 控制预取、消费和回压。同一条 `MM` 可为多组激活 replay 当前权重块，最后一组用完后释放。 | 随 `MM` 流推进，无跨指令驻留目录。 [MXU RTL](../third_party/opentpu/rtl/mxu/otpu_mxu.sv) |
| TMEM | PL 片上。FP32 激活、中间结果和当前状态块。 | 编译器分配地址和活跃区间，硬件仲裁读写。 | 按 tile 或指令链复用。后续计算按需从 PS DDR 重新读入状态。 |
| ACT RAM | PL 片上。INT8 激活码、尺度与子块偏移。 | `QACT` 写入，MXU 按行、块读取。 | 保留到依赖的 `MM` 消费结束，随后可覆盖。 [ACT RAM RTL](../third_party/opentpu/rtl/mem/otpu_actram.sv) |
| KV Cache | 片外 PS DDR。注意力所需的历史 K/V。 | PL 按位置写入，全局按绝对位置增长，滑窗按环游标覆盖。PL 在 TMEM 暂存当前块。 | 跨步保留，跨轮与失效规则见 §3.1。 |
| 短卷积历史 | 片外 PS DDR。各卷积层已门控的输入历史。 | PL 随已提交位置更新环槽。PS 管理会话的绝对位置、有效长度和环游标。 | 与会话绑定，错误或前缀失配时清理。 |

**v1 也未定义跨 `MM` 的 PL 权重 Cache。** 权重按地址从 PS DDR 取流，片上 FIFO 用于搬运重叠和单指令复用。若实测发现相邻块重复读相同权重，可评估按 `模型版本／层／矩阵／tile` 标记的驻留表，优先测试可跨多个 prefill tile 复用的权重块。用实际 trace 比较命中率、节省的 DDR 字节、端到端 P50/P95 及 BRAM 和时序代价，再决定是否立项。首版 PL DDR 预留，`ICACHE` 关闭。

## 5. 资源、容量及性能预算

### 5.1 资产和内存分配

ZCU102（`XCZU9EG-2FFVB1156E`）配有 4 GiB PS DDR 和 512 MiB PL DDR。器件约 274,080 LUT、2,520 DSP、32.1 Mbit BRAM。首版容量按 PS DDR 的实际可分配窗口核算，PL DDR 单独评估。 [板卡手册][UG] · [器件规格][DS] · [高地址实板对照](HSA-MoE-ACC-v1_项目进展与实验记录.md#exp-011-复位后-opentpu-实板验收)

固定版 `model.safetensors` 为 **4,333,941,640 B**，超过 PS DDR 标称容量。BF16 源张量大小取 Safetensors 文件头中的偏移差，Codec 为独立资产。 [checkpoint 文件][WF] · [Codec 资产][CODEC]

| 资产 | 源体积 | v1 放置及转换 |
|---|---:|---|
| 共享语言主干含 tied 词表 | 3,297.43 MiB | 压缩矩阵及 BF16 查表放 PS DDR，PC 保留官方参考权重 |
| 语音编码器与投影 | 208.86 + 11.01 MiB | PC，包含前端入流与 Encoder 状态 |
| 语音深度解码器与反馈码本表 | 160.02 + 94.55 MiB | PC，按当前帧执行。每次只回传聚合后的反馈行 |
| 视觉塔与投影 | 313.20 + 48.02 MiB | PC，启用视觉选项后加载 |
| LiquidCodec | 独立 BF16 文件约 147 MB | PC，另计运行缓冲与播放队列 |

| PS DDR 分区 | 初始估算/封顶 | 计算和验证 |
|---|---:|---|
| 主干非词表、文本头、Embedding 查表 | 1,449.36 MiB 裸数据估算 | `(3,457,603,072−524,288,000)/4` B 为非词表全部按 4 bit 的等价量，另加 262,144,000 B INT8 head 与 524,288,000 B BF16 查表。小向量保持高精度，计入下一行差额。查表副本不按每 token 全读。 |
| 尺度、高精度差额、布局与对齐 | 128 MiB 预留 | 以 packer 清单核对每个张量的 payload、尺度、偏移及 padding。以 `D=128, WG=1` 的 FP4 为例，仅块元数据约为每 128 元素 4 B，另有行头。量化候选变化后重算。 |
| KV Cache 与卷积历史（Tctx=1024） | 16 MiB 预留 | BF16 KV=`2×4×128×2×(6×1024+5×256)` B＝14.5 MiB。卷积预留 7 槽为 364 KiB，参考仅用 6 历史项时实占 312 KiB。逐层另记游标。FP32 功能回退预留 32 MiB。 |
| 激活及中间张量 | 64 MiB 预留 | 起步 tile M≤8、ping-pong 工作区、QKV 及归约临时量。以张量活跃区间编译结果核对峰值和别名。 |
| 程序及控制、I/O 环 | 32 MiB 预留 | 程序、可选等待项、描述符、媒体嵌入块、调试 logits、计数。独立记录逻辑地址及生命周期。 |
| DMA bounce 区和窗口余量 | 128 MiB 预留 | 预留对齐、传输分块与回退。Linux、保留内存和不可用地址先从板级容量扣除。 |
| 合计 | 约 1,817 MiB（1.77 GiB） | 估算，须能装入实测可分配窗口。也要验证低位逻辑 offset 到高位 DMA 地址的加法无跨界。 |

BF16 状态需单独定义转换和舍入。首轮功能验证可用 FP32 和 `LD/ST`，对照实验固定状态格式。`QST` 的 INT8 布局与 `DSTEP/STREAM` 的 ST16 各有独立语义。TMEM 初配 32K 个 32 位字（逻辑 128 KiB），M≤8。一个 `8×2048` FP32 tile 占 64 KiB，双缓冲时需要复用活跃区间或继续分块，为尺度和结果留空间。实际 BRAM 按 bank、位宽、端口和副本映射后统计。

### 5.2 瓶颈模型与实测判据

| 阶段 | 主要成本与检查 |
|---|---|
| Prefill | 按输入块复用权重，比较逐 token 和分块的 MXU 利用率、激活/KV 写入与媒体前端耗时。 |
| 文本 decode | batch 1 每步按扫描主干和全词表估算，FP4 主干与 INT8 头约读 0.995 GB 裸码。128-bit HP 若工作在 150 MHz，接口上限 2.4 GB/s，对应约 0.41 s/步的理想传输下限，另计尺度、状态和等待。 |
| 语音 decode | 若跳过文本头，每帧约读 0.733 GB 裸码。按 12.5 帧/s 估算需 9.17 GB/s，另计状态和上位机反馈。v1 验收短语音闭环及 RTF，实时生成列入后续。 |

每 tile 计算时间可用 `M×N×K ÷（每周期 MAC 数 × f × 利用率）` 估算，传输时间按有效字节除以实测带宽。能充分重叠的段取较大值，再计启动、尾部和依赖等待。记录各阶段周期、DDR 字节、MXU 忙/空载、DMA 等待、TMEM 回压、队列空满及 PC–PS 往返，报告重叠周期和端到端墙钟。G4 至少做 10 次热态重复并保存冷启动样例，记录实现时钟和资源。复用版与精简版使用同精度及同放置，另保留官方软件参考耗时。

## 6. ISA 裁剪与专用指令

### 6.1 方案选择与兼容

| 方案 | 执行与成本 | 本版安排 |
|---|---|---|
| 单 slice OpenTPU 复用 | 保留 256-bit、上游发射窗口和 WAITC/scoreboard。可直接继承数值模型，广端口 TMEM、等待项存储和通用控制占用资源 | 建立 G1/G2 的性能和功能基线 |
| 256-bit 模型子集 | 保留所选 opcode 的布局、立即数和数值约定，删除已证无用的算子模式。先用顺序发射与写回屏障形成可调试版，再用定长预取及双缓冲改善重叠 | **首选 v1**。若关键路径显示缺乏重叠，恢复经验证的 WAITC 能力，按 workload 对照 |
| 紧凑描述符与融合算子 | 例如每 tile 的版本化描述符引用预定义形状和权重表，可缩小程序总线流量。需重写打包、模拟、解码及完成追踪，并处理块边界、尾项和故障恢复 | 仅在取指/发射占关键路径且有整网收益时立项，独立 ABI |

沿用 **8 个 32 位小端字、256 位**。顺序版在前一条指令结果可见后发射后继指令，仅在独立区间内部预取。若测得发射成为瓶颈，可恢复上游 `WAITC`，由编译器按 `footprint`（指令实际访问的地址范围）生成旁带等待项。程序头记录 ABI、能力、`D/WG`、格式、地址映射和等待模式。旧镜像需通过上述条件及容量检查，常规流程重新编译和打包。 [上游 ISA](../third_party/opentpu/docs/isa.md) · [RTL 译码](../third_party/opentpu/rtl/top/otpu_pkg.sv)

### 6.2 指令保留、裁剪与覆盖证据

| 上游族 | Omni 用途与处理 | 替代、影响及验证 |
|---|---|---|
| NOP/HALT，LI/ADDI/LOOP | 保留基础控制和循环。关闭 HALT CHAIN、ICACHE | PS 分阶段提交。验证空循环、长程序和非法地址，测装载及启动开销 |
| LD/ST | 保留 DMA 搬运 | 按 §3.1 验证完成。覆盖高位地址、对齐、byte-enable 和最长 burst |
| WAITW/RLD | 候选裁剪。Omni 的稠密权重由 PS 预装，专家回填路径关闭。PS 提交 position 和 shape | 按 trace 核对是否还有别的轮询用途和动态寻址。若位置、查表或同步仍用 RLD，保留 TMEM→SEQ 路径 |
| MM/QACT | 保留所需 INT8/FP4 权重、INT8 激活、FP32 尺度/结果语义。初选 `D=128, WG=1`，关闭 PAIR 和拆分精度实验路径 | Q/K/V、SwiGLU、卷积投影、头逐种实测形状与尾块。能接受更大 `WG` 前先核对权重布局和数据带宽。精度不达标时同布局可保留 INT8 权重路径 |
| QST/LDA | QST 在采纳 INT8 KV 或打包写回时保留对应模式。初始 FP32 状态走 LD/ST。BF16 状态由确定性格式转换解决。关闭 `LDA/QONCE` 和 QST 分组变体作候选 | G1 固定 KV 精度并验证 K/V 更新、转换、对齐、片上容量。新增 BF16 转换契约必须入编码器、模拟和 RTL 验证范围 |
| VOP | 保留 ADD/SUB/MUL、MAX/MIN、COPY/FILL、必要的 EXP2/RECIP/RSQRT、RSUM/RSSQ、RMAX、ARGMAX。RDOT/MAC、EXP2SUB 按 attention 与 conv 的 lowering 决定，MAC 有无由 `VMAC` 配置决定。SiLU/sigmoid 首版用 MUL、EXP2、ADD、RECIP 和可选末次 MUL | 窗口 mask、RoPE、门控、归约、tail 和 top-1 拼接均需覆盖。OUTER、LOG2、可选 `VSIG` 等模式由 trace 和资源评估决定。保持同一归约和舍入时，可用逐位 Golden 验证 |
| DSTEP/STREAM（0x12/0x13） | 计划裁剪 DeltaNet/状态流子集。LFM3 的 7-tap 短卷积保留独立的环形历史 | 用 LD/ST+VOP 验证连续更新、首尾和跨轮，确认 VPU 共享路径无需 SE 后再裁剪 |
| BAR/GATHER/COLL | S=1 下跨 slice 路径计划裁剪 | 编译器拒绝多 slice 程序。用混合指令验证顺序发射或显式等待。RLD 单独评估 |

上游 [`lfm2.py`](../third_party/opentpu/opentpu/llm/lfm2.py) 的 `Spec.from_hf` 将 `full_attention` 以外的层映射为 conv。LFM3 适配须分别识别 `conv/sliding_attention/full_attention`，遇到未知层直接报错。复用卷积、attention 与量化内核，补窗口、RoPE、head gate、sandwich norm 和语音调度。Omni 尚无实际指令 trace。G1/G2 汇总三条路径的 `op/func/flags`、形状、状态地址范围和执行次数，再确认裁剪项。

### 6.3 编码、读写范围和完成

`w0[7:0]` 为 opcode，`[11:8]`、`[15:12]`、`[19:16]`、`[23:20]` 依次为 `ra/rb/rc/rd`，`[31:24]` 为 flags。`R[a]` 表示寄存器值，`w1…w7` 的含义随 opcode 变化。TMEM 地址单位为 32 位字，DDR 地址及权重行 stride 以字节计，ACT 以行和量化块寻址。以下是首选子集的编译与 RTL 契约。可选模式只有构建能力和程序清单都声明时才可使用。

| 指令 | 字段、范围与数值 | 依赖与完成 |
|---|---|---|
| NOP、HALT、LI、ADDI、LOOP | NOP/HALT 无数据操作，HALT 的 CHAIN flag 为零。LI/ADDI 写 `R[rd]`，常量为 `{w2,w1}` 按 `AW` 截断，ADDI 的源为 `R[ra]`。LOOP 接下 `w1` 条指令作为体，次数 `R[ra]+w2`，遵守原嵌套约束 | SEQ 寄存器写入或 PC 更新后提交。停机状态与 DDR 结果可读分别报告，RUN 完成须满足写排空 |
| LD、ST | `R[ra]+w1` 为 DDR 起址，`R[rb]+w2` 为 TMEM 起址，传 `w3` 个 32 位字。起址与有效范围按原 ISA 检查。DDR 按 4 B 步进，TMEM 每次增一个字，尾部只更新有效字节/字 | LD 写区不得与尚未完成的读写冲突，最后一个有效 TMEM 字可读后完成。ST 源区直到最后一拍消费前不可覆写，就绪事件涵盖 DDR 写响应 |
| QACT | `R[ra]+w1` 指向 FP32 输入，`w2` 从低到高定义 `rows[7:0]`、`ab[7:0]`、`KB[15:0]`，`w3` 是 TMEM 行 stride。每行读 `KB×D` 字，写 ACT 块 `[ab, ab+KB)` 的 INT8 码、行尺度及子块偏移。按需求保留 `ROW/CSCALE/RSCALE`，后两者的尺度向量取 `w4/w5` 指定的 TMEM 地址 | 所有 ACT 码和尺度提交后，MM 方可使用对应块。同一个 MM 消费的块遵守上游激活尺度一致性约束 |
| MM | `R[ra]+w1` 为 DDR 权重，`R[rb]+w2` 为 DDR 尺度，`R[rc]+w3` 为 TMEM 结果。`w4` 打包 `N[15:0],KB[7:0],k0[7:0]`，`w5` 为 DDR 权重行 stride。`w6` 打包结果行 stride、`M` 和 ACT 起始块 `ab`，位宽依次为 16、8、8。`w7` 为 DDR 尺度行 stride。基础 `WF=0` INT8 或 `WF=2` FP4，按 trace 保留 `UNIT/ACC/RMAX/ASCALE/RSC` 所需模式。按各 flag 校核 DDR、ACT 和 TMEM 活跃区，MXU 以整数累加和 FP32 epilogue 输出 `M×N` tile | 等待激活、尺度和依赖地址就绪。若读旧输出或写附加行最大值，将该区纳入 footprint。drain 最后有效写提交后完成 |
| VOP | `R[ra]+w1`、`R[rb]+w2`、`R[rc]+w3` 对应 TMEM 输出、A、B。`w4` 低/高半字为行数/列数，`w5` 低/高半字为输出/A 的行 stride。`w6` 低半字为 B 的 stride，高部为 `func` 与广播 `bmode`。`R[rd]+w7` 通常为 FP32 立即数，ARGMAX 用作有符号索引基址。写范围按逐元素、每行一个归约值或每行两个 ARGMAX 字划分 | 归约及复合函数用上游舍入和 NaN/并列规则。按 `func/bmode` 排除不读的操作数并处理原地别名，最后结果可读后完成 |

**FP4 投影块示例**（`D=128, M=1, N=128, K=2048`）

1. `LD w3=2048`。从 DDR 读 8,192 B 至 `TMEM[0..2047]`。
2. `QACT w2=0x00100001, w3=2048`。写 ACT RAM 第 0 行的 16 个块。
3. `MM w4=0x00100080, w6=0x00010080, flags=0x20`。按打包清单填 `w5,w7`，输出可放 `TMEM[2048]` 起的 128 个字。
4. `VOP ARGMAX` 写最大值和全局词表索引两个字，该词表分块的起始索引作基址。`ST` 回写 8 B，HALT 后按 §3.1 等待结果可读。首轮以真实权重切片对照。

### 6.4 主干指令链与扩展门槛

下方是主干单个卷积位置的候选指令序列。`x` 为 TMEM 中的 FP32 行，权重与历史在 DDR，激活码与尺度在 ACT。

```text
LD x → VOP RMSNorm 序列 → QACT → MM(W_in, 6144×2048)
→ VOP MUL(B,x̃) → LD 环形历史 → 7-tap MUL/ADD + ST 更新历史
→ VOP MUL(C,z) → QACT → MM(W_out,2048×2048) → RMSNorm/残差
→ RMSNorm → QACT → MM gate/up → SiLU×up → QACT → MM down → RMSNorm/残差
```

在实际编译中按 2048/6144/7680 的活跃区和 stride 做分块。DDR 中每个块起址、步长与尺度遵循所选 MM 打包格式，输出 TMEM stride 以字计。注意力层替换中间段为 QKV→Q/K 归一化→RoPE→KV 写入及有因果 mask 的分块读→head gate→输出投影。整段依次接最后位置的词表投影或语音 hidden 输出，PS 在提交成功后更新会话 position。

| 候选变化 | 起点与优先级 | 新数据流、代价及验证 |
|---|---|---|
| MXU 权重预取、权重布局与 LM Head drain | 首轮优先测。若 decode 受 DDR/空泡主导，先在现有 MM 语义下改 RTL | DDR→双缓冲→MXU，按实际 M=1 或小块调阵列及包宽。避开重复读和低效率突发。比对矩阵数值、实际字节、周期、实现时钟和资源。若仅吞吐变化，沿用 ISA |
| `CONV7_STEP`（拟议） | 候选专用单元。以 VOP 七 tap 加载、读写状态为参考。只有取消的中间搬运位于关键路径且能在预算内实现才纳入 | 选择 `VOP` 类下的专用数据通路，命令含输入/门控/输出 TMEM 字地址、历史 DDR 偏移或槽、宽度/stride、有效 token、游标和 reset flag。读写 footprint 含环槽全部涉及区。最后一条结果和更新状态可见后 done。数值顺序对照原 VOP，覆盖空前缀、环绕及重置。编码待分配 |
| RMSNorm + QACT 融合 | 先测 VPU→TMEM→QUANT 往返、短行等待和 ACT 资源 | 若能保持原语义，优先内部转发。显式融合时定义 γ/ε、归约顺序、行/块尺度、可否原地及量化误差。VPU/QUANT 发射与完成语义必须明确，保留普通序列 |
| 在线 Attention 归一化/语音数据通路 | 在长 prefill/阶段计数证明为瓶颈后评审 | Attention 保留局部/全局 mask、块最大值和增量修正。语音优先减少往返，再评估深度解码器部分下沉。提前发送 PCM 无法消除上一帧码本反馈的依赖 |

G3 先测权重流与短卷积融合。保留普通序列作为回归对照。新增编码须更新打包、编译、功能模拟、能力发现、RTL 译码、footprint、完成事件与负测试。独立发射须测清 WAITC 索引及端口代价。

## 7. 实施与验收

| 节点 | 交付与通过条件 | 首查位置 |
|---|---|---|
| G1 软件参考 | 软件组固定模型、参考环境和真实权重，跑通三条路径。导出 Processor、RoPE、两类 KV、卷积历史、文本及音频帧 trace。板级组核对打包清单、DDR 可分配区、板内和 PC–PS 带宽。 | 从模板、dtype、权重布局和真实采样路径查起。 |
| G2 精简 ISA | 编译与验证组输出覆盖表、指令镜像和 Golden。覆盖三条路径和三类层，检查参数、地址、依赖和非法配置。确认无合法入口后裁剪。 | 用 G1 状态和位置对照每条指令的读写。 |
| G3 RTL 与最小上板 | RTL、Shell 和验证组依次验 build ID、装载、高地址、`LD/ST`、单算子、三类层和连续状态。覆盖 4 KiB 边界、回压、错序、异常复位和过期反馈。交资源、时序和瓶颈计数。 | 先排查 AXI 响应、CDC 和 CPU Cache 同步，再定位数值规则。 |
| G4 系统与性能 | 系统组交镜像/bitstream、脚本、数据集和原始记录。真实权重跑通三条全层路径，语音连续反馈至少两帧并验证正常收尾和取消。计数证明 PL 执行。按 §5.2 比较复用、精简、扩展版。 | 分开测 PC、传输、PS、PL 与结果回送，定位关键耗时。 |

- **数值等价。** 比较权重/尺度、可见状态、写回张量和 token。相同格式逐位一致，差异须由 ISA 语义明确允许。记录首个偏差的位置、长度和 mask。采样固定随机数流，深度解码逐趟核对码本和 EOS。
- **量化准入。** G1 冻结至少 32 个文本及音频样例、每条至少 8 个 teacher-forced 位置。记录 logit 最大绝对误差、余弦、top-1 一致率、CER/WER、短语音回听和转录。拟定门限为 top-1 ≥95%、相对 BF16 的 CER/WER 绝对增量 ≤2 个百分点、固定短例无异常。若回退 INT8/FP32，重算容量并重测性能。
- **性能准入。** 同板卡、输入和精度对比，P50 收益应超过重复运行波动，P95 满足预先约定的退化上限，资源和时序通过。后续实时判据为连续时段 `RTF ≤ 1` 且播放无欠载。

## 8. 待冻结决策

| 决策 | 当前建议 | 冻结依据和责任 |
|---|---|---|
| 模型身份及软件参考 | 身份和候选 revision 已核实，固定该版 BF16 与同版 Codec | 软件组在 G1 校验正式下载 hash、依赖与真实推理 trace，记录与开发机缓存区别 |
| v1 模态和负载 | 批量 1，1,024 位置，文本与文件语音作为输入，验收文本与短语音输出 | 真实样本、跨帧时间和误差线由系统/模型组确认。图像及实时输入单独立项 |
| 权重、状态与数值 | FP4 通用矩阵、INT8 头，候选 BF16 KV/历史和板内 BF16 查表 | 质量对照、实际 packed manifest、转换和状态预测试。若改权重精度，重做 DDR 容量和性能预算 |
| PS/PL DDR 分配 | HP 单路和 PS DDR 起步，控制和数据接口独立 | 板级组发布实际窗口、地址宽度、可分配量、时钟、读写和并发带宽。PL DDR 高效复用经微基准验证后启用 |
| ISA 兼容和发射 | 256-bit 子集与原数值对照。顺序版先通过，WAITC 按实测恢复 | G2 的 opcode/子功能覆盖、程序长度与访存依赖。G3 对照实现时钟、BRAM 和发射停顿 |
| 首个专用单元 | 候选短卷积融合或归一化/量化通路。先排除权重搬运主导导致的收益上限 | 由 G3 板端计数确定，交字段、数据流、依赖、异常、Golden 向量及回退设计。G4 用实际端到端结果评审 |

## 9. 证据入口

- 核对分支 `docs/v1-top-level-spec`，HEAD `c0913da3de8ecd28e11970b1d1a7ac526f120d6f`。OpenTPU 导入版 `d84db55712aba0d40811d7762cb052f05d55b7e5`，Git 子树 `3c0f989c5f3ab1375471638537dc1801c34d47cc`。 [Qwen 实板记录](HSA-MoE-ACC-v1_项目进展与实验记录.md#exp-013-zcu102-qwen36-35b-a3b-完整文本推理) · [现有 ISA Spec](HSA-MoE-ACC-v1_ISA指令集架构Spec.md)
- 模型身份、结构、权重和推理实现见 [官方模型卡][M] · [技术报告][R] · [固定权重树][W] · [配置][CFG] · [主干实现][LM] · [Omni 实现][OM] · [Processor][PROC]。模型许可证以该 revision 的 [LICENSE][LIC] 为准。
- OpenTPU 的源码入口包括 [ISA](../third_party/opentpu/docs/isa.md) · [编码器](../third_party/opentpu/opentpu/isa.py) · [编译器](../third_party/opentpu/opentpu/compiler.py) · [ISA 参考](../third_party/opentpu/opentpu/isasim.py) · [WAITC](../third_party/opentpu/opentpu/waits.py) · [RTL slice](../third_party/opentpu/rtl/top/otpu_slice.sv) · [ISA 测试](../third_party/opentpu/tests/test_isa.py) · [量化测试](../third_party/opentpu/tests/test_mx.py) · [targets](../third_party/opentpu/targets/)。
- 板级资料见 [AMD UG1182][UG] · [器件 DS891][DS] · [Zynq UltraScale+ TRM][TRM]。

[M]: https://huggingface.co/LiquidAI/LFM3-Omni-2B
[R]: https://arxiv.org/html/2612.00514v1
[W]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/tree/8a1db8d1217a2d50931d2b2e65038c9b362e2a83
[CFG]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/blob/8a1db8d1217a2d50931d2b2e65038c9b362e2a83/config.json
[LM]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/blob/8a1db8d1217a2d50931d2b2e65038c9b362e2a83/modeling_lfm3.py
[OM]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/blob/8a1db8d1217a2d50931d2b2e65038c9b362e2a83/modeling_lfm3_omni.py
[PROC]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/blob/8a1db8d1217a2d50931d2b2e65038c9b362e2a83/processing_lfm3_omni.py
[WF]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/blob/8a1db8d1217a2d50931d2b2e65038c9b362e2a83/model.safetensors
[CODEC]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/tree/8a1db8d1217a2d50931d2b2e65038c9b362e2a83/audio_tokenizer
[LIC]: https://huggingface.co/LiquidAI/LFM3-Omni-2B/blob/8a1db8d1217a2d50931d2b2e65038c9b362e2a83/LICENSE
[UG]: https://docs.amd.com/api/khub/documents/rt6tROKcAceWoROXFPMY5w/content
[DS]: https://docs.amd.com/api/khub/documents/sbPbXcMUiRSJ2O5STvuGNQ/content
[TRM]: https://docs.amd.com/r/en-US/ug1085-zynq-ultrascale-trm/Functional-Description

## B 首轮接口冻结（2026-12-29 升级至 Profile B-v2 · 园区演示对齐）

> 建议统一采用 **Profile B-v2（64K TMEM / 64K IMEM / 双 HP）**，以 **`ISSUE_MODE=0` + W8 全词表** 作首次功能联调，面向 **`campus-sim` 园区演示** 切换至 **`ISSUE_MODE=1/2` + `mixed-attn` FP4 + 选择性子词表 LM Head + PS 侧 GBNF 掩码**。

以[公共接口冻结 P0](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md#p0-contract)与[园区演示四端对齐 Spec](HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)为准，机读基线见 [configs/hsa-omni-b-campus.json](../../configs/hsa-omni-b-campus.json)。以下 2026-12-29 修订优先于上文早期估算与候选项：

- **演示范围收敛**：Demo v1 聚焦 `campus-sim` 园区纯文本三场景（巡检/物流/多轮取消）+ 网页实时 FPGA 遥测，使用原版权重（锁定 `model.safetensors` SHA-256 `76c0ec2c...`）；图像闭环、文件语音输入、语音深度解码与 R2 微调移入 Demo v2。
- **硬件与存储修订**：TMEM 由初配 32K 扩回 **64K 字（256 KiB）**，IMEM 扩至 **64K 字（8,192 条指令）**，外存由单 HP 升级为 **双 128-bit HP（280 MHz 目标起步）**，继续保持单 slice、无 SE/COLL/ICACHE/CHAIN 裁剪。
- **状态与输出修订**：KV 与卷积状态统一沿用 **INT8 KV（`QST`）+ FP32 尺度 + FP32 卷积历史**，不再推进未定义的 BF16 状态格式；园区演示使用选择性子词表 LM Head（`selective_70` / `subvocab_512`）配合 PS 逐步 GBNF 掩码与 560 KiB 迷你嵌入表（无需恢复 `RLD`）。
- **FRZ-001～009**：Shell 负责验收装载清单与排空，PS 负责缓冲可见性；仅在本轮 HALTED、读写及前端排空且无错时发布成功。先通过 `VARIANT=0` 上游包装层尽快上板打通闭环，再逐模块替换为自研 `VARIANT=1`。
