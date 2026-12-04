# 板级可观测性与测量口径 v1

日期：2026-11-25；对应 ROADMAP Step 6。本文冻结“以后怎样记录和比较”，本次没有硬件采集、驱动开发或 Step 7 自检实现。

## 1. 要解决什么问题

同样一句“生成一个 token 花了 100 ms”，可能指 PL 计算、等待专家回填，或者 PC 从提交到收到结果的全部时间。只有起止点、输入和缓存条件一致，数字才能比较。

本规范把一次用户请求、其中多次 PL RUN、其中的专家回填分别编号。原始报告保留实际测量值及来源，汇总工具计算统计量；缺测或不适用写 `null`，绝不补成 0。`0` 仅表示已经测量且确实为零。

依据均为本地固定版本：

- [上游 observability](../third_party/opentpu/docs/observability.md)：寄存器、计数器、trace 和上游板卡的语义。
- [顶层设计 Spec](HSA-MoE-ACC-v1_顶层设计Spec.md)：第 3、5、6、8 节的 PC–PS–PL 分工、可见性、回填和性能要求。
- [寄存器定义](../third_party/opentpu/opentpu/host/regs.py)与[板端主机实现](../third_party/opentpu/opentpu/host/board.py)：REGMAP 能力和 SNAP 行为的核对依据。
- [阶段 A 基线](qwen3-0.6b-baseline.md)：此前 INT8／FP4 的 ISA 数据；这些报告不能直接改标签变成实板性能。

上游固定提交为 `d84db55712aba0d40811d7762cb052f05d55b7e5`。上游 PCIe／DDR3 平台用于理解契约，ZCU102 的 PS 控制、网络链路、AXI 和 DDR 通路须另行验证，不假定其寄存器、能力或内存 beat 大小天然相同。

## 2. 证据等级与可比条件

`evidence` 必须是下列之一，工具禁止跨等级直接对比：

| 值 | 可以说明什么 | 不可据此说明什么 |
|---|---|---|
| `synthetic` | 人工数据能否被正确校验和汇总 | 任何模型或硬件性能 |
| `isa` | 软件数值、逻辑和指令统计 | 真实周期、利用率、DDR 带宽；`pl_runs` 必须为 null |
| `rtl` | 指定仿真假设下的周期和回压 | 真实板卡性能；环境中须记录 DDR 时延、回填和时钟模型 |
| `board` | 已记录平台与配置下的实测 | 未测平台、输入或模型的表现 |

每个输入 JSON 只对应一个固定 prompt、配置和冷／暖缓存条件，重复请求是统计样本。不同 prompt 分别形成报告，不合并其 P95。成功且非预热的请求纳入统计；预热、错误、超时分别计数，不把超时当成快速完成。统计必须连同失败率、排除数量阅读。

默认对比要求整个 `condition` 相等，包括环境和嵌套字段。唯一允许的显式变化用 `--vary` 声明：`implementation_id`、`quantization`、`architecture`、`clock_khz`、`transport`；可重复指定，但改变多项时不能把差异归因于其中一项。模型版本、原始 checkpoint 哈希、输入 token、采样、上下文配置和冷暖缓存不允许豁免。不同缓存实验分别汇报，不能包装成同条件加速比。

## 3. 时间边界与单位

| 字段／指标 | 起点 → 终点 | 单位与统计样本 |
|---|---|---|
| `ttft_ms` | PC 请求进入处理（分词前）→ PC 发出首个生成 token 的流事件 | ms；每请求一个值；不含浏览器网络／渲染；没有生成 token 则 null |
| `prefill_host_ms` | PS 开始准备本请求 prefill 输入 → PS 完成最后一块 prefill 输出的可见性处理 | ms；包含必要同步、控制、分块、回填和结果读取；不含 PC 分词／首 token 采样 |
| `decode_step_ms` | PS 开始准备上一采样 token → 下一位置 logits 已读出并可供 PC 获取 | ms 列表；每个实际反馈 token 一项，含控制、同步和等待 |
| `inter_token_ms` | PC 连续两次发出生成 token 的流事件之间 | ms 列表；含传输、采样等；与 PS decode 用时不同 |
| `cycles`／设备时间 | 一次 RUN 的硬件周期计数／其运行时钟 | cycles；设备 ms = cycles / clock_khz；不是完整请求耗时 |
| DDR 窗口带宽 | 同一组一致 SNAP 的读／写字节增量 ÷ UPTIME 窗口时间 | B/s；说明是否含 LOAD、其他活动 |
| PC–PS／PS–PL 搬运 | 发送方开始该负载传输 → 接收端已确认该负载完成（PS–PL 含所需可见性） | 字节与 ms；方向必须固定 |
| 专家等待 | 消费者确认缺失并阻塞 → 本次专家数据可见、代数核验完成并可继续 | ms；串行 mailbox 首版；不能把重叠等待简单相加为总耗时 |

