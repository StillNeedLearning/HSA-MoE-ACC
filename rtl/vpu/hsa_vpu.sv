`include "hsa_defines.svh"
`default_nettype none
// HSA vpu | 向量、归约和特殊函数 | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8，VPU 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/vpu/otpu_vpu.sv
// Neighbors: seq, zcu102_shell, tmem, dma, quant. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_vpu import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  logic clk,
  input  logic rst,
  // 命令 start/rdy，MM go 单独释放
  input  hsa_types_pkg::cmd_t vpu_cmd,
  // FRZ-003/005: B 单元一笔，VA/VB 配对消费，末写提交后 done。
  input  logic vpu_start,
  // 执行单元接受能力与完成
  output logic vpu_rdy,
  output logic vpu_done,
  output hsa_types_pkg::error_t vpu_err,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t vpu_perf,
  // TMEM P3，低 lane 在低位，32 位字地址
  output logic [C.LANES-1:0] va_ren,
  output logic [C.LANES*32-1:0] va_raddr,
  output logic [C.LANES-1:0] va_rben,
  output logic [C.LANES*32-1:0] va_rbad,
  // TMEM P3，低 lane 在低位，32 位字地址，定拍返回
  input  logic [C.LANES*32-1:0] va_rdata,
  // TMEM P4，低 lane 在低位，32 位字地址
  output logic [C.LANES-1:0] vb_ren,
  output logic [C.LANES*32-1:0] vb_raddr,
  output logic [C.LANES-1:0] vb_rben,
  output logic [C.LANES*32-1:0] vb_rbad,
  // TMEM P4，低 lane 在低位，32 位字地址，定拍返回
  input  logic [C.LANES*32-1:0] vb_rdata,
  // TMEM W3，按 lane 提交
  output logic [C.LANES-1:0] v_wen,
  output logic [C.LANES*32-1:0] v_waddr,
  output logic [C.LANES*32-1:0] v_wdata,
  // 整组授权 G2
  input  logic vpu_gnt,
  // VA/VB 任一重放即保持
  input  logic v_rhold,
  // VPU 消费读返回
  output logic v_ren,
  // 可选共享 SE，SR=1
  input  logic ss_req,
  input  hsa_types_pkg::ss_cfg_t ss_cfg,
  input  logic ss_pe,
  input  logic ss_in_v,
  input  logic [C.LANES*32-1:0] ss_in_d,
  input  logic [3-1:0] ss_fk,
  input  logic [5-1:0] ss_fi,
  input  logic [C.LANES*32-1:0] ss_fd,
  // SE 返回
  output logic ss_gnt,
  output logic ss_y_v,
  output logic [C.LANES*32-1:0] ss_y_d,
  output logic ss_o_v,
  output logic [32-1:0] ss_o_d,
  // 候选直通，停顿时保持完整载荷
  output logic vpu_fwd_valid,
  output logic [C.LANES*32-1:0] vpu_fwd_data,
  output logic [C.LANES-1:0] vpu_fwd_mask,
  output logic [8-1:0] vpu_fwd_row,
  output logic [16-1:0] vpu_fwd_blk,
  output logic [32-1:0] vpu_fwd_dst,
  output logic vpu_fwd_first,
  output logic vpu_fwd_last,
  output hsa_types_pkg::tag_t vpu_fwd_tag,
  // 仅 Q_SOURCE 选中源可见 ready
  input  logic vpu_fwd_ready
);

  localparam bit WBUF = arb_mask(C);
  localparam int VEC_BITS = C.LANES*32;
  localparam int RL = 64/C.LANES;
  localparam int VARIANT = C.HSA_VPU_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-VPU): 向量、归约和特殊函数。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign vpu_rdy = '0;
    assign vpu_done = '0;
    assign vpu_err = hsa_types_pkg::ERR_NONE;
    assign vpu_perf = '0;
    assign va_ren = '0;
    assign va_raddr = '0;
    assign va_rben = '0;
    assign va_rbad = '0;
    assign vb_ren = '0;
    assign vb_raddr = '0;
    assign vb_rben = '0;
    assign vb_rbad = '0;
    assign v_wen = '0;
    assign v_waddr = '0;
    assign v_wdata = '0;
    assign v_ren = '0;
    assign ss_gnt = '0;
    assign ss_y_v = '0;
    assign ss_y_d = '0;
    assign ss_o_v = '0;
    assign ss_o_d = '0;
    assign vpu_fwd_valid = '0;
    assign vpu_fwd_data = '0;
    assign vpu_fwd_mask = '0;
    assign vpu_fwd_row = '0;
    assign vpu_fwd_blk = '0;
    assign vpu_fwd_dst = '0;
    assign vpu_fwd_first = '0;
    assign vpu_fwd_last = '0;
    assign vpu_fwd_tag = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_vpu_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_vpu_base");
  end else begin : g_experiment
    $error("HSA_MISSING_vpu_experiment");
  end
endmodule
`default_nettype wire
