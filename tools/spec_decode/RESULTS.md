# LFM3-Omni-2B 推测解码首版实验记录

## 结论与适用范围

建议保留默认关闭的双行实验入口。十条短输入上，同格式贪心结果和已提交状态一致。权重读取减少，额外计算与通信能否抵消节省仍待测量。园区 Demo v1 延期采用 E4，本实验不更改 E3 或园区默认路径。

正式模型数据来自开发基线 6c577ba，复核了候选包中原报告记录的五份源码哈希。主干兼容性另在 5b9e2b1 副本验证，未在新基线上重跑全部 2B 推理。平台为 Windows、Python 3.12、OpenTPU 功能 ISA 模拟器。使用 24 层、128000 词表、适配器 fp4-subvocab 配置且不限制词表，INT8 KV 和 FP32 卷积历史。上下文上限 128，贪心同分取最小全局编号。未测跨精度质量。

- model.safetensors SHA-256  76c0ec2c3e27832fb19f886d5eb0afe37f03c5c32c4a796a7ce08cef119d2763
- acceptance_v1.json 经 JSON 解析后按键排序序列化的 SHA-256  933fc2fd144ae6681cc111d6312b40b34f1c66e7f9b6b7d8845b1da3061f4e4d

## Spec §5、§10、§11 的自然输入对照

每类两条，转写场景直接输入转写文字。每轮根据已发布历史用最长 4 元组匹配，最多提议一个 token。首 token 由预填充生成，不计入下表。所有轮次包括无候选与结束符截断。分母为实际候选数，表内接受率不代表知识问答正确率。

| 类别 | 接受 / 提议 | 接受率 | 验证轮次 | 实际输出 | 丢弃行 | 逻辑矩阵读取降幅 |
|---|---:|---:|---:|---:|---:|---:|
| 对话 | 4/6 | 66.67% | 19 | 22 | 3 | 13.59% |
| 结构化与代码 | 2/8 | 25.00% | 25 | 27 | 6 | 7.36% |
| 复述与重复 | 8/9 | 88.89% | 10 | 17 | 2 | 41.09% |
| 两轮对话 | 5/8 | 62.50% | 8 | 12 | 4 | 33.21% |
| 转写文本 | 4/8 | 50.00% | 18 | 22 | 4 | 18.12% |
| 合计 | 23/39 | 58.97% | 80 | 100 | 19 | 19.93% |

普通、串行推测、双行推测在 100 步的输入、位置、决策、分数和有效状态 SHA-256 逐步一致。双行路径中 41 轮单行、39 轮双行，共计算 119 行。候选覆盖率 48.75%，全部轮次中 28.75% 接受候选，实际每轮产出 1.25 个 token。结束符截断使接受次数与节省轮次不同。

主干及词表权重逻辑读取从 105184499200 降到 84147599360 字节，KV 读取从 183534208 增到 219152384 字节。只统计执行的 MM 指令，不含预填充、LD/QST、提交、主机通信、物理突发。草稿提议函数累计墙钟为串行推测 2.5625 ms、双行 2.3835 ms。普通和双行主机模拟累计约 2407 s 和 2653 s，单次测量，主机睡眠干扰了另一次串行验证，不能作为三路硬件计时。

若单行耗时固定，忽略所有额外开销，39 轮双行必须在原来 59 轮单行的时间内完成，平均双行成本需低于单行约 1.51 倍。计入提交和通信后条件更严。未取得整机 P50、P95、能耗和物理流量，无启用依据。

## Spec §6、§8、§9、§11 的定向检查

- 正式几何试编译固定最后位置仅作输出。单行 127/127 成功，指令数峰值 1601，TMEM 峰值 41231 字。双行 126/126 成功，峰值 2453 条和 51736 字。四行 124/124 报 TMEM 分配耗尽。基于上游 4096 条指令与 65536 字限制，未证明 Profile B-v2 的 ACT 峰值、时序或全机容量。
- 正式权重在位置 0、6、7、13、14、124 分别强制命中与拒绝，检查前缀及下一步续算。位置 127 验证拒绝额外输入，未在该位置继续写状态。以上 13 项不计入自然接受率。
- 三层缩小模型配团队 SDK 和模拟 DDR。前三轮成功后注入 AXI 错误、首笔、中段、末笔写入失败和读回损坏。隔离后重放可信历史，用新模拟存储继续生成，核对逐步状态及最终存储字节。未覆盖真实在途 DMA、硬件复位或掉电。
- 尚未验收三行与五行拆组、正式四行、跨精度与输出变体、TB-240、1024 上下文、滑窗环回及 GBNF。接受率仅反映本固定小样本。

## 复现

从团队仓库根目录按 README 安装依赖。MODEL_DIR 使用本地官方模型目录，输出选择新目录。报告含本地路径，不随源码上传。

~~~sh
python -B boards/zcu102/lfm3_opentpu_baseline.py --self-test
python -B -m pytest -q tests/test_spec_decode_commit_protocol.py tests/test_spec_decode_generate.py tests/test_spec_decode_isa.py tests/test_spec_decode_multi_session.py tests/test_spec_decode_rows.py tests/test_spec_decode_runtime_session.py tests/test_spec_decode_session.py tests/test_spec_decode_text.py tests/test_spec_decode_transaction.py tests/test_spec_decode_acceptance.py tests/test_spec_decode_reconcile.py tests/test_spec_decode_recovery.py tests/test_lfm3_opentpu_baseline.py
python -B -m tools.spec_decode.probe_capacity --all-positions --model-config MODEL_DIR/config.json --output output/capacity.json
python -B -u -m tools.spec_decode.workload --model MODEL_DIR --cache output/packed/image.bin --prompts tools/spec_decode/acceptance_v1.json --output output/acceptance.json
python -B -m tools.spec_decode.audit output/acceptance.json
python -c "from pathlib import Path; Path('output/three_way').mkdir()"
python -B -u -m tools.spec_decode.reconcile output/acceptance.json output/three_way
~~~