PC、PS 各自用本机单调时钟计算差值；不得直接相减两台机器的时间戳。PC 的 TTFT／token 间隔与 PS 的阶段用时分开记录，不强行相加。冷启动模型装载时间若采集，作为单独扩展指标，不能混入有些请求的 TTFT 而从其他请求剔除。

生成 N 个 token，通常只把前 N−1 个反馈模型，因此 `decode_step_ms` 和 `inter_token_ms` 长度为 `max(N−1,0)`，未采集时整个列表为 null。首 token 来自 prefill；不额外执行一次 decode 凑成 N 次。分块 prefill 可以有多次 RUN，其单 RUN 分位数不能冒充整段 prefill 延迟。

生成阶段吞吐 `generation_tokens_per_s = (N−1) × 1000 / sum(inter_token_ms)`，仅在 N≥2 且区间总时间大于 0 时计算；它不含 TTFT。工具输出各请求吞吐的统计，不把它称为“全流程吞吐”。浏览器端 TTFT 应另设名称和时间边界，不能覆盖这里的字段。

P50／P95 采用 **nearest rank**：排序后取第 `ceil(p × n)` 个数（从 1 起），均值为算术平均；不插值。TTFT 按请求统计，decode／token 间隔按列表中的步统计，另外给出每请求 decode 均值。样本少于 20 时 P95 常常只是最大值，应视为弱证据；后续实板建议每条件至少 20 次有效请求，保留全部失败和预热记录。

## 4. 完成、SNAP 与计数器规则

未来采集器必须落实以下规则，本工具仅验证所提交记录，不能证明生产者真的正确操作了硬件：

1. 写输入／权重后完成必要的缓存同步，才启动 RUN 或发布槽有效标志；读输出要依次确认 **HALTED → WR_IDLE → 所选一致性模式要求的同步／可见性处理**。WR_IDLE 表示控制器接收完写入，并不替代 CPU 缓存一致性处理。完成记录三项都必须为 true；即使无需显式同步，也要在来源说明中记录理由。
2. 超时／中止要单列失败。上游停止顺序为 CTRL=0 后等 WR_IDLE，再写 DRAM、LOAD 或启动下一轮；Step 6 不实现该控制流程。
3. `CYCLES` 是单次 RUN 计数；CLEAR 只清单次计数，不清 free-running 计数。64 位自由计数器通过 SNAP 一次锁存，读低／高字；核对 SNAP 序号在读取前后相同，冲突时重试，重试仍失败必须记无效，不得伪称一致。
4. before／after 必须来自同一复位代号、同一计数集合，且 UPTIME 增量大于 0。工具拒绝下降值，不猜测是回绕还是复位；生产者应在边界拆分。REGMAP<2 无自由计数器；MXU_STARVE 要求 REGMAP≥3。不支持的寄存器不得用 `0xDEADBEEF` 参与计算。
5. 窗口必须标明 `run_only`、`load_and_run` 或 `window`；RUN-only 表示 LOAD 完成之后取前快照，后快照在完成之后取得，期间可包含主机控制空隙。严格逐拍 RUN-only 很难由主机 SNAP 保证，故保留 UPTIME 实际窗口，不强制其等于 CYCLES。LOAD 读取也会进入 DRAM_RD；窗口含 LOAD 时必须如实标记。

