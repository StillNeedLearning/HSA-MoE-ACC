`include "hsa_defines.svh"
`default_nettype none
// HSA actram | B 基线复用固定版 OpenTPU。默认空壳仅用于结构检查。
// Spec: 架构 v2 §4、§8，QUANT 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/mem/otpu_actram.sv
// Neighbors: zcu102_shell, quant, dma, mxu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_actram import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  wire  clk,
  input  wire  rst,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t actram_perf,
  // A8 元素写掩码，64 位尺度独立写
  input  wire  [C.ULANES*C.QUANT_PW-1:0] act_we,
  input  wire  [8-1:0] act_row,
  input  wire  [32-1:0] act_idx,
  input  wire  [C.ULANES*C.QUANT_PW*8-1:0] act_data,
  input  wire  act_swe,
  input  wire  [8-1:0] act_srow,
  input  wire  [16-1:0] act_sblk,
  input  wire  [64-1:0] act_sdata,
  input  wire  act_dup,
  input  wire  [8-1:0] act_off,
  input  wire  [C.ULANES*C.QUANT_PW-1:0] lda_we,
  input  wire  [8-1:0] lda_row,
  input  wire  [32-1:0] lda_idx,
  input  wire  [C.ULANES*C.QUANT_PW*8-1:0] lda_data,
  input  wire  lda_swe,
  input  wire  [8-1:0] lda_srow,
  input  wire  [16-1:0] lda_sblk,
  input  wire  [64-1:0] lda_sdata,
  // ACT 按列读使能和成对块号
  // FRZ-006: B 末码或尺度输入 t，落 RAM t+3，最早消费读 t+4，下一拍采样。
  input  wire  [C.MCOLS-1:0] act_ren,
  input  wire  act_ruse,
  input  wire  [16-1:0] act_rblk,
  input  wire  [16-1:0] act_rblk2,
  input  wire  [C.MCOLS-1:0] act_rhi,
  input  wire  [8-1:0] act_rgrp,
  // ACT 每列 D 字节和一份尺度
  output logic [C.MCOLS*C.D*8-1:0] act_rdata,
  output logic [C.MCOLS*64-1:0] act_rscale
);

  localparam int WRITE_LANES = C.ULANES*C.QUANT_PW;
  localparam bit DPORT = C.QONCE!=0;
  localparam int VARIANT = C.HSA_QUANT_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign actram_perf = '0;
    assign act_rdata = '0;
    assign act_rscale = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_actram_reference");
  end else if (VARIANT == 1) begin : g_base
    // FRZ-006: 原核已含三级写流水及同步读寄存器。此处不额外打拍。
    // act_ren 按列更新读口，act_ruse 只标记 MXU 真正消费的读。
    otpu_actram #(
      .D(C.D), .MCOLS(C.MCOLS), .ROWS(C.ACT_ROWS), .BLOCKS(C.ACT_BLOCKS),
      .LANES(WRITE_LANES), .UCOLS(C.ACT_UCOLS), .ASK(0), .DPORT(DPORT)
    ) u_ram (
      .clk(clk), .rst(rst),
      .we(act_we), .w_row(act_row), .w_idx(act_idx), .w_data(act_data),
      .w_dup(act_dup), .w_off(act_off),
      .swe(act_swe), .s_row(act_srow), .s_blk(act_sblk), .s_data(act_sdata),
      .d_we(lda_we), .d_row(lda_row), .d_idx(lda_idx), .d_data(lda_data),
      .d_swe(lda_swe), .d_srow(lda_srow), .d_sblk(lda_sblk), .d_sdata(lda_sdata),
      .ren(act_ren), .r_use(act_ruse), .r_grp(act_rgrp),
      .r_blk(act_rblk), .r_blk2(act_rblk2), .r_hi(act_rhi),
      .r_data(act_rdata), .r_scale(act_rscale)
    );
    // P0 尚未约定 ACT 性能计数口径，快照保持无效。
    assign actram_perf = '0;
  end else begin : g_experiment
    $error("HSA_MISSING_actram_experiment");
  end
endmodule
`default_nettype wire
