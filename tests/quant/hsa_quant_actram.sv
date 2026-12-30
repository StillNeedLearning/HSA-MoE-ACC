`default_nettype none
// Joint B test top. Keep the actual write interface internal. The testbench
// supplies SEQ/TMEM/SW and the ACT reader. No board I/O or system scheduler.
module hsa_quant_actram import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_B,
  parameter bit HSA_SCAFFOLD = 1'b0,
  parameter config_t C = preset(PROFILE)
) (
  input wire clk, rst,
  input wire hsa_types_pkg::cmd_t quant_cmd,
  input wire quant_start, quant_gnt,
  output wire quant_rdy, quant_done,
  output wire hsa_types_pkg::error_t quant_err,
  output wire [C.ULANES-1:0] q_ren, q2_ren,
  output wire [C.ULANES*32-1:0] q_raddr, q2_raddr,
  output wire [C.LANES-1:0] q_rben, q2_rben,
  output wire [C.LANES*32-1:0] q_rbad, q2_rbad,
  input wire [C.ULANES*32-1:0] q_rdata, q2_rdata,
  output wire q3_ren,
  output wire [31:0] q3_raddr,
  input wire [31:0] q3_rdata,
  output wire sw_want, sw_hold, sw_req, sw_we,
  output wire [C.AW-1:0] sw_addr,
  output wire [32*C.QUANT_SWW-1:0] sw_wdata,
  output wire [4*C.QUANT_SWW-1:0] sw_be,
  input wire sw_rdy, sw_wr_idle,
  input wire [C.MCOLS-1:0] act_ren, act_rhi,
  input wire act_ruse,
  input wire [15:0] act_rblk, act_rblk2,
  input wire [7:0] act_rgrp,
  output wire [C.MCOLS*C.D*8-1:0] act_rdata,
  output wire [C.MCOLS*64-1:0] act_rscale
);
  localparam int L = C.ULANES*C.QUANT_PW;
  wire [L-1:0] act_we;
  wire [8*L-1:0] act_data;
  wire [7:0] act_row, act_srow, act_off;
  wire [31:0] act_idx;
  wire [15:0] act_sblk;
  wire [63:0] act_sdata;
  wire act_swe, act_dup;
  wire act_busy, mxu_fwd_ready, vpu_fwd_ready;
  wire hsa_types_pkg::perf_t quant_perf, actram_perf;
  wire hsa_types_pkg::tag_t unused_tag;
  assign unused_tag = '0;

  (* keep_hierarchy = "yes" *)
  hsa_quant #(.PROFILE(PROFILE), .C(C), .HSA_SCAFFOLD(HSA_SCAFFOLD)) u_quant (
    .mxu_fwd_valid(1'b0), .mxu_fwd_data('0), .mxu_fwd_mask('0), .mxu_fwd_row('0),
    .mxu_fwd_blk('0), .mxu_fwd_dst('0), .mxu_fwd_first(1'b0), .mxu_fwd_last(1'b0),
    .mxu_fwd_tag(unused_tag), .vpu_fwd_valid(1'b0), .vpu_fwd_data('0),
    .vpu_fwd_mask('0), .vpu_fwd_row('0), .vpu_fwd_blk('0), .vpu_fwd_dst('0),
    .vpu_fwd_first(1'b0), .vpu_fwd_last(1'b0), .vpu_fwd_tag(unused_tag), .*
  );
  (* keep_hierarchy = "yes" *)
  hsa_actram #(.PROFILE(PROFILE), .C(C), .HSA_SCAFFOLD(HSA_SCAFFOLD)) u_actram (
    .lda_we('0), .lda_row('0), .lda_idx('0), .lda_data('0), .lda_swe(1'b0),
    .lda_srow('0), .lda_sblk('0), .lda_sdata('0), .*
  );
endmodule
`default_nettype wire
