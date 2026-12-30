# HSA-MoE-ACC

Heterogeneous System Architecture for MoE Edge Acceleration.

## 仓库结构

仓库包含面向 Qwen 文本推理的 OpenTPU 兼容部署，以及面向 LFM3-Omni-2B 的 HSA-Omni-ACC-v1 专用加速器设计。ZCU102 板壳已有构建、自检和主机运行时入口。Omni 计算核心目前提供 RTL 框架和冻结接口，模块内部功能按 Spec 推进。

```text
HSA-MoE-ACC/
├── docs/
│   ├── HSA-Omni-ACC-v1/     # Omni 顶层、架构、模块 Spec 与研究方案
│   └── …                    # Qwen、ZCU102 Shell、运行时与板测记录
├── rtl/                     # Omni RTL 框架、板级 RTL、配置包与编译检查
├── boards/
│   └── zcu102/              # 板级构建、自检、PS 主机运行时与性能测量
├── configs/                 # 模型资产、板卡部署与构建配置
├── tests/                   # RTL 仿真、主机运行时与网页服务测试
├── tools/                   # 观测报告等开发工具
├── web/                     # 本地对话界面与 ZCU102 Agent 控制台
├── campus-sim/              # 园区双机仿真、Harness V2 与 TB-240 评测
├── host/                    # 预留的通用主机侧目录
└── third_party/
    └── opentpu/             # 固定版本的 OpenTPU 源码、文档与许可证
```

开发入口见 [Agent 协同规范](AGENTS.md)、[园区演示四端对齐 Spec](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md)、[统一机读配置](configs/hsa-omni-b-campus.json)、[RTL 开发说明](rtl/README.md)、[ZCU102 Shell 设计](docs/hsa-zcu102-shell-design.md)、[主机运行时 API](docs/hsa-shell-runtime-api.md) 和 [Agent 控制台说明](docs/zcu102-agent-console.md)。

园区应用见 [双机仿真与 Harness V2](campus-sim/README.md)、[复现手册](campus-sim/docs/reproduce.md) 和 [TB-240 与受限解码对照](campus-sim/benchmarks/testbench/README.md)。

