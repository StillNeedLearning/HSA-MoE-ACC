# 本地软件开发与微型 Qwen 验证

日期：2026-11-24。范围：Windows 上无板卡、无真实模型 checkpoint 的软件验证。

后续推进：[第二轮上下文状态与专家缓存回归](qwen-state-and-cache-regression.md)。本文的“下一步”保留第一轮结束时的安排，最新完成范围以第二轮记录为准。

## 1. 工作目录与 Git

原下载目录 `HSA-MoE-ACC-main` 保留；今后开发使用同级的正式 Git 克隆目录 `HSA-MoE-ACC`。

两者父目录为 `D:\Documents\ChatGPT\面向MoE网络的存储与权重搬运优化技术研究\基于OpenTPU的项目推进`。

正式副本来自 `https://github.com/StillNeedLearning/HSA-MoE-ACC.git`，起点提交为 `503c7845e18dd1d58a0bea80f7bd915f515a59de`。工作分支为 `test/software-baseline`。本轮不修改 main，也没有推送远程分支。

对比新克隆与原下载目录：OpenTPU 的 1138 个非缓存文件在统一 CRLF/LF 换行后内容一致，其中 1120 个文件仅换行不同。这说明已有基础算子实验可迁入当前团队版本；它并不单独证明团队导入版本与上游提交逐文件一致。

分支是本地的一条修改路线，提交是该路线上的存档点，PR 是将修改交给团队审查的入口。本机未配置 Git 作者姓名和邮箱，本轮如建立提交，使用命令级 Codex 工具身份，不冒用仓库其他成员身份、不更改全局身份。

## 2. 开发环境

| 项目 | 实际使用 |
|---|---|
| Python | 3.12.7，来自现有 Anaconda |
| PyTorch | 2.5.1+cu121，复用现有安装，实验在 CPU 执行 |
| NumPy | 1.26.4，复用现有安装 |
| pytest | 7.4.4，复用现有安装 |
| transformers | 4.57.6，安装到项目 `.venv` |
| huggingface-hub / tokenizers / safetensors | 0.36.2 / 0.22.2 / 0.8.0，安装到项目 `.venv` |

`.venv` 开启 `system-site-packages`，读取已有 PyTorch/NumPy，不重新下载大型包。新增四个包放在虚拟环境内，未升级或卸载全局包。这是复用现有环境的方案，不是完全封闭环境；今后全局包升级可能影响结果，因此报告记录实际版本。

可在仓库根目录重新准备环境：

```powershell
powershell -ExecutionPolicy Bypass -File tools/setup_software.ps1
```

此处 Bypass 仅用于这次子进程，不修改系统执行策略。脚本默认使用用户目录下 Anaconda，可用 `-BasePython` 指定另一个已经有 NumPy、pytest、torch 和 pip 的 Python。

普通网络沙箱不能解析 GitHub，联网克隆在允许联网的执行环境中成功。初次 venv 的 ensurepip 在沙箱临时目录写入失败，正式副本改用 `--without-pip --system-site-packages`，通过继承的 pip 将包安装到虚拟环境；安装时临时文件定向到项目 `output/tmp`。

Vivado 18.3 是用户现有工具，本轮未调用、未修改，也未验证其与后续板级工程/IP 的兼容性。软件验证不依赖 Vivado。Windows 的 `fcntl` 问题仍限制上游标准测试入口，详见基础算子记录。

## 3. 两个运行入口

在正式仓库根目录使用 PowerShell，无需激活环境：

```powershell
# 指令与基础算子：20 项上游测试 + 11 组算子实验
& '.\.venv\Scripts\python.exe' tools/software_baseline.py

# 微型 Qwen：完整模型计算及 prefill / decode 状态衔接
& '.\.venv\Scripts\python.exe' tools/tiny_qwen_baseline.py
```

退出码 0 表示全部检查通过。脚本将结果写入新的 `output/software-baseline` 或 `output/tiny-qwen` 子目录，已有目录不会被覆盖。`output` 和 `.venv` 不进入 Git。

## 4. 微型 Qwen 做了什么

