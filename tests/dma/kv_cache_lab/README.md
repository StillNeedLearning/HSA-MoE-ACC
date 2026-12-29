# DMA 与 KV Cache 仿真实验

这里验证上游 OpenTPU DMA 的搬运与等待行为，以及滑窗 V 的存储、写合并、转发和预取候选。正式接口见 [DMA-SE Spec](../../../docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_DMA-SE模块设计Spec.md)。本目录不替换 `rtl/dma` 实现，不代表团队 T1–T7 或板端验收通过。

## 快速复现

在本目录中使用 Windows、Python 3.10+ 和 Vivado 2024.2。若工具未加入 PATH，可设置环境变量 `KV_BIN` 指向 Vivado 的 bin 目录。下列两项测试无需模型或板卡。

```powershell
python -B prepare.py --smoke
python -B stream/dma_lesson.py run
python -B stream/unit.py smoke
```

- 准备脚本从仓库的 [OpenTPU](../../../third_party/opentpu/) 取本地仿真副本，生成 1 KiB FIFO 及可重复的合成输入。MXU 的三处 XSim 兼容处理见 `stream/provenance.py`。上游 [Apache-2.0](../../../third_party/opentpu/LICENSE) 和 [第三方声明](../../../third_party/opentpu/THIRD_PARTY.md) 沿用仓库现有文件。
- DMA 用例直接实例化上游 DMA 和 TMEM，覆盖 230 组 LD/ST、9 组 WAITW，以及 1 组故意接错排空信号的反例。检查返回、掩码、保护字、写确认与超时。外部存储由测试台模拟。
- 写合并冒烟测试用 3 个位置检查转发和末批写回。关闭转发的对照仿真应在第一个字发现错误，外层脚本会检查这个预期失败。以脚本退出码和 PASS 输出为准。
- `runs/` 存放本次运行输出。`check_stream.cmd`、`check_results.cmd` 和部分波形入口依赖已归档的本地 `results/`，空白检出时使用上面的 run / smoke 命令。

## 需要模型输入的实验

合成输入只用于写合并模块测试。完整实验需自行提供允许使用的 L4 FP32 数组包，包含 513 个位置，q 为 16 个查询头，k、v 各为 4 个头，每头 128 维。安装上游 Python 依赖并将仓库内的 `third_party/opentpu` 加入 PYTHONPATH。以下导出会重新生成本地输入文件，请在独立实验目录中运行。

```powershell
python -B prepare.py
python -B export_vectors.py layer4.npz data
python -B reference.py
python -B stream/export_acts.py layer4.npz
python -B stream/export_qst.py layer4.npz
python -B stream/vectors.py
python -B stream/qst.py demo
```

输入、波形、综合报告和仿真日志均不纳入版本控制。实验中的等待时间、带宽与资源估算需要用目标平台复核。
