`include "hsa_defines.svh"
`default_nettype none
// HSA actram | 激活码和尺度存储 | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8，QUANT 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/mem/otpu_actram.sv
// Neighbors: zcu102_shell, quant, dma, mxu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_actram import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  logic clk,
  input  logic rst,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t actram_perf,
  // A8 元素写掩码，64 位尺度独立写
  input  logic [C.ULANES*C.QUANT_PW-1:0] act_we,
  input  logic [8-1:0] act_row,
  input  logic [32-1:0] act_idx,
  input  logic [C.ULANES*C.QUANT_PW*8-1:0] act_data,
  input  logic act_swe,
  input  logic [8-1:0] act_srow,
  input  logic [16-1:0] act_sblk,
  input  logic [64-1:0] act_sdata,
  input  logic act_dup,
  input  logic [8-1:0] act_off,
  input  logic [C.ULANES*C.QUANT_PW-1:0] lda_we,
  input  logic [8-1:0] lda_row,
  input  logic [32-1:0] lda_idx,
  input  logic [C.ULANES*C.QUANT_PW*8-1:0] lda_data,
  input  logic lda_swe,
  input  logic [8-1:0] lda_srow,
  input  logic [16-1:0] lda_sblk,
  input  logic [64-1:0] lda_sdata,
  // ACT 按列读使能和成对块号
  // FRZ-006: B 末码或尺度输入 t，落 RAM t+3，最早消费读 t+4，下一拍采样。
  input  logic [C.MCOLS-1:0] act_ren,
  input  logic act_ruse,
  input  logic [16-1:0] act_rblk,
  input  logic [16-1:0] act_rblk2,
  input  logic [C.MCOLS-1:0] act_rhi,
  input  logic [8-1:0] act_rgrp,
  // ACT 每列 D 字节和一份尺度
  output logic [C.MCOLS*C.D*8-1:0] act_rdata,
  output logic [C.MCOLS*64-1:0] act_rscale
);

  localparam int ROW_BITS = bits_for(C.ACT_ROWS);
  localparam int BLOCK_BITS = bits_for(C.ACT_BLOCKS);
  localparam int WRITE_LANES = C.ULANES*C.QUANT_PW;
  localparam bit DPORT = C.QONCE!=0;
  localparam int VARIANT = C.HSA_QUANT_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-QUANT): 激活码和尺度存储。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign actram_perf = '0;
    assign act_rdata = '0;
    assign act_rscale = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_actram_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_actram_base");
  end else begin : g_experiment
    $error("HSA_MISSING_actram_experiment");
  end
endmodule
`default_nettype wire