模型使用 Qwen3 架构，2 层、隐藏维度 256、前馈维度 512、4 个 Q 头、2 个 KV 头、头维 128、词表 1000，总计 1,830,656 个参数。随机种子为 0，模型未经训练；随机权重在本机生成，没有下载 checkpoint 或 tokenizer。

模型输入是固定的 12 个 token ID：`850,636,511,269,307,40,75,16,175,813,649,912`，没有对应的自然语言测试句。

单 slice、D=128 的 ISA 配置模拟完整模型。不是 ZCU102 硬件配置，也未进行时钟建模。

```text
同一组权重与 token
 ├─ Hugging Face 模型 → fp32 输出
 ├─ OpenTPU NumPy reference → 数学参考输出
 ├─ OpenTPU 量化 emulation → 量化语义参考输出
 └─ 编译器 → ISA 指令 → 模拟器 → 实际输出
```

随后比较两种输入方法：逐 token step，以及分块 prefill。再由 prefill 的 logits 选择最大值 token，继续推进 4 步；另一条 step 路径接受完全相同的 token，检查输出是否逐位一致。最后新建一个 Engine，重新处理原始输入，验证输出可重复。

这里两条生成路径接收相同 ID，是为了固定计算历史，避免某次选择差异掩盖真正的数值问题。4 步都是模型输入推进，最后位置应为 16。随机模型可能重复生成同一 ID，这与未训练权重有关，不能作为聊天质量结果。

## 5. 已完成的验证与结果

单 slice 运行：`output/tiny-qwen/20261124T070138932695Z/report.json`。

| 检查 | 实际结果 | 通过要求 |
|---|---:|---:|
| NumPy reference 对 HF 的最大绝对差 | 1.073e-6 | < 1e-4 |
| ISA 对 HF 的最小余弦相似度 | 0.9995446 | > 0.998 |
| ISA 对量化 emulation 的最小余弦相似度 | 约 1.0 | > 0.9995 |
| prefill 对逐 token 计算 | 逐位一致 | 必须逐位一致 |
| 后续 4 步 decode | 逐位一致 | 必须逐位一致 |
| 新 Engine 重放输入 | 逐位一致 | 必须逐位一致 |
| 最终位置 | 16 | 12 + 4 |
| 输出有限性 | 全部通过 | 无 NaN / Inf |

误差门槛参考上游 `tests/test_qwen3.py` 的 tiny 测试。余弦相似度接近 1 表示输出向量方向接近，不是模型回答准确率；ISA 与 HF 的差异包含量化影响。prefill/step 继续用严格的逐位一致条件，不能只靠余弦接近就放行。

报告还记录分支、Git 基线提交、工作区状态、模型配置、权重指纹、源文件指纹。`outputs.npz` 保存参考、ISA、prefill 和 decode 输出。未提交的修改由源文件指纹及工作区状态明确标识，不能只用 Git 基线提交代表完整实验代码。

## 6. 本轮的结论范围

已从单算子推进到完整 tiny Qwen 的 Embedding、两层注意力/前馈、最终归一化和 LM Head，验证了历史上下文状态在 prefill 与 decode 之间的衔接。

尚未验证：真实 Qwen3-0.6B 权重和文字分词、DeltaNet、MoE 专家流送、长上下文边界、RTL、板端内存一致性、资源与性能。测试框架当前不包含自动超时，tiny 程序仍应在前台观察输出。

## 7. 下一步与需要补充的条件

1. 无需用户补充，先增加 tiny 模型的上下文边界和状态重置测试，再评估 DeltaNet/MoE 软件依赖。
2. 再准备真实小模型资产；优先 Qwen3-0.6B，记录模型 revision、文件哈希和权重打包配置。当前未下载模型权重，不能声称完成真实模型复现。
3. RTL 阶段需确认可用 Linux/WSL 和 Verilator，软件前置工作可继续；不以伪造 `fcntl` 绕过实际锁语义。
4. 上板前由团队确认 ZCU102 target、内存窗口和板级接口，并检查工具版本。Vivado 18.3 是否满足具体工程要求留待核验。
5. 若需要以用户本人名义提交和发布 PR，需要实际的 Git 作者身份及可用仓库权限；当前本地开发不依赖它。