| 原始计数 | 用途／公式 | 解释限制 |
|---|---|---|
| UPTIME | 计数窗口周期；窗口 ms = ΔUPTIME / clock_khz | 与一次 RUN 的 CYCLES 边界不同 |
| RUNNING、MXU_BUSY、MXU_MAC、VPU_BUSY、QNT_BUSY、DMA_BUSY | 各自 Δcounter / ΔUPTIME | 单元可重叠，比例之和可超过 100%；不等于串行时间占比 |
| TMEM_DENY、DRAM_WAIT | 回压周期 / ΔUPTIME | DRAM_WAIT 仅看请求未被接收，接收后回数慢也会成为瓶颈 |
| DRAM_RD／DRAM_WR | beat 事件增量 × `dram_beat_bytes` | 上游当前板卡为 64 B；ZCU102 须按实际接口填写；不是端口请求数 |
| MXU_STARVE | 流权重时无 chunk 的周期比例 | systolic 实现还可能在行未填满时 blocked，单看 STARVE 会低估等待 |
| INSTR | 退休指令事件增量 | 不是周期，不可用每条固定耗时推算性能 |

不把 `MXU_BUSY−MXU_MAC` 全部归因于 DDR，它还包含仲裁、排空等因素。DDR 请求字节、专家回填字节、PC–PS 字节属于不同边界，不能相加称为“总内存流量”。

Trace 为可选诊断：先清空、启用并记录捕获模式，HALTED 后等 TRACE BUSY 清除再读取；保留 depth、count、drop、环形截断信息及原始 trace 路径／哈希。`drop=0` 不代表首尾没有环形覆盖或 STOP_WHEN_FULL 截断。存在丢失／截断时不能靠该 trace 声称全请求模块占比。trace 解析不在本工具范围。

## 5. JSON 输入契约：observability-v1

编码为 UTF-8，禁止 NaN／Infinity。下面字段均必需（标明可为 null 的字段也须写出）；对象额外字段可作为扩展保留，工具不保证验证扩展字段的语义。

| 路径 | 类型／约束 | 内容 |
|---|---|---|
| `schema_version` | 固定字符串 | `observability-v1` |
| `evidence` | 枚举 | synthetic／isa／rtl／board |
| `condition.model` | 对象 | `id`、`revision`、`weights_sha256`（64 位小写十六进制；指原始锁定 checkpoint） |
| `condition.quantization` | 非空字符串 | 完整格式，如 `fp4+int8-head` |
| `condition.workload` | 对象 | `prompt`、`prompt_token_ids`、`sampling: greedy`、`max_new_tokens`、`batch_size: 1`、`context_capacity`、`prefill_chunk` |
| `condition.cache_state` | cold／warm | 冷：重新初始化专家缓存；暖：按明确的固定预热过程准备。不是操作系统页缓存的同义词 |
| `condition.target` | 非空字符串 | 板型／target；合成数据须明确写无板 |
| `condition.implementation_id` | 非空字符串 | 被比较的软件／硬件方案 ID |
| `condition.architecture` | 非空对象 | 真实实验记录完整 target 配置、MXU_IMPL、通道／存储设置等；不可仅记录一个猜测参数 |
| `condition.clock_khz` | 正数或 null | 运行核心时钟，不是期望频率；board 必须为正数，来源另记 |
| `condition.environment` | 非空对象 | OS、Python／依赖、主机、PS 服务、驱动版本；RTL 另记仿真假设 |
| `condition.transport` | 非空对象 | 链路、协议版本、方向约定、同步模式；真实板上另记协商速率与配置 |
| `provenance.source_sha256` | 非空哈希映射 | 脚本、Spec、target／RTL 等来源指纹 |
| `provenance.bitstream_sha256` | SHA256 或 null | board 必须有实际 bitstream 哈希 |
| `samples` | 非空列表 | 一项一个请求，包括预热和失败 |

