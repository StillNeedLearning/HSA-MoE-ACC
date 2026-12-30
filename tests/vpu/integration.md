# Profile B VPU 联调

在仓库根目录用 PowerShell 运行。工具版本及团队模块依赖见[验证说明](README.md)。

## SEQ 与 TMEM 短程序

```powershell
./tests/vpu/run_pc14.ps1 -Suite integration
./tests/vpu/run_pc14.ps1 -Suite integration -Conflict
./tests/vpu/run_pc14.ps1 -Suite integration -ConflictB
```

[测试平台](tb_integration.sv) 将 HSA VPU 接入固定快照的 otpu_seq 与 otpu_tmem。CL=2 时，5 条 VOP 退休，22 个写回字逐位正确。无冲突时为 195 拍。分别在 VA 和 VB 注入一次冲突后，两次运行各记录一次丢读，均在 196 拍完成。计数包含 HALT 后的观察窗口。

## 团队模块联调

```powershell
./tests/vpu/run_pc14.ps1 -Suite team
```

[测试平台](tb_team.sv) 接入团队 TMEM、QUANT 和 ACT RAM，使用上游 SEQ 发射指令。检查写回、量化码、尺度、回压与完成事件。日志应包含 `PASS TEAM writes=10956 codes=768 scales=6 lost=123 denied=100 cycles=3462`。

模块版本与输入形状见[交付记录](handoff.md)。团队版 SEQ、整核与实板仍待联调。