项目目录中的 `.gitkeep` 用于在 Git 中保留空目录。导入的 OpenTPU 快照固定在 `d84db557`，保留 Apache-2.0 许可证和第三方许可说明。[上游快照](https://github.com/FeSens/openTPU/commit/d84db55712aba0d40811d7762cb052f05d55b7e5) · [许可证](third_party/opentpu/LICENSE) · [第三方许可](third_party/opentpu/THIRD_PARTY.md)

## 设计文档

Omni 项目以 [docs/HSA-Omni-ACC-v1](docs/HSA-Omni-ACC-v1/) 为主要文档入口。

| 阅读顺序 | 文档 | 内容 |
| --- | --- | --- |
| 0 | [AGENTS.md](AGENTS.md) · [园区演示四端对齐 Spec](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_园区演示四端对齐Spec.md) · [机读配置清单](configs/hsa-omni-b-campus.json) | 2026-12-29 冻结的 Profile B-v2（64K TMEM/64K IMEM/双 HP）与四端（PC/编译器/模拟器/FPGA）统一基线 |
| 1 | [顶层设计 Spec](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_顶层设计Spec.md) · [架构设计 Spec v2](docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_ZCU102专用加速器_架构设计Spec_v2.md) | 部署范围、PC/PS/PL 分工、ISA 与数据流 |
| 2 | [SEQ/IMEM](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_SEQ-IMEM模块设计Spec.md) · [MXU](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_MXU模块设计Spec.md) · [VPU](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_VPU模块设计Spec.md) | 指令调度、矩阵计算和向量计算 |
| 3 | [TMEM](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_TMEM模块设计Spec.md) · [QUANT/ACT RAM](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_QUANT-ACTRAM模块设计Spec.md) · [DMA/SE](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_DMA-SE模块设计Spec.md) | 片上存储、量化和状态搬运 |
| 4 | [设计冻结评审](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_设计冻结评审与开发建议.md) · [RTL 开发说明](rtl/README.md) | 接口冻结依据、框架配置与编译入口。当前接口以架构 Spec v2 的 P0 章节为准 |
| 5 | [算子映射与优化](docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_OpenTPU算子映射与专用加速器优化分析.md) · [算法调优](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_算法调优与研究方向.md) · [场景联调](docs/HSA-Omni-ACC-v1/HSA-Omni-ACC-v1_场景应用与系统联调研究方向.md) · [推测解码评审稿](docs/HSA-Omni-ACC-v1/LFM3-Omni-2B_ZCU102专用加速器_推测解码设计Spec_v1.md) | 实验结果、研究方向和待验证方案 |

Qwen 专项见 [HSA-MoE-ACC v1 顶层设计 Spec](docs/HSA-MoE-ACC-v1_顶层设计Spec.md) 和 [ZCU102 Qwen3-0.6B 部署摘要](docs/zcu102-qwen3-0.6b-summary.md)。

# 仓库管理须知

## 简述

本仓库由myh于2026/11/12创建，服务于NJU D-SMART-EDGE小组的科研探索，目标是在异构平台（FPGA+CPU+NPU+...）上部署开源MoE网络并实现加速。

## ==BM规范==

==**由于本仓库为公开开源仓库，请检查待上传所有资料是否包含SM信息，切勿上传。**==

## Git 协作规范

团队成员使用个人工作分支，完成验证后向 `main` 发起 Pull Request（PR）。

### 分支与主分支保护

- 有 `Write` 权限的协作者可推送工作分支。`main` 统一通过 PR 合并，禁止直接推送、强推或删除。
- 个人分支统一命名为 `feat-xxx`，`xxx` 为成员姓名的拼音首字母简称，使用小写字母并连写。例如 `feat-myh`。

### 日常开发与提交

**首次开发时，从最新的远程主分支创建个人分支。**

```bash
git fetch origin
git switch --no-track -c feat-myh origin/main
```

**继续已有工作时，先同步远程个人分支，再合入远程主分支。**

```bash
git switch feat-myh
git fetch origin
git merge origin/feat-myh
git merge origin/main
```

远程个人分支的合并命令针对已推送且仍存在的远程个人分支。个人分支尚未推送时，获取更新后直接合并 `origin/main`。首次在本机接手远程个人分支时，可以用 `git switch --track origin/feat-myh` 建立本地跟踪分支。如果合并出现冲突，解决后用 `git add` 暂存相关文件，再执行 `git merge --continue`。每次同步后运行与改动相关的验证。

**修改并验证后暂存本次文件，检查差异再提交。** 下例以更新架构说明为例，实际提交时替换为本次修改的路径。

```bash
git add -- rtl/README.md
git diff --cached
git commit -m "docs(rtl): update architecture overview"
```

首次推送用 `git push -u origin feat-myh`。跟踪关系建立后，用 `git push` 更新个人分支。最后以 `main` 为目标分支发起 PR。

- 提交信息采用 Conventional Commits 格式 `<type>(<scope>): <summary>`，其中 `scope` 可省略，常见取值有 `rtl`、`hls`、`host`、`sim` 和 `docs`。常用类型包括 `feat`、`fix`、`docs`、`refactor`、`perf`、`test`、`build` 和 `ci`。
- 每次提交聚焦一个可审查的变更，相关测试与变更一起提交。涉及不兼容的接口、寄存器映射或配置变更时，在提交正文和 PR 中说明影响及迁移方式。

#### 提交信息示例

| 提交信息 | 适用场景 |
| --- | --- |
| `feat(rtl): add expert dispatch queue` | 新增专家分发队列 |
| `fix(rtl): handle AXI backpressure` | 修复 AXI 下游暂停接收时的数据传输问题 |
| `perf(hls): reuse expert weight tiles` | 在 HLS 计算核中复用专家权重分块 |
| `test(sim): cover uneven expert loads` | 补充专家负载不均的仿真用例 |
| `docs: document the board bring-up procedure` | 更新板卡调试文档，省略影响范围 |

如果修改了主机程序依赖的寄存器映射，可在标题中用 `!` 标记不兼容变更，并用 `BREAKING CHANGE:` 说明如何迁移。正文和尾注前各留一空行。

```text
feat(host)!: update DMA register map

Move the control register to make room for per-queue status registers.

BREAKING CHANGE: Update the host driver to use the new register offsets.
```

### PR 审查、合并与回滚

1. 创建目标为 `main` 的 PR，写明改动目的、涉及模块、验证结果及关联 Issue。可先建 Draft PR 征求反馈。
2. RTL、HLS 或主机接口变更应附上与改动相符的验证记录，例如仿真、综合、时序检查或板上测试。记录使用的板卡、工具版本、命令及结果，并注明尚未执行的检查。
3. 审查意见处理完毕并通过已配置的必需检查后合并。常规 PR 推荐使用 **Squash and merge**，并检查压缩后的提交标题是否符合提交格式。合并后删除工作分支。
4. 如需回滚，基于 `main` 提交回滚 PR，保留问题、修复和回滚记录。

### FPGA 源文件与实验产物

- 用 Git 管理可复现构建所需的 RTL／HLS 源码、主机程序、约束文件、仿真用例、构建脚本和参数配置。
- Vivado／Vitis 缓存、临时构建目录、仿真波形及生成日志应排除在版本控制之外。需要共享的 bitstream、模型权重和大型数据可使用有相应访问控制的 Git LFS、Release 附件或团队制品存储。发布可复用的硬件制品时记录对应 commit、工具版本、板卡及构建参数。
- 不提交密钥、访问令牌、许可证文件或含凭据的本地配置。

## 模块优化流程

以基于 OpenTPU 的 SystemVerilog 模块优化为例，按以下顺序推进：

1. **编写模块 Spec 并固定基线。** 记录基线 commit、目标板卡和构建配置，明确瓶颈、优化目标、数值规则、接口握手与回压行为，以及允许变化的延迟和资源预算。
2. **实现并接入候选模块。** 保持上层依赖的模块名、参数、端口及握手语义，在独立分支或 worktree 中按原路径替换。确认 RTL 仿真和综合选中同一份候选源码。
3. **用 ISA 模拟器验证数值。** 使用相同指令、输入和初始内存，逐位比较候选 RTL 的输出、状态和写回数据。若有意改变指令数值语义，按 Spec 更新 ISA 参考和测试。
4. **与基线 RTL 对照接口行为。** 覆盖连续指令、访存回压和读写依赖，核对写回地址、数据、次数与完成顺序。按事务对齐两版，分别记录 Spec 允许变化的周期数。
5. **评估性能与硬件开销。** 在相同器件、时钟约束和负载下，先做模块独立综合，再做整核仿真和目标板实现。比较延迟、吞吐、时序裕量和 LUT、FF、DSP、BRAM 等资源。将基线与候选的配置、命令和结果附在 PR 中。

## 参考资料

- [GitHub Flow](https://docs.github.com/en/get-started/using-github/github-flow)
- [GitHub 分支规则集](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository)
- [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/)
- [GitHub 大文件管理](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github)
- [FeSens/openTPU 仓库](https://github.com/FeSens/openTPU)
