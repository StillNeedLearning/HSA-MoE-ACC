# ZCU102 板级自检骨架：仅支持无板干跑

对应 ROADMAP Step 7。这里检查主机控制流程和输出读取的先后关系，不执行 Qwen、ISA、RTL 或真实硬件；没有进入 Step 8。

## 1. 本次搭建了什么

`selftest.py --dry-run` 使用内存中的模拟寄存器和缓冲区，完成以下流程：

```text
核对模拟 ID／REGMAP → 观察 WR_IDLE、核对内存就绪
→ SCRATCH 写入／读回／恢复
→ 写合成命令及输入 → 同步给设备 → LOAD → 等待装载完成
→ CLEAR → RUN → 确认 RUN 接受 → 等待 HALTED
→ 等待 WR_IDLE → 同步给 CPU → 读取并核对合成输出
→ CTRL=0 → 再观察 WR_IDLE，确认安全停止
```

寄存器偏移、控制位和错误位只读引用自固定上游 [regs.py](../../third_party/opentpu/opentpu/host/regs.py)。控制顺序对照 [Board.start/wait/stop](../../third_party/opentpu/opentpu/host/board.py) 和 [统一测量规范](../../docs/observability-plan.md)，未修改上游。入口只加载常量模块，不导入 `Board`、驱动、PyTorch 或模型；同时禁止生成上游 Python 字节码文件。

模拟任务是把字节 `[0,1,127,255]` 分别加 1（模 256），期望得到 `[1,2,128,0]`。`COMMAND` 是模拟器识别的标记，**不是 OpenTPU 指令程序**；0x1000／0x2000／0x3000 仅是模拟地址，不能拿去写 ZCU102 物理内存。REGMAP=5、两通道就绪等也只是本模拟配置，不能说明 ZCU102 已具备这些接口。

## 2. 为什么 HALTED 后还不能直接读取

HALTED 表示执行核停止，不保证此前发出的所有写入已经被内存控制器接收。WR_IDLE 用来确认这部分写入已完成，之后还需要按 CPU／设备的一致性方式处理缓存，CPU 才能读到正确数据。

模拟器特意保留两份数据：设备内存和 CPU 缓存。CPU 最初只能看到 `OLD!`；第一次出现 HALTED 时，WR_IDLE 仍为 0；后续状态读取才推进写回。即使 WR_IDLE 变为 1，不调用 `sync_for_cpu()` 仍不能读取输出。因此测试不是直接把三个完成标志写成 true，而是让控制器真实经过这些模拟状态，并用事件回放再次检查顺序。

失败也有写回风险：`CTRL=0` 停止运行后，尚未完成的写入不会被取消。程序会再次等待 WR_IDLE；如果仍超时，明确记录未排空并隔离该模拟传输对象，禁止向其写内存或重新 LOAD／RUN。不会自动重试整个任务，也不会继续读输出。ID／寄存器配置不匹配时，不发送控制写入。

## 3. 运行与输出

