# B 版 TMEM 模块回归

基线为 HSA-MoE-ACC f965484，冻结条款 FRZ-002 和 FRZ-005。首次接入范围为独立单元。顶层默认空壳开关、公共配置、其他模块和第三方源码保持不变。

## 从仓库根目录运行

```bash
bash rtl/scripts/check_rtl.sh
bash tests/tmem/run_b.sh --both
```

需要 Bash、Python 3、Verilator 5.032、make 和 g++。默认并行度 2，默认执行 --both。--sim 只运行普通仿真。设置 TMEM_BUILD 时应使用私有空目录。未指定时自动创建并清理临时目录。

团队入口用于结构检查。功能回归单独使用 PROFILE=2、HSA_SCAFFOLD=0。两种 RAM 路径分别运行 12 组场景。普通模式还检查三个 HSA_TMEM_RANGE 反例。定义 SYNTHESIS 后再检查六组非法事务、全容量回读和恢复。两条路径都使用 Verilator。upstream.vlt 只在派生 RAM 的指定位置豁免三个已知诊断。

## 模块边界

- hsa_tmem.sv 的 g_base 例化 hsa_tmem_base。保留 IMPL=3、TDP、GST、RPL、IQ=1、8 Bank、NSB=2、SBP=3、32 Ki 字。派生 RAM 位于 rtl/tmem/derived/hsa_tmem_ram_b.sv，基于固定版 otpu_tmem，沿用第三方许可。保持 Q2 旋转寄存器按授权更新，优化 MXU 离散写的 Bank 命中和合并。通过 -v 引入派生 RAM 与上游 otpu_tech_ram.sv。单独综合时需显式读取这两份文件、配置与类型包及本模块。
- 适配器按 DMA、VPU、MXU 的顺序授予写组。被拒的写组不占 Bank。VPU 读丢失时保留成对返回，WBUF 可独立写出。MXU 读丢失当拍已授权的写不能重发。重放期间 MXU 写暂停。COLL 和 RLD 禁用。
- QUANT 没有 lost 接口，因此 Q、Q2 先检查物理冲突，再整体授权。Q3 借用 DMA 路径。若 Q3 能读而组内其他端口尚未就绪，内部先取 Q3，利用原有返回保持和一位 q3_saved 等待。此时 quant_gnt 仍为 0。外部须保持同一事务直至授权，期间禁止其他命令覆盖未消费尺度。该策略是本实现的设计选择，需与 QUANT 联调确认。
- 逻辑同拍读旧、后拍读新按 TMEM Spec §4.4 的客户侧读寄存定义验证。写在 C0 接受，C1 进入待落地级，C2 写 RAM。与 C0 同拍发出的逻辑读由客户在 C1 送到 TMEM，C2 受理的下一次读通过旁路看到 C0 的写。裸输入端口在 C0 写、C1 直接读时仍读旧值。若团队改为裸引脚定义，须评审是否增加 IQ 旁路。
- 32 位有效字地址先验范围。非法组在适配器内屏蔽，仿真报 HSA_TMEM_RANGE。DMA 无错误或拒绝端口，硬件不能据此通知软件，仍依赖 Loader 和执行单元提前验址。无效 lane 的地址不参与判定。
- 仅使用合法端口形态。DMA、VPU 等连续地址口需保持 lane 0 基址，其他有效 lane 地址为基址加 lane 编号。MXU 允许离散地址但单写口同拍不得重复占 Bank。rben 和 rbad 须与有效 lane 一致。

## 覆盖与剩余工作

C++ 驱动维护独立字数组以及按优先级累积已授予 Bank 的参考算法。全地址反码填充和逆序读回，检查首末字、掩码、跨行旋转、连续同址写、Q3 内部保留、VA/VB 交替失利、MXU 重放、读写各 1024 拍回压和复位。固定种子 20261218，随机写和并发读分阶段进行。统计的写数为参考模型接受的 lane 字数，非物理提交探针计数。普通仿真中，非法读 32768、写跨 32767、地址高位置位均须因指定诊断拒绝。

尚未接入性能快照（tmem_perf.valid=0）、真实客户及 Loader。QUANT 需要在 SW 回压或 ACT 等待时协调请求与本地推进，冻结接口没有 q_blk 输入。仍需验证外部回压、在途任务取消、真实 LFM3 重排地址、ISA 对照、系统前进性和 Vivado 布线。当前结果仅说明模块在所列激励下的行为。

## 复现与解释

12 组入口依次为默认、pair、qpar、wbank、qrot、age、share、fold、scatter、q2ce、windows、protocol。每条 RAM 路径合计 523,085 拍，含初始化和回读，地址反例另计。windows 按局部地址窗口构造事务，protocol 用驱动模拟客户端保持同一事务。TMEM_AB_TRACE 可指定新二进制文件，记录按追加模式写入，每拍为 52 个 uint32。功能确认与整模型时延评估分开。
