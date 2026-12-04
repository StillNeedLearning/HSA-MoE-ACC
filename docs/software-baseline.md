# 无板软件基线：运行方法与结果

更新：2026-11-24。负责范围：上板测试与瓶颈分析的前置软件验证。

> 本文保留首次在下载副本中的实验记录。现已迁入正式 Git 副本，并重跑通过；当前目录、Git 分支和模型级验证见 [本地开发说明](local-development.md)。下文关于“无 Git 历史”和“未安装 transformers”的描述仅对应首次实验时的状态。

## 这次完成了什么

新增 `tools/software_baseline.py`。在本机 Windows / Python 3.12.7 / NumPy 1.26.4 / pytest 7.4.4 上，实际运行了：

- 20 项上游测试：指令编码、循环、向量操作、矩阵整数计算、多 slice 收集、非法参数、WAITW 和部分依赖等待分析。20 项通过，未跳过。
- 11 组项目级算子实验：3 组 MLP，8 组 decode attention。11 组通过。
- 每组算子独立编译和执行两次，输出逐位一致；与 NumPy float64 数学参考比较，并保存两份输出。
- 保存配置、静态指令构成、动态执行指令数、源文件 SHA256 和机器环境。

这里的 MLP 是含归一化、SwiGLU 和残差的前馈网络算子；attention 是使用已有合成 KV 数据的注意力算子，不是完整模型，也没有模拟连续生成。

## 如何重新运行

在仓库根目录使用 PowerShell：

```powershell
& 'C:\Users\chenyuyan\anaconda3\python.exe' tools/software_baseline.py
```

脚本会定位仓库内的 OpenTPU，不需要 `pip install -e`，不联网、不下载权重、不使用板卡。其他机器需 Python >= 3.10、NumPy、pytest，并改用自己的 Python 路径。

每次结果位于新的 `output/software-baseline/<UTC时间>/` 目录。也可用 `--output <不存在的目录>` 指定位置。输出目录存在时拒绝覆盖。退出码为 0 才表示本轮全部通过；失败时查看报告中的 traceback 和日志。

| 文件 | 用途 |
|---|---|
| `report.json` | 总体通过状态、配置、每项误差、指令数和命令 |
| `upstream-tests.log` | 上游 pytest 完整输出 |
| `upstream-tests.xml` | 自动化工具可读取的测试结果 |
| `source-sha256.json` | 本轮 Python 实现、target、选用测试及运行脚本的文件指纹 |
| `*.npz` | 算子实际输出和 float64 参考输出 |

## 实际结果

成功运行目录：`output/software-baseline/20261124T064416767634Z/`。

软件配置为单 slice、D=128、WG=1、4 MiB 模拟 DDR。完整配置在 JSON 中；这套配置不是已验收的 ZCU102 target。

| 用例 | 相对 L2 误差 | 动态执行指令数（slice 0） |
|---|---:|---:|
| MLP，1 行 | 1.0077% | 20 |
| MLP，4 行 | 0.9954% | 20 |
| MLP，11 行 | 0.9864% | 25 |
| 注意力，历史长度 1 | 0.6210% | 57 |
| 注意力，历史长度 31 | 1.3307% | 57 |
| 注意力，历史长度 32 | 1.2865% | 57 |
| 注意力，历史长度 100 | 1.4502% | 57 |
| 注意力，历史长度 127 | 1.5810% | 57 |
| 注意力，历史长度 128 | 1.5211% | 53 |
| 注意力，历史长度 129 | 1.6540% | 79 |
| 注意力，历史长度 256 | 1.4643% | 75 |

相对 L2 = `norm(实际输出 - 参考输出) / norm(参考输出)`。沿用上游 `tests/test_kernels.py` 的算子误差门槛：MLP < 2%，attention < 3%，但本实验的数据维度和配置独立记录，不宣称复现了该文件的全部测试。误差反映量化计算与 float64 数学参考的差异，不是 token 准确率，更不是模型质量指标。

每组还检查所有数值有限，以及重复执行逐位一致。相同输出只证明本轮执行可重复，不能替代未来 RTL 与 ISA 的逐位对照。

## 发现并处理的两个问题

### 1. Windows 上的测试收集失败

直接运行上游 pytest 时，`tests/conftest.py` 导入 `opentpu.rtlsim`，后者需要 Unix 的 `fcntl`，Windows 原生 Python 因此报错。没有修改上游源码，也没有伪造 `fcntl` 或禁用锁。

本入口用 `--noconftest` 精确选取不依赖该文件 fixture 的测试节点；上游的全套环境初始化和跳过统计也不会加载。因此只能声称“所列出的 20 项测试通过”，不能声称“上游回归全部通过”。新增测试节点前须检查 fixture 和平台依赖。

初步扩大运行范围时还遇到了超大地址空间用例，本次未把它纳入入口；最终入口排除 RTL、真实板卡、16 GiB 稀疏内存文件和完整模型测试。

### 2. 注意力块大小不匹配

首次实验设置 D=128、attention block=32。短序列只有一个分块时可以通过，历史长度 100 跨块后触发 `MM: streamed rows must be D-byte aligned and in range`。

这是本次测试配置的对齐问题，尚无依据归因为上游 RTL 缺陷。将 attention block 调整为 128、KV capacity 调整为 256，并增加 127/128/129/256 边界用例后全部通过。没有放宽误差门槛。

失败证据保存在 `output/software-baseline/20261124T064351870163Z/`，其 `report.json` 的总体状态为 false；成功结果另存，未覆盖失败记录。

## 当前不能得出的结论

- 尚未运行真实 Qwen checkpoint、完整 prefill/decode、DeltaNet 或 MoE 专家流送。
- 没有执行 RTL 仿真、综合、布局布线或上板；没有 LUT/DSP/BRAM 占用、实际带宽或硬件延迟。
- 动态指令数不是时钟周期，Python 耗时不是硬件延迟；指令占比不能直接当作模块耗时占比。
- 数学参考复用了上游 reference，并非团队另写的独立模型实现。
- 本地项目是无 `.git` 的下载快照，没有可核验的本地提交历史。文档声明基于上游 d84db557，但未逐文件与远程提交核验；以本轮哈希清单标识实际运行版本。清单也不覆盖完整 RTL 制品。

## 下一批工程任务

1. 建立独立 Linux 开发环境以运行上游标准 pytest、Verilator 和依赖主机接口的测试；本机 WSL 查询目前返回访问拒绝，还没有核实发行版与工具状态。
2. 增加 tiny Qwen 模型参考：固定 transformers/torch 版本，先随机权重，再申请或准备小 checkpoint。当前 Python 有 torch、没有 transformers。
3. 对 DeltaNet 状态连续更新、MoE 选专家和回填闭环分别建立参考用例；保持与基础算子测试分组。
4. 配合项目负责人冻结首版 ZCU102 target，再将本次 synthetic 配置迁移到一致配置重新验证。
5. 环境具备后执行 RTL、综合；硬件资源和周期报告作为独立证据，不混入本次 ISA 结果。

## Git 交付说明

本次仅修改本地下载副本，没有初始化 Git 仓库、推送分支或修改远程 main。待建立正规的团队 checkout 后，可将 `.gitignore`、`tools/software_baseline.py` 和本说明复制到 `test/software-baseline` 分支，通过 PR 审查。

大型日志、数组和临时结果在 `output/` 下，已加入忽略规则。需要共享本轮结果时，选择性附上 JSON/XML/日志，并注明其源文件指纹。