在仓库根目录，使用项目虚拟环境；完全离线，无需连接板卡或准备模型：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
& '.\.venv\Scripts\python.exe' boards/zcu102/selftest.py --dry-run
& '.\.venv\Scripts\python.exe' boards/zcu102/test_selftest.py
```

正常干跑退出码为 0，终端打印实际报告路径。默认输出：

```text
output/zcu102-selftest/<UTC时间戳>/report.json
output/zcu102-selftest/<UTC时间戳>/validation/report.json
output/zcu102-selftest/<UTC时间戳>/validation.log
```

第一份是不可覆盖的原始 `observability-v1` 报告，含 `selftest.events`；第二份是自动调用现有 `tools/observability_report.py` 生成的校验／汇总报告。校验器通过项目 Python 子进程运行，会记录原始 JSON 的 SHA256；程序不会在校验后改写原始报告。

也可独立复核（替换为终端打印的真实路径）：

```powershell
& '.\.venv\Scripts\python.exe' tools/observability_report.py '<原始report.json绝对路径>'
```

可选 `--output '<新目录>'`；已存在的目录会直接拒绝，保留全部旧结果。`--poll-budget 8` 是模拟状态读取次数上限，允许 1～1000，**不是秒，也不是硬件时限**；模拟器不 sleep，不根据电脑快慢判断成功。未提供 `--dry-run` 时退出码 2，不创建实验目录、不访问硬件。

## 4. 报告怎样阅读

| 字段 | 含义 |
|---|---|
| `evidence: synthetic` | 明确没有真实测量 |
| 顶层 `passed` | 此轮模拟自检、事件顺序检查、输出核对及停止排空成功 |
| `selftest.status/error` | 成功、错误或超时，以及失败原因 |
| `selftest.ordering_audit` | 事件回放中的顺序约束是否成立；失败路径的合法前缀也可为 true，不能单看此项判断成功 |
| `selftest.cleanup` | 是否尝试停止、是否确认 WR_IDLE、排空失败原因 |
| `selftest.events` | 按 seq 排序的寄存器调用、内存写入、设备写回、同步和输出读取记录 |
| `selftest.actual_hex/expected_hex` | 合成输出及期望值；失败且未读输出时 actual 为 null |
| `provenance.source_sha256` | 入口、说明文档、上游依据、测量规范和校验工具指纹 |

为兼容 v1 必需字段，`model` 明确使用 synthetic 名称，`weights_sha256` 实际是合成输入负载哈希；`prompt_token_ids: [0]` 等仅为结构占位，不是真实 tokenizer 结果。报告同时写明这些区别；没有冒用已锁定的 Qwen 权重哈希。

本任务没有生成 token，因此 `output_tokens=0`。`clock_khz`、全部性能时间、`pl_runs`、专家和搬运指标均为 null：没有把模拟轮询次数、Python 耗时或合成数据量包装成 PL 性能。控制完成证据放在 `selftest` 扩展对象中，而不是给内存自检虚构 prefill 周期。

校验报告的 `passed=true` **只说明 v1 结构和统计约束合法**；它不检查扩展对象中的控制事件。本入口另做事件回放，两者必须同时成功，CLI 才退出 0。

## 5. 故障注入与测试

```powershell
& '.\.venv\Scripts\python.exe' boards/zcu102/selftest.py --dry-run --scenario halt-timeout
& '.\.venv\Scripts\python.exe' boards/zcu102/selftest.py --dry-run --scenario write-timeout
& '.\.venv\Scripts\python.exe' boards/zcu102/selftest.py --dry-run --scenario axi-error
```

这些命令预期退出码 1：

| 场景 | 模拟行为 | 必须观察到 |
|---|---|---|
| normal | 先 HALTED，后 WR_IDLE | 等待写回、同步、读到正确字节 |
| halt-timeout | 核一直不 HALT，但停止后写入可排空 | CTRL=0 后等待 WR_IDLE；不读取输出 |
| write-timeout | HALTED 后写入永远不完成 | 不同步／读取输出；停止排空失败，隔离对象 |
| axi-error | 单独出现 AXI_ERR | 即使没有 ERROR 位也判失败、执行停止排空、不读取输出 |

纯失败报告仍保留正确的失败状态，不伪造一个成功样本让校验器通过。现有汇总工具要求至少一条成功且非预热的请求，因此这类报告的 `validation/report.json` 会以“无成功请求”拒绝，这是预期结果。

最小测试还检查：提前读／同步输出、缺少输入同步、停止后立即复用缓冲、SCRATCH 恢复、错误 ID／REGMAP／内存就绪、输出值不符、事件被重排、真实模式拒绝、报告 SHA256 一致及禁止覆盖。测试报告在新的 `output/zcu102-selftest-tests/<UTC时间戳>/report.json`，CLI 故障案例的原始证据也保存在该目录下。

## 6. 真实接口与 Qwen3-0.6B 的接入边界

未来传输适配器需要实现 `reg_read`、`reg_write`、`mem_write`、`sync_for_device`、`sync_for_cpu`、`read_output` 的语义，并具备设备独占、地址／能力校验、真实时限和错误处理。当前 `prepare` 的 profile、命令、地址、轮询和模拟状态都是测试专用，不能只把 MockTransport 换成 MMIO 就上板。

接入 Qwen3-0.6B 冒烟前，需要另外完成：

1. 确认 ZCU102 可达 DDR 地址、实际可分配容量、对齐、时钟、寄存器能力及 PS 缓存一致性方式。
2. 用已锁定资产和匹配 target 的真实编译程序替换合成命令；保留量化格式、资产哈希和完整配置；验证程序、等待项和设备能力匹配。
3. 将输出字节核对替换为真实 logits／token 对照，采集实际 RUN 完成记录，才可填写 `evidence: board` 和实测时间、周期等字段。

本次没有实现驱动、位流、DDR 通路、专家回填、模型上板或真实性能测试；没有改写阶段 A／B 已验收的脚本与规范，也没有进入 Step 8。
