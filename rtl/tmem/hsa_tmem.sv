`include "hsa_defines.svh"
`default_nettype none
// HSA tmem | 片上临时张量与整组仲裁 | 默认空壳，B 版 g_base 接单副本实现
// Spec: 架构 v2 §4、§8，TMEM 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/mem/otpu_tmem.sv
// Neighbors: zcu102_shell, mxu, dma, quant, vpu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_tmem import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  wire clk,
  input  wire rst,
  input  wire clk_f,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t tmem_perf,
  // TMEM P0，低 lane 在低位，32 位字地址
  input  wire [C.ULANES-1:0] mx_ren,
  input  wire [C.ULANES*32-1:0] mx_raddr,
  input  wire [C.LANES-1:0] mx_rben,
  input  wire [C.LANES*32-1:0] mx_rbad,
  // TMEM P0，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] mx_rdata,
  // TMEM P1，低 lane 在低位，32 位字地址
  // FRZ-005: G0 必收；其他组整组授权。命中后一拍取数，失利重放，写不重复。
  input  wire [C.LANES-1:0] dm_ren,
  input  wire [C.LANES*32-1:0] dm_raddr,
  input  wire [C.LANES-1:0] dm_rben,
  input  wire [C.LANES*32-1:0] dm_rbad,
  // TMEM P1，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] dm_rdata,
  // TMEM P2，低 lane 在低位，32 位字地址
  input  wire [C.ULANES-1:0] q_ren,
  input  wire [C.ULANES*32-1:0] q_raddr,
  input  wire [C.LANES-1:0] q_rben,
  input  wire [C.LANES*32-1:0] q_rbad,
  // TMEM P2，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] q_rdata,
  // TMEM P3，低 lane 在低位，32 位字地址
  input  wire [C.LANES-1:0] va_ren,
  input  wire [C.LANES*32-1:0] va_raddr,
  input  wire [C.LANES-1:0] va_rben,
  input  wire [C.LANES*32-1:0] va_rbad,
  // TMEM P3，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] va_rdata,
  // TMEM P4，低 lane 在低位，32 位字地址
  input  wire [C.LANES-1:0] vb_ren,
  input  wire [C.LANES*32-1:0] vb_raddr,
  input  wire [C.LANES-1:0] vb_rben,
  input  wire [C.LANES*32-1:0] vb_rbad,
  // TMEM P4，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] vb_rdata,
  // TMEM P5，低 lane 在低位，32 位字地址
  input  wire q3_ren,
  input  wire [1*32-1:0] q3_raddr,
  // TMEM P5，低 lane 在低位，32 位字地址，定拍返回
  output logic [1*32-1:0] q3_rdata,
  // TMEM P6，低 lane 在低位，32 位字地址
  input  wire [C.ULANES-1:0] q2_ren,
  input  wire [C.ULANES*32-1:0] q2_raddr,
  input  wire [C.LANES-1:0] q2_rben,
  input  wire [C.LANES*32-1:0] q2_rbad,
  // TMEM P6，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] q2_rdata,
  // TMEM W0，按 lane 提交
  input  wire [C.LANES-1:0] dm_wen,
  input  wire [C.LANES*32-1:0] dm_waddr,
  input  wire [C.LANES*32-1:0] dm_wdata,
  // TMEM W1，按 lane 提交
  input  wire [C.ULANES-1:0] mx_wen,
  input  wire [C.ULANES*32-1:0] mx_waddr,
  input  wire [C.ULANES*32-1:0] mx_wdata,
  // TMEM W3，按 lane 提交
  input  wire [C.LANES-1:0] v_wen,
  input  wire [C.LANES*32-1:0] v_waddr,
  input  wire [C.LANES*32-1:0] v_wdata,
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
  input  wire v_ren
);

  localparam int ADDR_BITS = bits_for(C.TMEM_WORDS);
  localparam int BANK_BITS = bits_for(C.LANES);
  localparam bit ARB_MASK = arb_mask(C);
  localparam int VARIANT = C.HSA_TMEM_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // 实现选择与空壳开关独立。仅 g_base 接入 B 版。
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
    hsa_tmem_base #(.C(C)) u_base (
      .clk(clk),
      .rst(rst),
      .clk_f(clk_f),
      .tmem_perf(tmem_perf),
      .mx_ren(mx_ren),
      .mx_raddr(mx_raddr),
      .mx_rben(mx_rben),
      .mx_rbad(mx_rbad),
      .mx_rdata(mx_rdata),
      .dm_ren(dm_ren),
      .dm_raddr(dm_raddr),
      .dm_rben(dm_rben),
      .dm_rbad(dm_rbad),
      .dm_rdata(dm_rdata),
      .q_ren(q_ren),
      .q_raddr(q_raddr),
      .q_rben(q_rben),
      .q_rbad(q_rbad),
      .q_rdata(q_rdata),
      .va_ren(va_ren),
      .va_raddr(va_raddr),
      .va_rben(va_rben),
      .va_rbad(va_rbad),
      .va_rdata(va_rdata),
      .vb_ren(vb_ren),
      .vb_raddr(vb_raddr),
      .vb_rben(vb_rben),
      .vb_rbad(vb_rbad),
      .vb_rdata(vb_rdata),
      .q3_ren(q3_ren),
      .q3_raddr(q3_raddr),
      .q3_rdata(q3_rdata),
      .q2_ren(q2_ren),
      .q2_raddr(q2_raddr),
      .q2_rben(q2_rben),
      .q2_rbad(q2_rbad),
      .q2_rdata(q2_rdata),
      .dm_wen(dm_wen),
      .dm_waddr(dm_waddr),
      .dm_wdata(dm_wdata),
      .mx_wen(mx_wen),
      .mx_waddr(mx_waddr),
      .mx_wdata(mx_wdata),
      .v_wen(v_wen),
      .v_waddr(v_waddr),
      .v_wdata(v_wdata),
      .vpu_gnt(vpu_gnt),
      .mxu_gnt(mxu_gnt),
      .quant_gnt(quant_gnt),
      .mx_lost(mx_lost),
      .v_rhold(v_rhold),
      .v_ren(v_ren)
    );
  end else begin : g_experiment
    $error("HSA_MISSING_tmem_experiment");
  end
endmodule
`default_nettype wire
