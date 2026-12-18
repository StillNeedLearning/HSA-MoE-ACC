`include "hsa_defines.svh"
`default_nettype none
// HSA tmem | 片上临时张量与整组仲裁 | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8，TMEM 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/mem/otpu_tmem.sv
// Neighbors: zcu102_shell, mxu, dma, quant, vpu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_tmem import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  logic clk,
  input  logic rst,
  input  logic clk_f,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t tmem_perf,
  // TMEM P0，低 lane 在低位，32 位字地址
  input  logic [C.ULANES-1:0] mx_ren,
  input  logic [C.ULANES*32-1:0] mx_raddr,
  input  logic [C.LANES-1:0] mx_rben,
  input  logic [C.LANES*32-1:0] mx_rbad,
  // TMEM P0，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] mx_rdata,
  // TMEM P1，低 lane 在低位，32 位字地址
  // FRZ-005: G0 必收；其他组整组授权。命中后一拍取数，失利重放，写不重复。
  input  logic [C.LANES-1:0] dm_ren,
  input  logic [C.LANES*32-1:0] dm_raddr,
  input  logic [C.LANES-1:0] dm_rben,
  input  logic [C.LANES*32-1:0] dm_rbad,
  // TMEM P1，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] dm_rdata,
  // TMEM P2，低 lane 在低位，32 位字地址
  input  logic [C.ULANES-1:0] q_ren,
  input  logic [C.ULANES*32-1:0] q_raddr,
  input  logic [C.LANES-1:0] q_rben,
  input  logic [C.LANES*32-1:0] q_rbad,
  // TMEM P2，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] q_rdata,
  // TMEM P3，低 lane 在低位，32 位字地址
  input  logic [C.LANES-1:0] va_ren,
  input  logic [C.LANES*32-1:0] va_raddr,
  input  logic [C.LANES-1:0] va_rben,
  input  logic [C.LANES*32-1:0] va_rbad,
  // TMEM P3，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] va_rdata,
  // TMEM P4，低 lane 在低位，32 位字地址
  input  logic [C.LANES-1:0] vb_ren,
  input  logic [C.LANES*32-1:0] vb_raddr,
  input  logic [C.LANES-1:0] vb_rben,
  input  logic [C.LANES*32-1:0] vb_rbad,
  // TMEM P4，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] vb_rdata,
  // TMEM P5，低 lane 在低位，32 位字地址
  input  logic q3_ren,
  input  logic [1*32-1:0] q3_raddr,
  // TMEM P5，低 lane 在低位，32 位字地址，定拍返回
  output logic [1*32-1:0] q3_rdata,
  // TMEM P6，低 lane 在低位，32 位字地址
  input  logic [C.ULANES-1:0] q2_ren,
  input  logic [C.ULANES*32-1:0] q2_raddr,
  input  logic [C.LANES-1:0] q2_rben,
  input  logic [C.LANES*32-1:0] q2_rbad,
  // TMEM P6，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] q2_rdata,
  // TMEM W0，按 lane 提交
  input  logic [C.LANES-1:0] dm_wen,
  input  logic [C.LANES*32-1:0] dm_waddr,
  input  logic [C.LANES*32-1:0] dm_wdata,
  // TMEM W1，按 lane 提交
  input  logic [C.ULANES-1:0] mx_wen,
  input  logic [C.ULANES*32-1:0] mx_waddr,
  input  logic [C.ULANES*32-1:0] mx_wdata,
  // TMEM W3，按 lane 提交
  input  logic [C.LANES-1:0] v_wen,
  input  logic [C.LANES*32-1:0] v_waddr,
  input  logic [C.LANES*32-1:0] v_wdata,
  // 整组授权 G2
  output logic vpu_gnt,
  // 整组授权 G3
  output logic mxu_gnt,
  // 整组授权 G4
  output logic quant_gnt,
  // MXU 读重放
  output logic mx_lost,
  // VA/VB 任一重放即保持
  output logic v_rhold,
  // VPU 消费读返回
  input  logic v_ren
);

  localparam int ADDR_BITS = bits_for(C.TMEM_WORDS);
  localparam int BANK_BITS = bits_for(C.LANES);
  localparam bit ARB_MASK = arb_mask(C);
  localparam int VARIANT = C.HSA_TMEM_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-TMEM): 片上临时张量与整组仲裁。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign tmem_perf = '0;
    assign mx_rdata = '0;
    assign dm_rdata = '0;
    assign q_rdata = '0;
    assign va_rdata = '0;
    assign vb_rdata = '0;
    assign q3_rdata = '0;
    assign q2_rdata = '0;
    assign vpu_gnt = '0;
    assign mxu_gnt = '0;
    assign quant_gnt = '0;
    assign mx_lost = '0;
    assign v_rhold = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_tmem_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_tmem_base");
  end else begin : g_experiment
    $error("HSA_MISSING_tmem_experiment");
  end
endmodule
`default_nettype wire