真实实验的额外必备说明可放在 `provenance` 扩展字段：上游提交、实际 BUILD_ID、REGMAP／CAPS、模型资产清单、采集命令、时钟依据、地址窗口／一致性模式、冷暖准备方法、原始日志路径及哈希。Git 不可用时记录 null；本工具不调用 Git，也不加载或下载模型。生产者须核验文件哈希，工具仅检查格式并为输入 JSON 本身计算 SHA256。

每个样本的字段：

| 字段 | 类型／说明 |
|---|---|
| `request_id`、`session_id` | 非空字符串；request_id 在报告中唯一，session_id 标识会话 |
| `status`、`warmup` | ok／error／timeout；布尔值。失败或预热记录只要求这四个标识字段，建议补错误原因和日志引用 |
| `output_tokens` | 成功请求生成的 token 数，含被采样但未反馈的最后一个 token；0 到 max_new_tokens |
| `timing` | `ttft_ms`、`prefill_host_ms` 为非负有限数或 null；`decode_step_ms`、`inter_token_ms` 为非负数列表或 null |
| `pl_runs` | null 或非空列表；ISA 必须 null；成功 board 请求必须有完成记录 |
| `experts` | null（稠密模型／未采集）或 `{lookups,hits,misses,refill_bytes,wait_ms}`；计数／字节为非负整数，等待为非负 ms |
| `transfers` | null（未采集）或列表；空列表表示完整观察但无事件 |

一次 PL RUN 的结构：

```json
{
  "run_id": "req1-prefill-chunk0", "phase": "prefill", "cycles": 1000,
  "completion": {"halted": true, "wr_idle": true, "output_visible": true},
  "counters": {
    "regmap": 3, "scope": "run_only", "dram_beat_bytes": 64,
    "before": {"reset_id": "boot1", "consistent": true,
               "values": {"UPTIME": 100, "MXU_BUSY": 50, "DRAM_RD": 10}},
    "after":  {"reset_id": "boot1", "consistent": true,
               "values": {"UPTIME": 1100, "MXU_BUSY": 550, "DRAM_RD": 12}}
  }
}
```

此处仅为**合成示例**。`phase` 为 prefill／decode，run_id 全报告唯一。`counters` 可为 null；若提供则要有上述字段，values 至少包含 UPTIME，其他仅填写支持且采集到的计数。缺失读／写计数不会变成零。快照是否一致由未来采集器核对后填写；工具没有访问寄存器的能力。

专家命中按 `(session, run, token位置, layer, logical_expert)` 的一次逻辑查询定义；`hits+misses=lookups`，不把轮询／重试重复算缺失。只计算路由专家，共享专家单列扩展。工具汇总命中率为 `sum(hits)/sum(lookups)`，不平均各请求百分比；无查询则命中率 null。回填字节使用实际专家传输负载，明确是否包含尺度、对齐和槽 padding，失败重试字节也须纳入实际传输。缺失次数不自动等于回填事务数：合并、预取和重试会改变两者关系。

专家事件原始日志建议包含 request/session/run、token位置、layer、expert、slot、generation、事件类型、字节、开始／结束时间及状态；按 Spec 检查代数和过期响应。v1 工具仅消费最终聚合计数，不替代这类协议检查。

每笔搬运记录示例为 `{"path":"pc_ps","direction":"write","bytes":2048,"elapsed_ms":2}`。path 为 pc_ps／ps_pl；write 固定表示 PC→PS 或 PS→PL，read 为反方向；bytes 是该边界实际负载，不能拿标称链路速率代替。单笔耗时必须大于零，计时精度不足时应延长测量或记缺测。

工具的链路服务吞吐为 `sum(bytes) × 1000 / sum(elapsed_ms)`，不是各笔速率平均，也不是并发时间窗总带宽。多个事件重叠时，它只描述服务时间口径；整窗有效带宽需要单独记录实际窗长，不能借用这个值。

## 6. 工具输出与运行

工具只使用 Python 标准库，处理小 JSON，不依赖 PyTorch／NumPy，不用模型权重。每次输出新目录，目录已存在会拒绝执行。默认输出为 `output/observability/<UTC时间戳>/report.json`，不会覆盖历史。

