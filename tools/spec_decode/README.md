# LFM3 推测解码 | 功能 ISA 接入

从团队仓库根目录运行，测试环境 Python 3.12。以下验证使用三层随机模型，无需下载权重、开发板或 Vivado。

~~~sh
python -m pip install -r tools/spec_decode/requirements.txt
python -B -m pytest -q tests/test_spec_decode_generate.py
python -B -m tools.spec_decode.run_multi
~~~

## 直接调用

~~~python
from tools.spec_decode.generate import generate
from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture

arch = reduced_architecture()
target = LFM3ISATarget(arch, RandomWeights(arch))
result = generate(target, [1, 2, 3, 4, 5, 6], max_new_tokens=7, mode="rows2")
print(result.token_ids, result.finish_reason, result.committed_inputs)
print(sum(r.accepted_drafts for r in result.rounds))
~~~

每次调用独占并重置 target。已有会话需续算时直接使用 MultiSpecSession.advance。
输入为已分词的整数序列，max_new_tokens 含预填充产生的首个 token。提示词长度加预算最多 128。
传入 eos_ids 指定结束符。返回值只含新增 token，包含命中的结束符。最后一个输出 pending_token 尚未写入历史状态，committed_inputs 含提示词。
发生异常时丢弃本次会话，使用可信输入重新开始。

| mode | 执行路径 |
|---|---|
| off（默认） | 普通贪心解码 |
| serial | E4-A，按次序验证 n-gram 草稿 |
| rows2 | E4-B，最多同时验证两个位置，缺少草稿或尾轮预算不足时执行单行 |

正式模型用 LFM3ISATarget.from_checkpoint(model_dir) 创建 target，按模型模板分词并传入对应结束符。
四行仍超出当前正式模型 TMEM 预算。状态发布使用 CPU 内存。未验证整机时延或板端一致性。

## 验收入口

- Spec §5、§6、§9 见上述 pytest 和 run_multi。前者对照三种路径的输出与最终状态，后者强制各拒绝位置，对照每步输出分数与状态。强制候选仅用于覆盖分支。
- Spec §10、§11 可运行 python -B -m tools.spec_decode.workload --help 查看正式权重对照参数。仅统计指令模拟器访问及主机耗时。
- 复用现有 boards/zcu102 模型适配器及 third_party/opentpu。需要团队仓库原有目录结构。

## 正式模型对照

准备本地 LFM3-Omni-2B 权重、config.json、generation_config.json、分词器和聊天模板。将 MODEL_DIR 替换成模型目录的绝对路径，后续运行保持相同路径写法。权重文件路径也参与缓存指纹。缓存文件绑定打包代码、配置和权重，指纹不一致时指定新文件。每次选择新的报告路径。

~~~sh
python -B -u -m tools.spec_decode.workload --model MODEL_DIR --cache output/packed/image.bin --output output/comparison.json
~~~

该命令会执行串行和双行两条路径以便对照。接入应用只需调用 generate 一次。查看报告中的 generated_ids、accepted_drafts、discarded_rows 和 committed_steps。主机模拟耗时不能换算成板端加速比。

## 集成边界

- session.py 定义单行调度与 n-gram 草稿。无匹配时仅处理已有的待输入 token。
- rows.py 编译多行指令，multi_session.py 验证草稿，state_commit.py 发布接受前缀的 KV 和卷积状态。拒绝时保留正式模型给出的纠正 token。
- runtime_session.py 单独验证模拟传输下的提交协议。generate 使用本机状态发布，未连接真实 DDR。
- 如需逐轮消费结果，预填充一次后将首个输出作为 seed，调用 MultiSpecSession.advance 时传入剩余生成预算，不包含 seed。异常退出后从可信前缀重建。

## 固定小样本验收（Spec §5.3）

从根目录运行，模型目录与缓存文件按本机设置，报告路径须未被占用。

~~~sh
python -B -u -m tools.spec_decode.workload --model MODEL_DIR --cache output/packed/image.bin --prompts tools/spec_decode/acceptance_v1.json --output output/acceptance.json
~~~

五个文本域各两条，转写类直接提供转写文字。仅用于检查流程和小样本行为。报告须同时检查 state 和 passed，运行中的 by_domain 为部分结果。
acceptance 的分母是实际草稿数，无草稿时为 null。proposal_coverage 为有候选的轮次占比。
pi1 为接受一个候选的轮次占全部轮次的比例。emitted_per_round 按实际输出计入截断和结束符，排除预填充的首个 token。
draft_cpu_ns 记录主机上提议函数的累计墙钟纳秒，含无候选调用。各轮检查 pending、状态提交位置、分数和状态哈希。
这些值不衡量回答的事实正确率或硬件加速比。

## 园区演示边界与访存核算

依据 configs/hsa-omni-b-campus.json，Demo v1 推迟 E4。本目录是独立的开放域贪心实验，默认关闭，不修改 E3 Prefill 或园区服务。当前 128 位置上限不足以处理园区标准长输入。未接入 1024 上下文、256 滑窗物理环回、前缀快照或逐步 GBNF 约束，不能据此宣称通过 TB-240。

运行 python -B -m tools.spec_decode.audit output/acceptance.json 复核已完成报告。仅合计解码阶段矩阵指令的主干、输出层及 KV 逻辑读取字节，不含预填充、LD/QST、状态复制、总线开销或硬件计数。
## 容量、恢复与三路对照

- python -B -m tools.spec_decode.probe_capacity --all-positions --model-config MODEL_CONFIG_JSON --output output/capacity.json 遍历 128 位置原型中所有合法起点，固定末位置留作输出。按上游功能模型的 4096 条指令限制检查，ACT 行数是配置值。四行超限时调用方选 rows2，尾轮降单行。
- python -B -m pytest -q tests/test_spec_decode_recovery.py 使用团队 SDK 模拟传输。发生故障后关闭旧后端，在新模拟存储中重放已发布前缀，校验摘要和待输入 token，再继续生成。仅支持无状态 n-gram，不处理真实 DMA 在途写入。
- python -B -u -m tools.spec_decode.reconcile output/acceptance.json EXISTING_EMPTY_DIR 在同一台机器复用固定验收报告中的模型和缓存路径，增加 E4-A 串行推测对照及受控边界验证。先创建空输出目录，避免覆盖结果。
