# LFM3-Omni-2B 在 ZCU102 上的推测解码设计 Spec · v1

**设计评审稿 · 2026-12-17 · E4 默认关闭 · 未冻结、未签核**

[1 范围](#s1) · [2 算法契约](#s2) · [3 候选架构](#s3) · [4 系统协议](#s4) · [5 算法验证](#s5) · [6 编译与 ISA 模拟器](#s6) · [7 模块改造](#s7) · [8 TMEM 专项](#s8) · [9 状态事务](#s9) · [10 性能与风险](#s10) · [11 验证与准入](#s11) · [12 实施与优化](#s12) · [13 待冻结项](#s13)

**本稿定义后续设计和验证需求，不表示推测解码已经实现。** 首轮只研究 PC/PS 链式 draft、单 Target 多行 Verify、贪心比较和协议层两阶段提交。随机采样、板载 draft、树状验证和专用指令均不属于首版必交付项。LFM3 实板验收尚未完成，不能由历史 Qwen/LFM2 的 MTP 结果推出 LFM3 的功能、速度、资源或功耗结论（S2:7、S2:29-37；MTP:1-24）。

| 标记 | 含义 |
|---|---|
| 【源码事实】 | 本次直接读取 OpenTPU RTL、Python 或 testbench 所得，附文件及行号 |
| 【继承约束】 | 顶层或模块 Spec 已规定的行为；是否已有目标板验收证据另列 |
| 【新增设计】 | 本稿提出的 E4 契约，需评审、建模和实现 |
| 【待验证】 | 必须经软件、ISA、RTL 或板级试验确认的事项 |
| 【待冻结】 | 会改变接口、状态、数值、性能或验收且尚未决定的事项 |

<a id="s1"></a>
## 1. 文档定位、证据与范围

### 1.1 E4 与既有工作的关系

| 项目 | 可复用内容 | 不能继承为已验证结论 | E4 新增工作 |
|---|---|---|---|
| E1 程序常驻 | ARG、动态 LOOP、程序/WAITC 成对装载、映像身份管理（S2:52-97、S2:458-474） | 单行常驻原型不等于 n=2/4 Verify 可装载 | Verify、可选 Commit 程序及参数域；减少逐轮 LOAD |
| E2 混合 FP4 | W8/W4F 格式、权重流、普通 W4F 和 PAIR 条件（S2:100-132、S2:650-654） | 单行 FP4 带宽或 PAIR 收益不能外推到多行 | 按 M=n 检查普通 W4F/PAIR，独立核算质量和数值顺序 |
| E3 多行 Prefill | 投影/FFN 多行权重复用、组内卷积历史、多行注意力（S2:135-147） | E3 只对末有效行做 LM Head，且仍是待验候选 | 每行 LM Head/ARGMAX、speculative 状态、接受长度和提交 |
| OpenTPU MTP | 多行 Verify、逐行 sink、接受/提交、位置式 KV 和状态槽的研究路径（MTP:108-257；MTPY:81-145、MTPY:338-370） | Qwen/LFM2 的模型、DSTEP、环形状态和板测不属于 LFM3 | 移植语义，不照搬模型特定布局、周期或加速比 |
| 单行 Decode | 已定义的 24 层算子顺序、KV/卷积状态和输出 ABI | 单行的完成即提交不适合多行拒绝 | 始终保留 n=1 的非推测回退 |

【继承约束】目标配置为单 slice、`D=128、MCOLS=4、LANES=8、WG=1、ACT_ROWS=16、ACT_BLOCKS=128、TMEM_WORDS=65536`，IMEM 最多 4,096 条指令；双 HP 访问同一 PS DDR，首期位置预算为 128（S2:23-27、S2:302-345）。原有单行贪心程序的静态容量和 TMEM 余量已经很小，E4 必须先试编，不能假定多行程序可直接装入（S2:338-345；AUDIT:80-90）。

### 1.2 首版目标与非目标

**Must-Have**

1. 建立串行 Target Golden 和 E4-A 串行推测参考，证明贪心输出、提交状态和停止行为一致。
2. 建立 E4-B 多行功能 ISA 原型，优先 `(γ,n)=(1,2)、(3,4)`，验证多行权重复用和逐行 Target 决策。
3. 定义并验证 `VERIFY_DONE → DECIDE → COMMIT` 两阶段协议；拒绝后缀不得成为已提交上下文。
4. 保持现有算子数值顺序、每行绝对位置、两套 RoPE、逐行因果掩码及 KV/卷积状态语义。
5. 保留 `n=1`、无 draft、容量不足、能力不符或性能不达标时的单行 Decode 回退。

**Should-Have**

- 评估 n-gram、蒸馏小模型和提前退出 draft 的接受长度、成本及文本域敏感性。
- 比较全量 logits、PL 块内 ARGMAX＋PS 全局合并、全设备贪心三种输出 ABI。
- 形成 TMEM/ACT/IMEM/DDR/Host 计数及端到端性能模型。

**Non-Goals**

- 首版不实现板载 draft 引擎、树状 Verify、Medusa/EAGLE、通用随机 draft、硬件 RNG 或新操作码。
- 不用 TMEM 保存跨轮 KV、卷积 checkpoint 或 Draft 会话状态。
- 不在缺少真实 RTL 时序证据时宣称 cycle-accurate，不虚构 LUT/DSP/BRAM/Fmax/功耗。

### 1.3 证据限制

本次源仓库中未找到顶层文档所引用的部分 `_spec_work/lfm3_omni_isa` 和 `_spec_work/zcu102-live` 文件。相关 LFM3 适配状态只按 Spec_v2 和评审文档登记，未视为本次独立源码复核。OpenTPU 的 `isasim.py`、编译器、多行算子、TMEM RTL、`tb_tmem.sv` 和 MTP 实现均已直接读取；其实证范围仅属于各自模型和配置。

### 1.4 当前工作聚焦与推进优先级

【新增设计】**当前主线是“算法验证 → 功能 ISA 模拟器 → 状态事务验证”，E4 新增 RTL 设计暂缓。** 现有单行 RTL 的基线验证可以并行推进，但不得与 E4 新增硬件设计混为一谈。只有 P0～P3 的功能、容量和预期收益证据全部通过，才进入针对性 RTL；P0 基线补齐与 P1 软件算法研究可立即并行开展。

| 优先级 | 工作内容 | 本阶段交付与进入下一阶段的条件 |
|---|---|---|
| **P0：补齐基线** | 完成单行 Target、固定数据集、状态哈希、输出和计数口径 | 串行 Decode 的 token、KV、卷积状态可重复对照，形成 R1/R2 Golden |
| **P1：软件算法验证，当前最先开展** | 实现 E4-A 串行推测；先用 n-gram、强制全对/全错 Draft，再评估小模型 | 贪心 token、pending、Draft/Target 状态一致；取得实测 `πj、E[A]、Draft 成本`，模型预测有端到端收益 |
| **P2：功能 ISA 模拟器** | 实现 E4-B 多行 Verify，先 n=2 再 n=4；完成逐行 LM Head/ARGMAX、KV/卷积 shadow | 多行与串行结果一致；实际权重复用成立；IMEM/TMEM/ACT 不超限 |
| **P3：ISA 状态事务** | 完成 `VERIFY_DONE → COMMIT(a)`、Draft 重同步及全部拒绝、EOS、边界和故障测试 | 每个拒绝位置、取消、重复提交和恢复均与串行 Golden 一致 |
| **P4：针对缺口做 RTL，当前暂缓** | 只处理 ISA 已证明必要的问题，如多行 V 写回、输出 ABI、TMEM 时序和计数器 | 功能模型已冻结，且预期整网收益覆盖实现、验证和时序成本 |
| **P5：板级性能与优化** | 比较 n、输出模式、W4F/PAIR、Host/DDR 开销，进行暖态和冷启动测量 | P50/P95、J/token、资源和时序共同通过，按 §11.3 决定采用或回退 |

**提前停止或回退条件：**

- 算法接受率或 Draft 成本不合格：停止多行硬件投入，回到 E1/E2/E3，或只保留 n-gram 等低成本路径。
- 接受率较好，但 ISA 中权重复用不成立或多行容量超限：停留在 E4-A，不做新 RTL。
- 只改善接受率、局部算子或逻辑字节，而完整 tokens/s、J/token 不改善：不启用 E4。

本表是 §11 验证矩阵和 §12.1 实施顺序的管理摘要。E4-5 的新增指令、片上比较/提交和专用 Draft 引擎不属于当前批准范围，须在 P5 取得明确瓶颈证据后另行立项。

<a id="s2"></a>
## 2. 推测解码算法契约

### 2.1 术语与轮次不变量

【新增设计】一轮开始时：

- `state_pos=p−1`：Target 已提交状态覆盖到最后一个输入位置 `p−1`。
- `seed=c`：已经向用户发布、位置为 `p`，但尚未进入 Target KV/卷积状态的词。该约定继承“输出词在下一步作为输入后才进入状态”（S2:219-227）。
- Draft 在正确的 Draft 前缀上自回归产生 `d1…dγ`；draft 与 Target 必须使用相同 tokenizer、词表编号和 EOS 约定。
- Target Verify 输入为 `x0…x_{n−1}=[c,d1,…,dγ]`，因此 **`n=γ+1`**。第 `i` 行输出记为 `y_{i+1}`，即处理 `x_i` 后得到的下一词决策。

贪心时，`y_i` 是第 `i−1` 行全词表 ARGMAX 的全局词号。令 `α` 为首个不匹配之前的连续接受数：

```text
d1 = y1, d2 = y2, …, dα = yα，且若 α<γ，则 d(α+1) ≠ y(α+1)
```

未遇 EOS、输出长度或上下文截断时：

- 新发布词为 `d1…dα` 加 `y_{α+1}`；最后一词在拒绝时是**替换词**，全接受时是 **bonus**。
- `a=α+1` 为本轮提交/发布数量，`1≤a≤n`。
- `accepted_input_len=a`：提交 `x0…x_{a−1}`，即 seed 加前 `a−1` 个 draft。
- `emitted_token_count=a`：发布前 `a−1` 个接受词和 `y_a`。
- `pending_token=y_a`：已经发布、留待下一轮作为 seed 的词。
- `state_pos′=state_pos+a`；第 `a` 行之后的 logits、KV、卷积状态及 Draft 后缀均无效。

两个计数在本协议中数值相同，但对应不同 token 序列，接口必须分别命名，禁止以一个模糊的 `accepted_len` 同时驱动文本发布和状态推进。EOS、`max_new` 或位置边界可将 `a` 截短；此时只提交/发布截断前缀，pending 为截断后的最后一词，后续行全部丢弃。上游 `MTPDecoder.generate()` 对停止和输出长度的处理采用同一类 `keep` 前缀语义（MTPY:338-370）。

### 2.2 两组验证/拒绝时序示例

#### 示例 A：`(γ,n)=(1,2)`，首位置拒绝 `α=0、a=1`

```text
PC Draft          PC/PS 协议层                 PL Target              状态区
   |                    |                         |                    |
   |-- draft d1 -------->|                         |                    |
   |                    |-- Verify [c,d1], n=2 --->|                    |
   |                    |                         |-- speculative ---->|
   |                    |                         |  状态写，不退休     |
   |                    |<-- y1,y2；VERIFY_DONE ---|                    |
   |                    |                         |                    |
   |                    |  d1 != y1 => α=0，a=1    |                    |
   |                    |-- COMMIT(1)：只提交 seed -------------------->|
   |                    |-- 作废 d1/y2 及后缀 ------------------------->|
   |<-- Draft 回滚 ------|                         |                    |
   |  下轮处理 y1        |                         |                    |
   |                    |-- 发布替换词 y1；y1 成为下轮 seed             |
   |                    |                         |                    |
```

`y2` 是在无效 draft `d1` 后计算的，不得发布。正常拒绝不置 `ERROR/AXI_ERR`，也不触发复位。

#### 示例 B：`(γ,n)=(3,4)`，中间拒绝 `α=2、a=3`

```text
PC Draft          PC/PS 协议层                 PL Target              状态区
   |                    |                         |                    |
   |-- [d1,d2,d3] ------>|                         |                    |
   |                    |-- Verify 输入 n=4 ------>|                    |
   |                    |   [c,d1,d2,d3]           |                    |
   |                    |                         |-- 四行 speculative |
   |                    |                         |   KV/卷积状态 ----->|
   |                    |<-- [y1,y2,y3,y4] --------|                    |
   |                    |   验证完成，未退休        |                    |
   |                    |                         |                    |
   |                    |  d1=y1，d2=y2，d3!=y3    |                    |
   |                    |  => α=2，a=3             |                    |
   |                    |-- COMMIT(3)：[c,d1,d2] ---------------------->|
   |                    |-- 作废 d3/y4 及后缀 ------------------------->|
   |<-- Draft 保留到 d2 --|                         |                    |
   |  下轮处理 y3        |                         |                    |
   |                    |-- 发布 [d1,d2,y3]；y3 成为下轮 seed           |
   |                    |                         |                    |
```

同一组的所有截断行为如下：

| α | 提交的 Target 输入 | 新发布 token | pending | 作废内容 |
|---:|---|---|---|---|
| 0 | `[c]` | `[y1]` | `y1` | `d1…d3、y2…y4` 的后缀语义 |
| 1 | `[c,d1]` | `[d1,y2]` | `y2` | `d2…d3` 及其后缀 |
| 2 | `[c,d1,d2]` | `[d1,d2,y3]` | `y3` | `d3、y4` 及其后缀 |
| 3 | `[c,d1,d2,d3]` | `[d1,d2,d3,y4]` | `y4` | 无拒绝后缀 |

### 2.3 EOS、剩余长度与位置预算

【新增设计】按以下顺序决定本轮有效前缀：

1. 由逐行比较得到原始 `α`。
2. 形成候选输入前缀和候选输出前缀，长度均为 `α+1`。
3. 遇第一个应发布的 EOS、达到 `max_new` 或触及位置上限时，取更短的 `a`；不得发布 EOS 后的 bonus，也不得把 EOS 作为下一轮输入。
4. 无有效 draft、剩余只能执行一行、越界或程序不支持时，令 `n=1` 回退普通 Decode。

服务路径最后输入位置不得超过 126，`p=127` 仅作地址边界测试（S2:219-227）。本轮选择 `n` 时必须同时满足：

```text
n ≤ 4（首版）
n ≤ 126 − state_pos
n ≤ max_new − 已发布词数
n = γ + 1，且 γ ≥ 0
```

EOS 或长度截断后，Target 状态只提交 pending EOS/末词之前的输入；会话关闭或按普通 Decode 的“最后 token 未馈入”语义保存（MTPY:358-369）。

### 2.4 Draft 自身状态重同步

【新增设计】Draft 必须维护与 Target 不同的 `draft_state_pos/draft_pending`：

- 全接受时，Draft 已处理 seed 和全部 draft；bonus 留作下一轮输入。
- 拒绝时，Draft 回滚到 seed 加接受前缀，删除拒绝后缀；下一轮先处理替换词，再生成新 draft。
- 支持 checkpoint 的 Draft 采用“恢复 checkpoint＋接受前缀重放”；位置式 Draft KV 可只回退有效长度并覆盖旧后缀，但须证明没有环槽或局部写邻字节污染。
- n-gram 无独立神经网络状态，只使用已发布 prompt/output 前缀，不得把未接受的 draft 写入历史。
- Draft 不得重复处理 seed。Golden Trace 必须记录每次 `feed_draft(token)` 的位置和序号。

### 2.5 随机采样的后续契约

首版仅贪心。后续随机模式按 Draft 类型分开：

| 模式 | 接受/拒绝规则 | 正确性要求 | 代价与状态 |
|---|---|---|---|
| 一般 q 的经典 rejection sampling | 以 `min(1,p(d)/q(d))` 接受；拒绝时从归一化 `[p−q]+` 重采 | 证明保持 Target 分布，固定 RNG 流并另做统计验收 | 需要充分 p/q 信息、残差计算及 Draft 概率状态 |
| 确定性 one-hot draft | Target 先按 `p` 采样 `a0`，`a0==d` 则接受，否则发布 `a0` | 接受概率为 `p(d)`，拒绝样本服从去 d 后的残差；相同 uniforms 下可与普通采样逐 token 对照 | 无需单独残差采样；每行需独立采样上下文和 uniform |
| 截断或启发式 Top-k/Top-p | 自定义接受规则 | 只有参考 Target 也采用同一处理分布时才可称等价 | 不得从“ID 相同”推断分布等价 |

上游 MTP 已对确定性 draft 使用“sample, then compare”，并说明相同 uniforms 下与普通采样一致的条件（MTP:910-945）。E4 可复用该思路，但 LFM3 的逐行 Sampler、重复惩罚、每行 logits 缓冲和 uniform 位置仍为【待验证】。通用非 one-hot Draft 不得误用该简化。

<a id="s3"></a>
## 3. 候选架构与推荐决策

| 候选 | 执行方式与带宽 | 资源/控制/验证权衡 | 本稿决策 |
|---|---|---|---|
| E4-A：PC Draft＋串行 Target | 每个 Target 行完成后立即比较，首次拒绝停止；实际执行行数 `V=a`，无跨行权重复用 | PL 改动最小，未执行的拒绝后缀无需 Target 回滚；增加 Draft、Host 和状态重建成本 | **正确性与接受率基线，非性能主候选** |
| E4-B：PC/PS Draft＋PL 多行 Verify | 每轮固定计算 `V=n` 行；合格 MM 可用一次权重流服务多行，拒绝后缀计算被浪费 | 复用 MXU；增加多行 ACT/TMEM 活跃区、逐行 LM Head、speculative 状态和两阶段协议 | **条件性推荐的性能原型** |
| E4-C1：同 PL 时分复用 Draft/Target | Draft 与 Target 串行占用同一 MXU/DDR，轮次时间须相加 | 无第二套阵列，但增加 Draft 权重、程序、状态和可能的 LOAD | Draft 可映射且证明 Host 是瓶颈后再评估 |
| E4-C2：专用 Draft 引擎/双引擎 | 只有独立工作才可重叠；共享双 HP 仍可能争抢 | 控制、缓冲、仲裁、静态功耗、布线和验证风险最高 | **不进入首版** |

【新增设计】E4-B 首轮固定 `(γ,n)=(1,2)、(3,4)`。投影、FFN 和 LM Head 的 token 行数分别取 `M=n`，不得超过 `MCOLS=4`；注意力中四个 Q 头形成的 `M=4` 不是四个 token（S2:638-654）。`γ=4、n=5` 仅用于拆组和回退试验，不承诺单组权重复用。

W4F 的 `MM.PAIR` 只有在 `2M≤4`、偶数 `k0`、尺度和副本等条件同时成立时才可启用；M=2 可单独检查，M=4 回退普通 W4F。ISA 模拟器直接检查 `2*M<=MCOLS`（ISASIM:777-787）。PAIR 改变部分和顺序时， greedy 位精确对照必须以相同累加规则的串行参考为准；不得混用 PAIR-less 单行结果（MTP:216-229）。

PPA 仅作相对比较：E4-B 可能减少 DDR 权重流，却增加无效后缀、状态暂存和片上切换；E4-C2 的资源和时序风险最高。历史 Qwen 构建数据不能证明 LFM3 或双引擎余量（S2:889-907）。

<a id="s4"></a>
## 4. 端到端系统协议

### 4.1 数据流与所有权

```text
[浏览器/应用]
      |
      v
[PC：请求、Draft、Embedding/RoPE、采样策略]
      |  组描述符、n 行输入、draft IDs
      v
[PS：DDR、屏障、RUN、结果归并] -------- LOAD/RUN --------> [PL：n 行 Target Verify]
      |  ^                                                    |  |
      |  |                                                    |  +-- 读取权重和已提交状态 --+
      |  |                                                    |                           |
      |  |                                                    +-- speculative KV/卷积 ----+--+
      |  |                                                       逐行决策、HALTED/WR_IDLE  |  |
      |  | VERIFY_DONE                                          及错误状态               |  |
      |  +------------------------------------------------------+                       |  |
      |                                                                                 v  v
      |                                                                   [PS DDR：权重、已提交状态、
      |                                                                     speculative 状态、I/O]
      |
      |  α、COMMIT(a)、pending
      +--> [PS：提交有效长度和卷积接受前缀] --> [PS DDR]
      |
      |  提交成功后发布接受前缀和 pending
      v
[浏览器/应用]

PC 同时执行 Draft 状态重同步；普通拒绝只作废未提交后缀，硬件故障才进入 ABORT/RECOVER。
```

【新增设计】PC 是首版 Draft 和接受决策主责；PS 是状态提交和内存可见性主责；PL 只执行验证计算。PS Draft 是独立实测子项，不预设比 PC 更快。PL 内自主动比较/提交可作为后续优化，上游 `_verify_gen` 表明 VOP/RLD/LOOP 可实现此类控制，但其 Qwen 条件不能直接套用到 LFM3（MTPY:685-773）。

### 4.2 两阶段提交状态机

| 状态 | 进入条件 | 允许动作 | 禁止事项 |
|---|---|---|---|
| `IDLE` | 无在途请求 | 校验模型、程序、状态区和 128 位置预算 | 不得复用旧 epoch 的 speculative 区 |
| `DRAFT` | 已提交前缀与 pending 有效 | Draft 生成 γ 个候选，PC 准备 n 行输入 | 不得把未接受候选发布给用户 |
| `VERIFY_PUBLISHED` | 输入/描述符写完并屏障 | PS 发 RUN | ARG 不得在 RUN 中改变 |
| `VERIFY_RUNNING` | PL 接受 RUN | 计算全部 n 行并写 speculative 区 | 不得提前推进已提交位置 |
| `VERIFY_DONE` | `HALTED=1、WR_IDLE=1、ERROR=AXI_ERR=0`，读屏障完成 | 读取逐行决策并计算 α | **不表示状态已退休** |
| `DECIDED` | α、EOS 和截断已确定，得到 a | 冻结本轮 COMMIT(a) 和 pending | 不得重用另一轮的 a |
| `COMMITTING` | 提交描述符发布 | 推进 KV 有效长度，提交卷积接受前缀和 Draft 状态 | 不得发布仍可见的拒绝后缀 |
| `COMMITTED` | 提交写排空、无错误、状态哈希可追踪 | `state_pos+=a`，发布文本，进入下一轮 | 不得再次提交同一 `(epoch,round)` |
| `ABORT/RECOVER` | AXI 错误、超时、取消或身份不符 | 停核、排空/复位、提升 epoch，按最后已提交前缀恢复 | 不得把普通拒绝当硬件故障 |

普通拒绝不增加 epoch，只作废本轮未提交后缀；硬件故障按既有恢复流程处理（S2:282-296）。每个提交记录必须含 `(request,epoch,round)` 去重，迟到回复不得二次推进状态。

### 4.3 组描述符与输出 ABI

现有 ARG 仅 8 个 32 位字，且由 `Builder.run_args` 逆序映射到 R15 起寄存器（COMP:212-224）。【新增设计】E4 使用版本化 DDR 组描述符，ARG 只保存其地址或索引；字段偏移【待冻结】。

| 字段组 | 最少字段 | 写入者及校验 |
|---|---|---|
| 身份 | `abi_version、request、epoch、round、program_hash、state_layout_hash` | PC/PS；与设备 BUILD_ID/CFG/CAPS 和映像摘要匹配 |
| 轮次 | `state_pos、γ、n、seed_id、remaining_output、flags` | PC；检查 `n=γ+1`、n∈{1,2,4}、位置和剩余长度 |
| 输入 | `input_base/input_stride、RoPE bases/strides、draft_ids_base` | PC；n 行输入各 9,216 B 的应用载荷口径，地址对齐且不跨窗 |
| 状态 | `kv_desc、conv_shadow_desc、checkpoint_id、draft_state_desc` | PS；已提交区只读，speculative 区请求独占 |
| 输出 | `output_mode、output_base/output_stride、result_base` | PC/PS；覆盖 n 行，禁止与输入/state 描述符别名 |
| 决策/提交 | `α、a、commit_record、pending_token、commit_epoch` | PC 决策、PS 提交；只在 VERIFY_DONE 后写 |
| 观测 | `round_cycles、weight_bytes、state_bytes、replay_count、error` | PL/PS/PC 分层记录，不混用计时域 |

| 输出模式 | PL→PS 数据量（首版按 16 个词表块） | 用途及约束 |
|---|---:|---|
| `LOGITS_FULL` | `n×512,000 B` | 数值调试、随机采样回退；每行独立 buffer/stride |
| `GREEDY_BLOCK` | `n×16×8 B=n×128 B` | 每行每块输出 `(max,id)` 两个 FP32 字，PS 做全局归并；跨块同值取最小词号 |
| `GREEDY_DEVICE` | `n×4 B` | 全设备归约后的词号；须另行验证逐行 RLD/间接 COPY/输出 ABI |

全量 logits 与设备词号的流量差必须和推测解码收益分开记账。仅减少输出不会自动减少 LM Head 权重读取（ALG:48-55）。

<a id="s5"></a>
## 5. 算法验证需求

### 5.1 四层独立参考

| 层级 | 独立职责 | 不得共用的假设 |
|---|---|---|
| R0 高精度质量参考 | 固定官方权重、模板和采样，评估 Draft 质量及任务退化 | 不用量化 ISA 的输出替代 BF16 质量基线 |
| R1 串行同格式 Target Golden | 以 W8A8 或选定 W4F、相同舍入顺序逐位置生成 `y_i`、状态和最终 token | 不调用多行 Verify 结果充当自己的期望 |
| R2 E4 会话参考 | 独立实现 Draft、α/a、EOS、pending、Draft/Target 重同步和提交 | 不以 RTL/ISA 的提交位置反推正确位置 |
| R3 多行功能/性能模型 | R3a 检查多行功能和状态；R3b 仅根据 trace 估算权重、Host 和时间 | 功能 ISA 的执行步数不得当作 FPGA 周期 |

【新增设计】R1 与 R2 必须先跑 E4-A；R3a 再比较“强制相同 token 轨迹的串行 Target”与“多行 Target Verify”。这样可将多行硬件错误与 Draft 接受率分离。贪心要求最终 token、pending、提交位置、有效 KV/卷积状态一致；随机模式要求固定 uniforms 的逐 token 对照及另设的分布验收。

### 5.2 Golden Trace 字段

| 类别 | 字段 |
|---|---|
| 身份 | `model/target_hash、draft_hash、quant_format、program_hash、abi、request、epoch、round` |
| 轮次 | `state_pos、seed、γ、n、draft_ids、draft_probs（可选）、uniform_positions` |
| 输入 | `token_ids、input_vector_hash、rope_hash、row_pos[n]、valid_rows` |
| Target 决策 | `row_logits_hash或(max,id)[n][block]、global_decision[n]、tie_rule` |
| 接受 | `raw_alpha、EOS_index、a、accepted_input_ids、emitted_ids、pending_token` |
| Target 状态 | `kv_commit_pos、conv_commit_pos、kv_hash、conv_hash、scratch_hash、commit_record` |
| Draft 状态 | `draft_state_pos、draft_pending、rollback/replay_events、draft_hash_after` |
| 观测 | `weight_bytes、DDR/HP bytes、Host bytes/RTT、LOAD/RUN、checkpoint_bytes、replay、cycles/time` |

每次失配报告首个不同的 `round、layer、row、pos、PC/dynamic_pc、地址、期望、实际`，并保留该轮输入和前一已提交 checkpoint。禁止只比较网页文本。

### 5.3 Draft 与数据集实验

| 变量 | 首取值 | 主要观测 |
|---|---|---|
| Draft 类型 | n-gram；蒸馏小模型；提前退出/自推测；强制全对/全错测试 Draft | 条件接受率、Draft 延迟、额外 DDR/Host、模型质量 |
| `(γ,n)` | `(0,1)、(1,2)、(3,4)`；补 `(2,3)` 和 `(4,5)` 拆组 | `πj、E[A]`、无效后缀、权重复用、IMEM/TMEM 峰值 |
| 文本域 | 自由对话、代码/结构化、引用重复、两轮关联对话、媒体转写后的文本 Decode | 分域接受率，禁止只报混合平均值 |
| 输出 | 全量、GREEDY_BLOCK、GREEDY_DEVICE | 输出字节、归并周期、全局 tie 结果 |
| 精度 | W8；合法 W4F；M=2 PAIR；M=4 普通 W4F | 数值顺序、Top-1、质量、实际权重读量 |
| 边界 | α=0…γ、EOS、max_new、P+G=128、pos 0/6/7/13/14/127 | pending、提交位置、状态哈希和回退 |

`πj=P(α≥j)` 和 `E[A]` 必须来自固定验收集实测；强制全对/全错只用于覆盖控制路径，不计入算法接受率。

<a id="s6"></a>
## 6. 编译器与 ISA 模拟器需求

### 6.1 当前可复用事实

- 【源码事实】`Machine.load()` 在换程序时保留 DRAM、TMEM 和 ACT RAM，并复位 PC/寄存器/栈；`Machine.run()` 按功能步骤执行到 HALT，不是周期模型（ISASIM:1304-1331、ISASIM:1349-1369）。
- 【源码事实】MM 已表达 `M` 行、ACT 范围、W4F 和 PAIR 约束（ISASIM:749-822）。QST 已表达多行量化、码/尺度地址和转置步长，但功能模拟直接更新 DRAM，不能证明 AXI 写回延迟（ISASIM:1008-1056）。
- 【源码事实】ARGMAX 每行写最大值和索引两个字，多行要求 `drs≥2`，按排序键取首列（ISASIM:1141-1151；VPU:297-303）。
- 【源码事实】上游 `_attention_rows()` 每行独立位置/掩码、逐行追加运行时 V，投影按 `ceil(R/MCOLS)` 组复用权重（QWEN3:2115-2194）。`_conv_rows()` 使用 `E[K−1+R]` 保存组外历史和组内 `B×X`，保持逐行累加顺序（LFM2:959-992）。
- 【源码事实】`_lm_head_rows()` 已支持选定行和逐行 sink，注释明确包括 MTP Verify（QWEN3:2228-2249）。`MTPDecoder` 已给出另一种模型的接受、停止和状态槽实现（MTPY:81-145、MTPY:338-370）。

这些入口可降低 E4 功能建模成本，但 LFM3 的 13 层七抽头卷积、两类 RoPE、分支归一化和目标板状态布局仍需重新适配。

### 6.2 E4-A：不增加指令的串行会话原型

【新增设计】先以会话包装器调用现有单行程序：

1. Draft 生成候选；Target 每次只处理一个输入行。
2. 读取该行 Target 决策后立即比较，匹配才继续处理下一 draft。
3. 拒绝时未处理的 draft 没有 Target 状态，无需多行 Target 回滚。
4. 用强制全对、全错和每个位置拒绝验证 α/a、pending、EOS 和 Draft 重同步。

该原型只用于正确性和接受率，不得以“少执行了拒绝后缀”宣称推测加速；它仍增加 Draft 和 Host 成本。

### 6.3 E4-B：多行功能 ISA 扩展

首轮优先由外部 `SpecSession` 协调现有指令，不新增 opcode：

| 功能 | 模拟器/编译器需求 | 对照与回退 |
|---|---|---|
| 多行输入与位置 | 每行 token/向量、绝对 pos、两套 RoPE、valid_rows；n=1/2/4 独立程序身份 | 与 R1 的逐行输入逐项一致 |
| MM/FFN | `M=n`、ACT 行块、输出 stride；权重组数符合 `ceil(n/MCOLS)` | 同格式逐行输出；失败回退较小 n |
| 注意力 | 每行 mask、Q/K/V、逐行 V 追加和尺度；speculative 区可读但不可退休 | 逐位置 KV 码、尺度、logits/ID 一致 |
| 短卷积 | `E[6+n]` 组内/组外历史、shadow 写址、接受前缀提交 | 七抽头顺序和有效环槽一致 |
| LM Head | 对全部 n 行执行，而非只取末行；按词表块流式输出 | 每行全量或块 ARGMAX 与 R1 一致 |
| 输出/接受 | 逐行 sink、全局归并、外部计算 α/a；生成 commit record | 与 R2 独立接受逻辑一致 |
| 提交 | 逻辑 `VERIFY_DONE/COMMIT(a)` 由会话层和 DDR 事务表示 | 无 VERIFY/COMMIT 操作码假设；n=1 回退 |

【待冻结】若后续把 COMMIT 下沉为指令，必须同步定义编码、能力位、读写范围、异常、回退和 WAITC；未冻结前不得借用未启用 flags。

### 6.4 WAITC、footprint 与参数域

【源码事实】`waits.footprint()` 已覆盖 MM 的 M 行输出、QST 多行码/尺度和 ARGMAX 每行两字（WAITS:257-286、WAITS:331-368）。`wait_counts()` 可沿参数范围和 variant paths 求等待项并集（WAITS:777-822）。

【新增设计】E4 必须：

1. 对每种 n、输出模式、精度和状态布局重新生成 footprint/WAITC，检查 RAW/WAR/WAW、scratch 与 committed 区别名。
2. 将多行 QST 的每个实际位置、V 转置跨 tile、尺度和局部写邻字节纳入范围。
3. 将 shadow 卷积读写作业和可选 Commit 程序纳入依赖；主机侧 COMMIT 不得借用核内 WAITC 证明完成。
4. 对每个合法 `state_pos/n/seed/draft/output` 参数域扫描；未知参数不得被当作零。
5. 在 LOAD 前检查 IMEM、TMEM、ACT 和 DDR 窗口。`isasim._fit_imem()` 只检查程序条数，不能替代片上活跃区或实板容量证明（ISASIM:1294-1301）。

### 6.5 功能 Trace 与性能模型分离

功能 ISA 输出指令、地址、数据和状态 Trace；性能模型另接收实测或明确标注假设的 DDR 有效带宽、Host RTT、单元周期和布线后频率。QST 在功能 ISA 中即时更新 ndarray，故写后读、SW 背压、AXI B 响应、错误注入和 CDC 必须由 RTL/板级模型补充（ISASIM:1008-1056；S2:504-549）。

<a id="s7"></a>
## 7. 涉及模块的改造清单

| 模块 | 当前行为 | E4 新增需求 | WAITC/接口影响 | 默认回退 |
|---|---|---|---|---|
| PC 请求/Draft | 准备输入、采样、逐 token 调度 | Draft、组描述符、α/a、pending、Draft 重同步 | 批量 Host 描述符和结果归并 | 无 draft，普通 Decode |
| PC Embedding/RoPE | 每步一行 8,192 B 向量＋1,024 B 相位 | n 行输入及逐行绝对位置 | `input_stride` 和 n 行合法性 | n=1 |
| PS 内存代理 | 装载、屏障、启动、逐步提交 | VERIFY_DONE 与 COMMIT 分离；KV 长度、卷积接受前缀、去重和 epoch | commit record、状态写屏障 | 故障时按已提交前缀重建 |
| SEQ/IMEM | 取指、发射、HALT；WINDOW/WAITC | n=1/2/4 Verify 程序及可选 Commit 程序；验证完成≠退休 | 新程序/WAITC 身份、容量扫描 | 静态单行程序 |
| MXU | M 行 MM、权重流、TMEM 写回 | 主干/FFN/LM Head 多行共读；记录无效后缀 | 新 ACT/TMEM footprint、实际 B 口计数 | n=2 或 n=1 |
| QUANT/ACT | QACT 发布 ACT；QST 写 K/V | 多行 QACT、逐行 K/V 码和尺度、V 跨 tile | 活跃槽、局部写和写后读范围 | 逐行 QST，不合并写 |
| VPU | 向量/归约/ARGMAX | 每行 mask、ARGMAX、可选比较；保留数值顺序 | 每行两字 ARGMAX、drs≥2 | 全量 logits＋PC 归并 |
| DMA | LD/ST、DDR↔TMEM | n 行输入/输出、shadow/checkpoint/Commit 搬运 | 扩展描述符访问范围和写排空 | 普通 LD/ST |
| TMEM | 临时 FP32、仲裁和重放 | n 行活跃区、输出 staging、冲突计数；无跨步提交职责 | 新生命周期、布局和重放验证 | 减小 tile/n，不换旧 WAITC |
| Shell/CSR | RUN、状态、错误和计数 | 组身份、结果计数和可选 VERIFY_DONE 状态；错误优先 | 新字段偏移待冻结；epoch 在协议层先行 | 现有 HALTED/WR_IDLE |
| 板级 HP/DDR | 双 HP 同一 PS DDR | 权重、状态、输入输出和 checkpoint 分类计数 | 双通道仲裁、写后读、窗口容量 | 减少 n 或关闭 E4 |

### 7.1 MXU 与数值顺序

- n=2/4 的 token 行组只在合格 MM 中共享权重；QK/PV 的状态读、VPU、QST、卷积历史和输出不会自动共享。
- M=4 普通 W4F；M=2 才能另查 PAIR。若串行 Decode 使用 PAIR 而多行不能使用，必须建立同数值顺序参考并另设质量/Top-1 门槛。
- 记录每个矩阵的静态 M、动态行组、实际权重码/尺度字节、TMEM drain 和拒绝后缀浪费，禁止用逻辑指令数代替周期。

### 7.2 QUANT/ACT 与多行 V

【源码事实】`kv_append()` 对运行时 V 明确限制一行，跨 tile 分拆（LANG:483-546；QWEN3:2148-2157）。首版 E4 采用逐行 QST，不做写合并。后续合并必须满足：最新字节和尺度可被依赖 MM 读取，或等待 DDR 排空；局部写保持邻字节，取消后已接受写仍可能继续（S2:598-608、QSPEC:328-338）。

ACT 以最后一个消费者为安全复用边界，编译器的 48 活块记录不等于可直接缩小物理 RAM（AUDIT:88-90）。E4 要分别报告逻辑并存、最高块号和在途读者。

### 7.3 VPU、LM Head 与贪心归并

- 每行独立 mask、RoPE、在线 Softmax 状态和 ARGMAX；多行 ARGMAX 的目的行距至少 2。
- 全词表按块流式计算，不能在 TMEM 同时保存 n 份完整 128,000 词 logits。
- `GREEDY_BLOCK` 由 PS 对 16 块归并；全负值、重复极值、−0/+0、末块 5,120 列和 NaN 策略逐项冻结。
- 首版接受决策在 PC/PS，避免把比较逻辑加入关键 PL 路径；后续可参考上游 `_verify_gen` 下沉比较和提交（MTPY:685-773）。

<a id="s8"></a>
## 8. TMEM 专项设计

### 8.1 原始 RTL 参数与目标配置

【源码事实】`otpu_tmem` 是参数化 FP32 scratchpad，字地址按 `bank=a mod LANES` 分布。模块参数包括 `WORDS、LANES、NRP/NWP、WPB、IMPL、NSB、SBP/SBH、RPL/RPLM、TDP/SIDE、GST、PMP、IQ`；端口为 `r_req/r_en/r_addr/r_ben/r_bad/r_data`、`w_req/w_en/w_gnt/w_addr/w_data`、`blk_x/blk_s/lost/frz`（TMEM:1-22、TMEM:47-105）。RTL 默认值不是 E4 目标值，必须按 slice 实例和实际构建读取。

【源码事实】实现族不能混用：IMPL0 为读口副本及 guest 共享，IMPL1 为由 CPY 指定的 NCP 副本，IMPL3 才是一份每 bank 再分 NSB sub-bank 的存储；TDP/PMP/GST 也是独立参数（TMEM:34-46、TMEM:407-476）。E4 不根据“OpenTPU TMEM”这一名称推断副本数或端口数。

【继承约束】Spec_v2 记录的历史目标为 `TMEM_WORDS=65536、LANES=8、TMEM_IMPL=3、NSB=2、SBP=3、SBH=0、RPL=1、TDP=1、GST=1、PMP=0、WPB=1`（S2:556-560）。在该参数下：

```text
bank = a mod 8；每 bank 8,192 字
sub-bank = a[3]；每 sub-bank 4,096 字；RAM row = a >> 4
```

【新增设计】E4 不以模块默认值或其他板卡的 pumped 配置作假设。上板前须核对 BUILD_ID/CFG/参数清单；PMP=0 时不得引用 PMP=1 的无写端口冲突特性。

### 8.2 slice 连接、仲裁和完成边界

| 客户 | slice 端口/连接 | E4 使用及注意 |
|---|---|---|
| MXU | `P_MXU=0`；`t_ren/t_raddr/t_rdata` 读 ACC/ASCALE，`t_wen/t_waddr/t_wdata` drain，`t_gnt/t_lost` | MM 多行写回按原 stride；lost 时 ACC 读等待，最后有效写后才 done |
| DMA | `P_DMA=1`；`t_ren/t_raddr/t_rdata`、`t_wen/t_waddr/t_wdata` | 输入、历史、输出和 Commit 搬运；DMA 的内存 done 不等同于整轮提交 |
| QUANT | `P_Q/P_Q2/P_Q3=2/6/5`；三组读，Q3 为行因子 | QACT/QST 读源和因子；QUANT 无通用 TMEM 写口，QST 经 SW 写 DDR |
| VPU | `P_VA/P_VB=3/4` 两读，`W_VPU=3` 一写 | 每行 VOP、归约和 ARGMAX；`rhold` 处理 lost |
| COLL/RLD | `P_COLL=7`；SEQ 的 RLD 经该读路径 | 间接读取不是 SEQ 自有通用数据口；新间接输出需覆盖其范围 |

以上映射来自 slice 的 `P_* / W_* / G_*` 定义和实例连接（SLICE:252-320、SLICE:697-766、SLICE:786-807）。`u_tmem` 实例还固定 `IQ=1`，使用 `rst_mem`（SLICE:552-564）。

【源码事实】写仲裁在 slice：按客户组的 bank 掩码计算 `gnt_m`，普通固定组优先级为 DMA、COLL、VPU、MXU drain、QUANT，被拒绝组不提交部分写；读 `lost/frz` 由 TMEM 通知，重放期间相关组保持（SLICE:295-307、SLICE:893-978）。RPL 时 DMA 是 TOPP，其后才是 pending replay 和其他新请求；多个 replay 按 PRANK/年龄前进，而不是普通请求都具有 aging 公平性（TMEM:407-463、TMEM:558-600）。

【源码事实】TMEM 保存 lost 读的地址/掩码，`frz` 表示重放；重读的前提是该字在禁止窗口内没有被新写覆盖，RTL 对违规和长期不能前进的 replay 有仿真 `$fatal`（TMEM:689-734）。端口没有通用读返回 valid、事务 ID、写响应、byte enable 或 COMMIT/ABORT 接口；`r_req/r_en` 和 `w_req/w_en/w_gnt` 必须按各自含义使用（TMEM:85-105）。

【源码事实】读 lane 在下一次有效读取前保持数据（TMEM:1086-1099）。复位清 replay/旁路等控制，但 RAM 数据路径没有同步清零；仿真中的零初始化不能当作硬件复位清零（TMEM:693-699、TMEM:925-928、TMEM:1007-1026）。`rst_mem` 来自 slice 的系统/上电复位路径而非普通 run reset，HALT CHAIN 还明确保留 TMEM/DRAM，因此 run/CHAIN 不能被当作推测数据清除或回滚机制（SLICE:34-38、SLICE:536-550）。

**E4 边界：**TMEM 的 RPL/replay 只是失败 RAM 读的重放，与 draft 拒绝、指令重放或事务回滚无关。TMEM 不知道 token、α、COMMIT 或 epoch。首版的事务隔离由地址分配、PS DDR 状态和协议层完成；不得宣称 TMEM 能自动撤销 speculative 写。

### 8.3 `tb_tmem.sv` 覆盖与缺口

【源码事实】原始 TB 用 `WORDS=256、LANES=4、NRP=3、NWP=2、CYCLES=20000` 的随机流量检查参考内存、写旁路、阻塞、replay 和 guest；RPL 时避免写正在读或等待 replay 的字，并要求足够的覆盖计数（TB:1-25、TB:80-200）。

【源码事实】TB 明确拒绝 `IQ && RPL` 配置（TB:52），而 slice 实例使用 `IQ=1`。因此 Spec_v2 的 `IMPL=3/RPL=1` 目标组合不能仅由该单元 TB 的现有配置证明；需以 `tb_top` 集成证据或新增定向用例补齐，不得写成“tb_tmem 已覆盖目标全部时序”。TB 还将 `r_ben/r_bad` 固定为零，未覆盖实际 PBR/rotator 连接；只有开头一次复位，未覆盖中途复位或未知上电初值（TB:39-44、TB:69-80）。

【新增测试】E4 至少增加：n=2/4 行 stride、同 bank/同 sub-bank 冲突、写回与读重放并发、输出 staging 被 ST 读取、重放中复位、Commit 期间旧结果隔离、实际 PBR/rotator 负例，以及 `0x120/0x130` 同 sub-bank 与 `0x120/0x128` 不同 sub-bank 的对照（S2:582-588）。

### 8.4 n=2/4 活跃区推导

单行全量/贪心 TMEM 峰值记录分别为 43,012/43,044 字，两行历史预读为 49,156 字；它们不是多行 Verify 的峰值（S2:826-830；AUDIT:80-92）。编译器实际按 tile 形状和 stride 分配并计算活跃区（COMP:1694-1727）。

以下只给出**形状量级示例**，不是可同时分配的证明，也不能直接叠加到单行峰值：

| 对象 | 字数公式（不计额外 stride/spare） | n=2 示例 | n=4 示例 | 生命周期 |
|---|---|---:|---:|---|
| 一个输入或 residual tile | `n×2048` | 4,096 字 / 16 KiB | 8,192 字 / 32 KiB | 到最后一个层内消费者 |
| Q（若一次物化全部 16 头） | `n×16×128` | 4,096 字 / 16 KiB | 8,192 字 / 32 KiB | 按头/块可拆分缩短 |
| K 或 V（若一次物化全部 4 KV 头） | `n×4×128` | 1,024 字 / 4 KiB | 2,048 字 / 8 KiB | QST 后可释放临时 tile |
| 卷积 `E[6+n]`，单 slice 通道 2,048 | `(6+n)×2048` | 16,384 字 / 64 KiB | 20,480 字 / 80 KiB | 组内卷积及 shadow 写完前 |
| 一个 768 宽 FFN gate/up/product tile | `n×768` | 1,536 字 / 6 KiB | 3,072 字 / 12 KiB | 到最后 QACT/down |
| 每 KV 头 Softmax score 或 P，G=4、B=128 | `n×G×B` | 1,024 字 / 4 KiB | 2,048 字 / 8 KiB | 按行/头/块流式复用 |
| LM Head 若保留 8,192 列块 | `n×8192` | 16,384 字 / 64 KiB | 32,768 字 / 128 KiB | 到 ARGMAX/ST 完成；需重新分块 |

【新增设计】编译器须输出 `W_shared + ΣW_live(o,n) + W_staging` 的真实峰值和碎片报告。KV/卷积 shadow、完整 checkpoint、Draft 状态和组描述符默认放 PS DDR，不占 TMEM；TMEM 只保存其短期搬运 staging。若 n=4 超容量，依次尝试缩短活跃窗口、缩小词表/FFN/注意力 tile、减少预读、降为 n=2 或 E4-A，禁止直接截断地址或沿用旧 WAITC。

### 8.5 编译器调度与必须修改 RTL 的分界

**优先由编译器/协议解决**

- 按行、块和最后一个消费者分配地址；保留 MXU drain 的奇数行 stride 布局选择（COMP:2646-2653）。
- 重排词表块、FFN 块和卷积历史读，缩短同时活跃区。
- 为 shadow/Commit 选择独立 DDR 地址，TMEM 仅作临时搬运。
- 重算所有 WAITC，利用现有 `lost/frz` 和单元保持语义。
- 依据 grant/deny/replay 计数调整 bank 相位、tile stride 和预读深度。

**只有证据支持时才修改 RTL**

- 现有端口/仲裁在目标 n 下无法通过编译调度满足正确性或整网性能。
- 需要将原子多字 Commit、代次标签或新的执行单元直接接入 TMEM。
- 目标配置的组合（例如 IMPL/RPL/IQ）缺乏正确性证据，需要修改或补建适配逻辑。

首版 E4-B **不要求**为 TMEM 增加事务 opcode 或跨步状态目录。是否扩 bank、加端口、改变 NSB/TDP/PMP 必须在真实多行 trace 和布线后评估。

### 8.6 TMEM 断言与观测

1. 未获组授予的写不得部分提交；获准的有效 lane 最终恰好提交一次，复位除外。
2. `lost` 读在 replay 返回前不得被消费，恢复后不得重复累加或重复写。
3. replay 等待字的禁止写窗口由 scoreboard/WAITC 保证；违规立即失败。
4. 受阻请求地址、掩码和数据保持稳定；`frz` 时同组不得发起违反保持规则的新消费。
5. 所有 n 行地址在 `TMEM_WORDS` 内，存活区间无未声明别名；Commit 不得读取已被回收的 staging。
6. 复位后不得有旧 replay/done 用于新请求；所有将被读取的字先由本程序定义。
7. 分别统计 accepted read/write 字、replay port-cycle、deny、各单元 stall；replay port-cycle 不直接换算字节（TMEM_DOC:905-923）。

<a id="s9"></a>
## 9. KV 与卷积环事务

### 9.1 KV scratch、可见性与提交

【新增设计】首版 cap=128、滑窗不截断时，KV 采用“现有位置区内的未提交尾部＋有效长度”：

1. 第 r 行 K/V 码和尺度写到其绝对位置，但标记为 speculative。
2. 组内注意力可以读取本行及之前的 speculative KV；固定长度程序仍屏蔽未来位置。
3. `COMMIT(a)` 只把每层/头的已提交位置推进 a；拒绝后缀字节可保留，下一轮同位置覆盖前不得被已提交路径读取。
4. K 的 token 行、V 转置列和各自 FP32 尺度必须作为同一位置的提交单元；局部写字节使能保护已提交邻字节。
5. `QST→MM` 的依赖读须看到最新码和尺度，或等 DDR 排空。PS/PL 不得同时改写同一 64 B native 单元（S2:752-774）。

位置式 KV 无需在拒绝时物理清零，上游 MTP 也采用覆盖语义（MTP:183-194）。但跨越 256 滑窗、引入环形覆盖或局部写触及已提交位置后，必须增加 shadow/undo，不能继续只靠有效长度。

### 9.2 卷积 shadow / touched-slot undo

【新增设计】首版默认 **shadow ring＋接受前缀提交**：

- 组前历史只读已提交主环/镜像；组内每行从 shadow 读取更早行。
- 每行 `B×X` 写 shadow 主槽和需要的镜像，不写已提交环。
- `COMMIT(a)` 仅将接受前缀对应 shadow 槽写回已提交环；拒绝槽不发布。
- 编译器证明一轮内 touched slot 不重叠；n≤4 时模 7 主槽可保持唯一，镜像也逐地址检查。无法证明时改用逐行版本或 touched-slot undo log。
- undo log 必须同时保存主槽、镜像、地址、旧值和写顺序；任何 checkpoint 重放以最后一个已提交位置为起点。

完整 13 层、14 行/层的现有卷积状态容量为 1,490,944 B，只作为全 shadow 地址预算上界，不代表每轮复制全部状态（S2:827-828）。每轮实际读写按 touched slots 计数，并纳入 `Tcheckpoint/Tcommit`。

【后续优化】上游 LFM2 MTP 通过把环模数从 K 扩到 K+k，使拒绝行不覆盖保留历史（MTP:183-193）。LFM3 可研究 `K+γ`（γ=1/3 时为 8/10）布局，但必须重证主槽、镜像、常驻 Decode 切换和提交规则；未通过前使用 shadow，不直接替换现有模 7 环。

### 9.3 正常拒绝与硬件异常

| 事件 | 状态处理 | epoch/ERROR | 恢复 |
|---|---|---|---|
| 正常 draft 拒绝 | 作废未提交后缀，提交有效前缀 | 不提升 epoch，不置硬件 ERROR | 下一轮从 pending 继续 |
| EOS/max_new 截断 | 提交 pending 前状态，丢弃后续行 | 不提升 epoch | 正常结束 |
| 描述符/身份非法 | 不接受 RUN | 记录协议错误 | 修正描述符，不执行推测轮次 |
| AXI 错误、超时、取消 | 已接受写不可撤销，废弃受影响状态区 | 提升 epoch，错误优先 | 排空/复位后按最后已提交前缀重放 |
| 旧 epoch 迟到响应 | 不匹配当前请求 | 不提交、不复用 | 隔离后再启动新轮次 |

<a id="s10"></a>
## 10. 性能模型、计数与风险

### 10.1 接受长度与端到端模型

令 `πj=P(α≥j)`，未遇 EOS/长度截断时：

\[
E[A]=1+\sum_{j=1}^{\gamma}\pi_j
\]

若暂以独立同接受率 `p` 近似，`πj=p^j`，则 `E[A]=(1−p^{γ+1})/(1−p)`；该近似只用于敏感性分析，正式报告使用实测条件接受率。

定义：

- `T0`：最佳非推测单行 Decode 的每 token 端到端时间。
- `Td(γ)`：Draft 及其状态更新时间。
- `Tt(V)`：24 层 Target 时间；E4-A 提前停止 `V=a`，E4-B 固定 `V=n`。
- `Thead/out(V)`：逐行 LM Head、ARGMAX/logits、PS 归并及读回。
- `THost`：Embedding/RoPE、PC↔PS、CSR、比较、提交和文本发布。
- `Tstate`：checkpoint、shadow、回滚/作废、COMMIT 和 Draft 重同步。
- `Tsw`：程序、映像或模型切换。

\[
T_{round}=T_d+T_t(V)+T_{head/out}(V)+T_{Host}+T_{state}+T_{sw}
\]

\[
G=\frac{E[A]\cdot T_0}{E[T_{round}]},\qquad
\text{tokens/s}=\frac{\text{实际发布 token 总数}}{\text{端到端总墙钟时间}}
\]

自适应 γ/n 的目标是最大化 `E[A]/E[Tround]`，不是最大化接受率。任何内部重叠只能在实测证明后从总时间扣除；时分复用 Draft/Target 的时间必须相加。

### 10.2 流量和能量分账

| 项目 | 计数方式 |
|---|---|
| 合格 MM 权重 | 每个矩阵按实际行组数计，理想为 `ceil(n/MCOLS)` 份；A/B 口码和尺度分列 |
| KV/卷积/VPU/QST | 按实际位置和指令计，不随主干权重自动共享 |
| 输入 | `n×9,216 B` 应用有效载荷，另计帧、对齐和寄存器 |
| 全量输出 | `n×512,000 B` |
| GREEDY_BLOCK | `n×128 B`（16 块、每块 max+id） |
| GREEDY_DEVICE | `n×4 B`，另计设备归约工作 |
| Draft 概率 | 通用随机 Draft 若传完整 q，另计至多 `γ×512,000 B`；one-hot 不传 q |
| 状态事务 | touched KV/conv 字节、shadow/checkpoint、commit、无效后缀和恢复 |
| TMEM/ACT | accepted 字、replay、DUP/PAIR、活跃峰值；不与 DDR 字节相加 |
| 能量 | 同一供电侧功率对时间积分，除以实际发布 token；另报空闲扣除口径 |

既有单行 LM Head 权重及尺度记录为 264,704,000 B，E4 必须实测多行共读，既不能遗漏也不能武断乘以 n（AUDIT:46-55）。

### 10.3 必设计数器

`round_id/n/γ/α/a`、Target 实际行数 V、Draft 时间、Target/Head/Host/State/Switch 时间、每矩阵权重读、HP AR/R/AW/W/B、有效 WSTRB、KV/conv 字节、checkpoint/commit 字节、PC–PS payload/RTT、LOAD/RUN、TMEM accepted/replay/deny、ACT live/peak、MXU starve、VPU/QUANT/DMA 等待、P50/P95 tokens/s、J/token。

周期转时间必须使用同一构建的实际频率；分别保存固定时钟比较和候选各自布线后频率下的结果（ANALYSIS:400-415）。

### 10.4 风险登记（初始评审估值）

| ID | P×I | 风险 | 缓解与责任角色 |
|---|---:|---|---|
| R1 | 4×5=20 | 接受率或 Draft/Host 成本抵消收益 | 算法＋Host：分域扫描 γ/n，报告 πj/E[A] 和完整墙钟；失败回退 |
| R2 | 4×5=20 | 拒绝后缀误提交、pending/off-by-one 或恢复错位置 | PS＋编译器＋验证：shadow、去重、状态哈希、全 α/EOS/复位矩阵 |
| R3 | 4×4=16 | 多行 IMEM/TMEM/ACT 超限或实际权重未复用 | 编译器＋MXU：n=2/4 先试编和计数；失败降 n 或 E4-A |
| R4 | 3×5=15 | PAIR/数值顺序改变导致贪心轨迹或质量不一致 | 算法＋验证：同顺序 Golden、独立质量门槛、普通 W4F 回退 |
| R5 | 3×4=12 | TMEM replay、QST/SW 写后读和 DDR 仲裁侵蚀收益 | FPGA＋验证：真实背压、计数、布局和端口实验 |
| R6 | 3×5=15 | 随机采样分布、penalty 或 RNG 不等价 | 算法：首版不启用；固定 uniforms 和独立参考后再评审 |
| R7 | 4×5=20 | 专用 Draft 资源、功耗或 DDR 争用不可收敛 | 架构＋板级：当前不立项；须另有实现报告和 HP 余量 |

风险分值为设计评审优先级，不是失效概率实测。所有 ≥15 项在正式签核前必须有验证证据和负责人确认。

<a id="s11"></a>
## 11. 验证矩阵与 go/no-go

### 11.1 分阶段矩阵

| 阶段 | 覆盖 | 通过条件 |
|---|---|---|
| S0 软件算法 | Draft 类型、γ/n、α=0…γ、强制全对/全错、EOS/max_new、分域文本 | R1/R2 token、pending、Draft 状态和提交位置一致；得到实测 πj/E[A] |
| S1 串行功能 ISA | E4-A、固定输入、每个位置拒绝、连续轮次 | 与 R1/R2 完全一致，无额外 Target 状态 |
| S2 多行功能 ISA | n=1/2/4、逐行 MM/QST/ARGMAX、卷积 shadow、n=5 拆组 | 每行输出、KV、卷积和 Commit 与串行 Golden 一致；实际权重组数符合模型 |
| S3 单模块 RTL | MXU M=1/2/4、VPU ARGMAX、QUANT V 跨 tile、TMEM replay、DMA 背压 | 同格式逐字/位一致；协议断言和覆盖通过 |
| S4 24 层联合 | 三类层、全 α、pos 0/6/7/13/14/127、P+G=128、旧 epoch | 整网 token、状态哈希、提交点和恢复一致 |
| S5 板级性能 | W8/W4F、输出 ABI、暖态至少 10 次、冷启动单列 | 端到端收益、资源、时序、能量和持续稳定性同时合格 |

### 11.2 定向故障与竞争

- AXI R/B 错误、AXI 背压、SW 暂存满、TMEM lost/frz、ACT 槽未释放、LOAD 中切换、VERIFY_DONE 前取消。
- COMMIT 中途复位、重复 COMMIT、旧 epoch 迟到写、PC 与 PS 状态版本不一致。
- `0x120/0x130` 同 sub-bank、`0x120/0x128` 不同 sub-bank；V 转置局部写邻字节哨兵。
- PAIR 非法 M/k0/对齐、ARGMAX 全负值/重复极值/−0/+0/末块/NaN 策略。
- 任何错误后不得以“HALTED=1”单独发布结果；必须满足既有写排空和屏障规则（S2:282-296）。

### 11.3 Go/No-Go

**功能 no-go**

- 任意贪心 token、pending、提交位置或有效状态不一致。
- 拒绝后缀可被后续已提交路径读取，或 Draft 重同步不可重复。
- 多行程序超 IMEM/TMEM/ACT/DDR，或真实权重读量未按预测下降且无合理解释。
- 随机模式分布、penalty、uniform 位置或固定种子重放不等价。

**性能采用建议**

1. 先通过全部功能门槛，再比较最佳已验收非推测基线。
2. 建议以同精度、同输出轨迹下端到端 P50 改善约 10% 且超过重复测量波动作为初步立项线；P95 退化上限和能量门槛须预先冻结。
3. 若只提高接受率、局部算子或减少逻辑字节，而完整 tokens/s/J-token 不改善，不启用 E4。
4. n=4 不合格时降 n=2；仍不合格回退 E4-A 或关闭推测解码。专用 Draft 不得作为掩盖主线失败的默认替代。

<a id="s12"></a>
## 12. 实施顺序与后续优化

### 12.1 推荐实施顺序

1. **E4-0 基线**：完成单行 24 层和 E1 主机路径，冻结 R1/R2、数据集、计数和状态哈希。
2. **E4-1 串行算法**：实现 E4-A 和强制 Draft，冻结 α/a/pending/EOS/Draft 重同步。
3. **E4-2 多行功能**：复用 E3/上游 rows 入口，先做 n=2，再 n=4；完成逐行 LM Head 和状态 shadow。
4. **E4-3 协议提交**：实现 VERIFY_DONE/COMMIT(a)、KV 有效长度、卷积接受前缀和故障矩阵。
5. **E4-4 性能原型**：补 RTL/板级计数，比较 n、输出、精度和 Draft 位置，按门槛采用或回退。
6. **E4-5 可选专用化**：只有实测瓶颈明确时才新增指令、片上比较/提交或 Draft 引擎。

### 12.2 后续优化方向

| 优先级 | 方向 | 潜在收益与代价 | 准入证据及回退 |
|---|---|---|---|
| P1 | 动态 γ/n、自适应 Draft | 提高期望提交率；增加参数域和程序变体 | 实测 `E[A]/Tround` 改善；失败固定 n=1/2/4 |
| P1 | 多行 V 写合并 | 减少零散写；增加缓冲、邻字节和最新值转发复杂度 | 实际 WSTRB/等待下降且写后读正确；回退逐行 QST |
| P1 | TMEM/tile 调度 | 降 replay、缩活跃区；可能增加编译限制 | 真实多行 trace、峰值和整层时间改善；回退较小 tile/n |
| P1 | LM Head 分块与归并 | 降 TMEM 峰值和输出流量；增加块归并工作 | 逐行 ID 一致，权重仍共读；回退全量/较小块 |
| P2 | 合法 W4F/PAIR | M=2 可能改善权重流；M=4 无 PAIR且数值顺序不同 | 同顺序 Golden、质量和板测；回退普通 W4F/W8 |
| P2 | 片上比较/提交、程序链 | 减少 Host RTT；增加 ARG/RLD/LOOP/能力和验证 | 上游语义可映射且整网收益覆盖复杂度；回退协议层提交 |
| P2 | `K+γ` 卷积环 | 可能免除 shadow/undo；改变模数、镜像和 Decode 切换 | 所有拒绝位置及 p=6/7 等边界一致；回退 shadow |
| P2 | PS/PL Draft 或时分复用 | 减少 PC Draft 成本；增加权重/DDR/程序驻留 | 证明 Host 是瓶颈且 DDR/容量有余量；回退 PC Draft |
| P3 | n-gram、自推测、Medusa/EAGLE、树状 Verify | 针对特定负载提高接受长度；增加训练、分支状态和掩码 | 分域算法收益和状态容量先成立；链式回退 |
| P3 | 确定性 Draft 的板端采样 | 保持目标分布并减少 Host；增加逐行 Sampler/logits/uniform | 相同 uniforms 逐 token 一致；回退 PC 全量采样 |
| P3 | 长上下文与滑窗回绕 | 支持 256+ 位置；KV 覆盖需要 shadow/undo和更多状态 | 跨窗、环形和容量测试；保持 cap=128 |
| P3 | 专用 Draft 引擎 | 可能隐藏 Draft 延迟；资源、功耗、仲裁风险最高 | 独立 PPA 和双 HP 余量；当前不立项 |

<a id="s13"></a>
## 13. 待冻结项与默认回退

| 编号 | 待冻结决策 | 当前建议 | 冻结前默认行为 |
|---|---|---|---|
| T1 | Draft 模型、位置、精度、质量和状态接口 | PC 先行；n-gram＋小模型对照 | 无 Draft 时 n=1 |
| T2 | 首轮 γ/n 集合及 n=3/5 的拆组规则 | `(1,2)、(3,4)` | 能力/容量不符时降 n |
| T3 | seed、α/a、pending、EOS 和 max_new 的 ABI | 按 §2 的输入/输出双前缀定义 | 未实现该 ABI 不运行 E4 |
| T4 | 输出模式及 NaN/tie 规则 | GREEDY_BLOCK＋PS 归并，保留全量 | 全量 logits 回传 |
| T5 | 组描述符字段、偏移、对齐和版本 | DDR 版本化描述符，ARG 只存地址/索引 | 不占用未分配 flags/CSR |
| T6 | KV scratch 布局和有效长度粒度 | 每层/头/位置，码和尺度同事务 | 未提交区不得读取 |
| T7 | 卷积 shadow、undo 和 Commit 搬运 | shadow 主槽＋镜像，接受前缀提交 | 不能证明时 checkpoint＋重放 |
| T8 | VERIFY_DONE/COMMIT 是否下沉 PL | 首版 PC/PS 协议层 | 不新增 opcode |
| T9 | n=2/4 程序、TMEM/ACT/IMEM 真实峰值 | 全量试编和 WAITC 扫描后冻结 | 超限降 tile/n 或 E4-A |
| T10 | W4F/PAIR 数值基线 | M=2 单独验证，M=4 普通 W4F | W8 或普通 W4F |
| T11 | 性能/P95/能量门槛及 workload | 约 10% P50 建议线，其他先冻结 | 未达门槛默认关闭 E4 |
| T12 | 目标 TMEM 参数和 RPL/IQ 覆盖 | 读实际构建，补目标组合定向测试 | 不用默认 RTL 参数或其他板卡证据替代 |
| T13 | 随机采样、penalty 和 uniforms | 后续 one-hot Draft 优先研究 | 首版仅贪心 |
| T14 | 长上下文与 K+γ 环 | cap=128 后再研究 | 保持现有模 7/shadow |

---

## 参考文件与源码位置

| 代号 | 文件 |
|---|---|
| S2 | [LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md](LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md) |
| AUDIT | [LFM3-Omni-2B_ZCU102架构与优化方案评审.md](LFM3-Omni-2B_ZCU102架构与优化方案评审.md) |
| ANALYSIS | [LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md](LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md) |
| ALG | [HSA-Omni-ACC-v1_算法调优与研究方向.md](HSA-Omni-ACC-v1_算法调优与研究方向.md) |
| VPU | [HSA-Omni-ACC-v1_VPU模块设计Spec.md](HSA-Omni-ACC-v1_VPU模块设计Spec.md) |
| QSPEC | [HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md](HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md) |
| TMEM | [otpu_tmem.sv](../../third_party/opentpu/rtl/mem/otpu_tmem.sv) |
| SLICE | [otpu_slice.sv](../../third_party/opentpu/rtl/top/otpu_slice.sv) |
| TB | [tb_tmem.sv](../../third_party/opentpu/sim/verilator/tb_tmem.sv) |
| TMEM_DOC | [tmem_nocopy.md](../../third_party/opentpu/docs/tmem_nocopy.md) |
| ISASIM | [isasim.py](../../third_party/opentpu/opentpu/isasim.py) |
| WAITS | [waits.py](../../third_party/opentpu/opentpu/waits.py) |
| COMP | [compiler.py](../../third_party/opentpu/opentpu/compiler.py) |
| LANG | [language.py](../../third_party/opentpu/opentpu/language.py) |
| LFM2 | [lfm2.py](../../third_party/opentpu/opentpu/llm/lfm2.py) |
| QWEN3 | [qwen3.py](../../third_party/opentpu/opentpu/llm/qwen3.py) |
| MTP | [mtp.md](../../third_party/opentpu/docs/mtp.md) |
| MTPY | [mtp.py](../../third_party/opentpu/opentpu/llm/mtp.py) |

**本稿为可评审设计讨论稿，需对 §13 的实质选择逐项确认后才能成为实现冻结版。**