先运行最小测试，它会生成明确标记的合成输入，以及成功／拒绝案例的报告：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
& '.\.venv\Scripts\python.exe' tests/test_observability_report.py
```

终端打印本轮 `output/observability-tests/<时间戳>/report.json`。其同目录 `baseline.json`、`candidate.json` 可用来学习完整输入结构；它们的模型名和数据均为 synthetic，没有真实权重。

汇总／对比命令（用本轮真实路径替换占位符）：

```powershell
& '.\.venv\Scripts\python.exe' tools/observability_report.py '<基线JSON绝对路径>'
& '.\.venv\Scripts\python.exe' tools/observability_report.py '<基线JSON绝对路径>' '<候选JSON绝对路径>' --vary implementation_id
```

输出字段：

| 字段 | 含义 |
|---|---|
| `passed` | 仅表示输入契约、汇总／对比校验成功；不等于模型正确、优化有效或实板验收通过 |
| `inputs`、`tool_sha256` | 输入绝对路径和原文件 SHA256、工具 SHA256，便于追溯 |
| `summaries[].requests` | 全部、纳入及按预热／错误／超时排除的数量；预热优先计入预热类别，不重复计数 |
| `summaries[].metrics` | 每项 n、missing、mean、p50、p95、min、max；没有值时统计量为 null |
| `summaries[].pl_request_coverage` | 有多少成功请求提供了 PL RUN 记录；不能靠一条已知 RUN 隐藏其他请求缺测 |
| `summaries[].pl_runs` | 每 RUN 的周期、换算时间、原始增量、窗口范围、窗口利用率及 DDR 带宽 |
| `summaries[].experts`、`links` | 专家总量、命中率和缺测数；分路径／方向的搬运服务吞吐 |
| `comparison` | baseline→candidate 的条件声明、统计均值差和变化百分比、链路吞吐／专家总量差 |

`pl_request_total_ms` 是一个请求记录的全部 RUN 设备时间之和，前提是生产者完整记录，**不含 RUN 之间的主机间隔**。`pl_prefill_ms`／`pl_decode_ms` 是逐 RUN 分布，二者不能替代 PS 端整段阶段时间。工具无法从 JSON 证明没有漏记 RUN；未来采集器要核对请求与程序调度记录。

部分缺测时汇总仍输出已有值和 missing，但对比不计算该指标均值差；PL 指标还要求两边所有纳入请求都有 RUN 记录。百分比以基线均值为分母，基线为 0 时返回 null，避免无穷大。链路对比要求两侧所有纳入请求都观察了 transfers，专家对比同理；专家总量差仍须结合请求数量理解，不是按 token 归一化结果。

退出码 0 表示成功输出；输入不合法／条件不兼容时退出码 1，并在新目录写失败 report 和原因。参数错误或指定目录已存在也非零，且不修改旧目录。工具不替代生产者完成测量、哈希核验和正确性评估。

## 7. 后续实板应补充的证据与本次边界

首次接板前仍需明确：ZCU102 可用地址和 DDR 容量、实际时钟与 beat 字节数、支持的寄存器／计数器、HP／HPC／缓存一致性方式、PC–PS 链路、RUN 完成与取消处理。这些是后续板级工作的输入，本次不编写板级采集器或自检骨架。

真实模型报告须补齐锁定资产与完整配置，不能照搬 synthetic 的占位哈希。稠密 Qwen3-0.6B 没有专家缓存命中率，应记 null；MoE 阶段有真实路由和回填事件后才能填写。实际测不到的指标应说明原因，而不是用估算数伪装实测。

顶层 Spec 还要求同器件、同约束的 LUT、FF、DSP、BRAM、WNS 和实现频率。未来应在来源扩展中保存 Vivado 版本、器件、约束／target、实现报告路径和 SHA256，并区分综合估算与布局布线结果；本次没有运行 Vivado，不给硬件资源占比。功率同样须区分实测、估计及测量范围，不能从某一路电源推算整板。

本次最小测试只证明公式、缺测处理、条件兼容检查、错误输入拒绝和历史结果保护符合契约；没有验证计数器在 ZCU102 上存在、时钟准确、真实回填正确或硬件性能改善。
