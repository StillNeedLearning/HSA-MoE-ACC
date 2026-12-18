`include "hsa_defines.svh"
`default_nettype none
// HSA core | 核内结构连接 | structural wiring / 仅结构
// Spec: 架构 v2 §4、§8
// Reference: third_party/opentpu/rtl/top/otpu_slice.sv
// Neighbors: zcu102_shell. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_core import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1,
  parameter int ISSUE_MODE = C.ISSUE_MODE
) (
  input  logic clk,
  input  logic rst,
  input  logic clk_f,
  // ARG0 在低位，RUN 前稳定
  input  logic run,
  input  logic stop_req,
  input  logic clear_req,
  input  logic [8*32-1:0] rinit,
  input  logic ic_inv,
  input  logic [32-1:0] ic_base,
  input  logic [32-1:0] ic_n,
  // 核状态与 CHAIN，halted 不表示写排空
  output logic halted,
  output hsa_types_pkg::error_t seq_error,
  output logic [32-1:0] icount,
  output logic chain_req,
  output logic [C.AW-1:0] chain_addr,
  output logic [32-1:0] chain_n,
  output logic ic_busy,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t seq_perf,
  output hsa_types_pkg::perf_t dma_perf,
  output hsa_types_pkg::perf_t mxu_perf,
  output hsa_types_pkg::perf_t quant_perf,
  output hsa_types_pkg::perf_t vpu_perf,
  output hsa_types_pkg::perf_t tmem_perf,
  output hsa_types_pkg::perf_t actram_perf,
  output hsa_types_pkg::perf_t mem_frontend_perf,
  // 原生口：命令与写数据独立，25 位行号，逐字节写掩码
  output logic [C.NCH-1:0] n_cvalid,
  output logic [C.NCH-1:0] n_cwe,
  output logic [25*C.NCH-1:0] n_caddr,
  output logic [C.NCH-1:0] n_wvalid,
  output logic [C.NCH*C.CB*8-1:0] n_wdata,
  output logic [C.NCH*C.CB-1:0] n_wmask,
  // 按通道顺序返回无 ready，写完按通道计数
  input  logic [C.NCH-1:0] n_cready,
  input  logic [C.NCH-1:0] n_wready,
  input  logic [C.NCH-1:0] n_rvalid,
  input  logic [C.NCH*C.CB*8-1:0] n_rdata,
  input  logic [16*C.NCH-1:0] n_wdone,
  input  logic [C.NCH-1:0] n_err,
  // LOAD 地址为逻辑字节，长度为指令条数
  input  logic load_req,
  input  logic [32-1:0] prog_addr,
  input  logic [32-1:0] prog_n,
  // 核内装载、读写排空分开报告
  output logic loading,
  output logic rd_idle,
  output logic wr_idle,
  // 所有来源停止发出且无待合并写
  output logic frontend_idle,
  output hsa_types_pkg::error_t frontend_error
);

  localparam config_t EFFECTIVE = with_issue(C, ISSUE_MODE);

  logic im_we;
  logic [32-1:0] im_row;
  logic [C.D*8-1:0] im_data;
  logic sc_we;
  logic [32-1:0] sc_row;
  logic [256-1:0] sc_data;
  logic ic_req;
  logic [32-1:0] ic_addr;
  logic ic_gnt;
  logic ic_rv;
  logic [C.D*8-1:0] ic_data;
  hsa_types_pkg::cmd_t dma_cmd;
  logic dma_start;
  logic dma_rdy;
  logic dma_done;
  hsa_types_pkg::error_t dma_err;
  hsa_types_pkg::cmd_t mxu_cmd;
  logic mxu_start;
  logic mxu_go;
  logic mxu_rdy;
  logic mxu_done;
  hsa_types_pkg::error_t mxu_err;
  hsa_types_pkg::cmd_t quant_cmd;
  logic quant_start;
  logic quant_rdy;
  logic quant_done;
  hsa_types_pkg::error_t quant_err;
  hsa_types_pkg::cmd_t vpu_cmd;
  logic vpu_start;
  logic vpu_rdy;
  logic vpu_done;
  hsa_types_pkg::error_t vpu_err;
  logic [C.ULANES-1:0] mx_ren;
  logic [C.ULANES*32-1:0] mx_raddr;
  logic [C.LANES-1:0] mx_rben;
  logic [C.LANES*32-1:0] mx_rbad;
  logic [C.ULANES*32-1:0] mx_rdata;
  logic [C.LANES-1:0] dm_ren;
  logic [C.LANES*32-1:0] dm_raddr;
  logic [C.LANES-1:0] dm_rben;
  logic [C.LANES*32-1:0] dm_rbad;
  logic [C.LANES*32-1:0] dm_rdata;
  logic [C.ULANES-1:0] q_ren;
  logic [C.ULANES*32-1:0] q_raddr;
  logic [C.LANES-1:0] q_rben;
  logic [C.LANES*32-1:0] q_rbad;
  logic [C.ULANES*32-1:0] q_rdata;
  logic [C.LANES-1:0] va_ren;
  logic [C.LANES*32-1:0] va_raddr;
  logic [C.LANES-1:0] va_rben;
  logic [C.LANES*32-1:0] va_rbad;
  logic [C.LANES*32-1:0] va_rdata;
  logic [C.LANES-1:0] vb_ren;
  logic [C.LANES*32-1:0] vb_raddr;
  logic [C.LANES-1:0] vb_rben;
  logic [C.LANES*32-1:0] vb_rbad;
  logic [C.LANES*32-1:0] vb_rdata;
  logic q3_ren;
  logic [1*32-1:0] q3_raddr;
  logic [1*32-1:0] q3_rdata;
  logic [C.ULANES-1:0] q2_ren;
  logic [C.ULANES*32-1:0] q2_raddr;
  logic [C.LANES-1:0] q2_rben;
  logic [C.LANES*32-1:0] q2_rbad;
  logic [C.ULANES*32-1:0] q2_rdata;
  logic [C.LANES-1:0] dm_wen;
  logic [C.LANES*32-1:0] dm_waddr;
  logic [C.LANES*32-1:0] dm_wdata;
  logic [C.ULANES-1:0] mx_wen;
  logic [C.ULANES*32-1:0] mx_waddr;
  logic [C.ULANES*32-1:0] mx_wdata;
  logic [C.LANES-1:0] v_wen;
  logic [C.LANES*32-1:0] v_waddr;
  logic [C.LANES*32-1:0] v_wdata;
  logic vpu_gnt;
  logic mxu_gnt;
  logic quant_gnt;
  logic mx_lost;
  logic v_rhold;
  logic v_ren;
  logic [C.ULANES*C.QUANT_PW-1:0] act_we;
  logic [8-1:0] act_row;
  logic [32-1:0] act_idx;
  logic [C.ULANES*C.QUANT_PW*8-1:0] act_data;
  logic act_swe;
  logic [8-1:0] act_srow;
  logic [16-1:0] act_sblk;
  logic [64-1:0] act_sdata;
  logic act_dup;
  logic [8-1:0] act_off;
  logic [C.ULANES*C.QUANT_PW-1:0] lda_we;
  logic [8-1:0] lda_row;
  logic [32-1:0] lda_idx;
  logic [C.ULANES*C.QUANT_PW*8-1:0] lda_data;
  logic lda_swe;
  logic [8-1:0] lda_srow;
  logic [16-1:0] lda_sblk;
  logic [64-1:0] lda_sdata;
  logic act_busy;
  logic [C.MCOLS-1:0] act_ren;
  logic act_ruse;
  logic [16-1:0] act_rblk;
  logic [16-1:0] act_rblk2;
  logic [C.MCOLS-1:0] act_rhi;
  logic [8-1:0] act_rgrp;
  logic [C.MCOLS*C.D*8-1:0] act_rdata;
  logic [C.MCOLS*64-1:0] act_rscale;
  logic dma_b_req;
  logic [C.AW-1:0] dma_b_addr;
  logic dma_b_we;
  logic [C.D/4-1:0] dma_b_wmask;
  logic [C.D*8-1:0] dma_b_wdata;
  logic dma_b_gnt;
  logic dma_b_rvalid;
  logic [C.D*8-1:0] dma_b_rdata;
  logic mxu_b_req;
  logic [C.AW-1:0] mxu_b_addr;
  logic mxu_b_gnt;
  logic mxu_b_rvalid;
  logic [C.D*8-1:0] mxu_b_rdata;
  logic mxu_a_req;
  logic [C.AW-1:0] mxu_a_addr;
  logic mxu_a_gnt;
  logic mxu_a_rvalid;
  logic [256-1:0] mxu_a_rdata;
  logic ww_held;
  logic sw_want;
  logic sw_hold;
  logic sw_req;
  logic sw_we;
  logic [C.AW-1:0] sw_addr;
  logic [32*C.QUANT_SWW-1:0] sw_wdata;
  logic [4*C.QUANT_SWW-1:0] sw_be;
  logic sw_rdy;
  // FRZ-001: DMA 与 QUANT 同一写债务域，前端唯一驱动。
  logic wr_idle_i;
  logic [bits_for(C.FIFO_DEPTH+1)-1:0] pf_level;
  logic pf_starve;
  logic pf_blocked;
  logic pf_req;
  logic [C.AW-1:0] pf_code_addr;
  logic [C.AW-1:0] pf_scale_addr;
  hsa_types_pkg::tag_t pf_tag;
  logic [bits_for(C.PREFETCH_SLOTS+1)-1:0] pf_credit;
  logic pf_grant;
  hsa_types_pkg::tag_t pf_return_tag;
  logic ss_req;
  hsa_types_pkg::ss_cfg_t ss_cfg;
  logic ss_pe;
  logic ss_in_v;
  logic [C.LANES*32-1:0] ss_in_d;
  logic [3-1:0] ss_fk;
  logic [5-1:0] ss_fi;
  logic [C.LANES*32-1:0] ss_fd;
  logic ss_gnt;
  logic ss_y_v;
  logic [C.LANES*32-1:0] ss_y_d;
  logic ss_o_v;
  logic [32-1:0] ss_o_d;
  logic mxu_fwd_valid;
  logic [C.ULANES*32-1:0] mxu_fwd_data;
  logic [C.ULANES-1:0] mxu_fwd_mask;
  logic [8-1:0] mxu_fwd_row;
  logic [16-1:0] mxu_fwd_blk;
  logic [32-1:0] mxu_fwd_dst;
  logic mxu_fwd_first;
  logic mxu_fwd_last;
  hsa_types_pkg::tag_t mxu_fwd_tag;
  logic mxu_fwd_ready;
  logic vpu_fwd_valid;
  logic [C.LANES*32-1:0] vpu_fwd_data;
  logic [C.LANES-1:0] vpu_fwd_mask;
  logic [8-1:0] vpu_fwd_row;
  logic [16-1:0] vpu_fwd_blk;
  logic [32-1:0] vpu_fwd_dst;
  logic vpu_fwd_first;
  logic vpu_fwd_last;
  hsa_types_pkg::tag_t vpu_fwd_tag;
  logic vpu_fwd_ready;

  hsa_seq #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_seq (
    .clk(clk),
    .rst(rst),
    .run(run),
    .stop_req(stop_req),
    .clear_req(clear_req),
    .rinit(rinit),
    .ic_inv(ic_inv),
    .ic_base(ic_base),
    .ic_n(ic_n),
    .im_we(im_we),
    .im_row(im_row),
    .im_data(im_data),
    .sc_we(sc_we),
    .sc_row(sc_row),
    .sc_data(sc_data),
    .halted(halted),
    .seq_error(seq_error),
    .icount(icount),
    .chain_req(chain_req),
    .chain_addr(chain_addr),
    .chain_n(chain_n),
    .ic_busy(ic_busy),
    .ic_req(ic_req),
    .ic_addr(ic_addr),
    .ic_gnt(ic_gnt),
    .ic_rv(ic_rv),
    .ic_data(ic_data),
    .dma_cmd(dma_cmd),
    .dma_start(dma_start),
    .dma_rdy(dma_rdy),
    .dma_done(dma_done),
    .dma_err(dma_err),
    .mxu_cmd(mxu_cmd),
    .mxu_start(mxu_start),
    .mxu_go(mxu_go),
    .mxu_rdy(mxu_rdy),
    .mxu_done(mxu_done),
    .mxu_err(mxu_err),
    .quant_cmd(quant_cmd),
    .quant_start(quant_start),
    .quant_rdy(quant_rdy),
    .quant_done(quant_done),
    .quant_err(quant_err),
    .vpu_cmd(vpu_cmd),
    .vpu_start(vpu_start),
    .vpu_rdy(vpu_rdy),
    .vpu_done(vpu_done),
    .vpu_err(vpu_err),
    .seq_perf(seq_perf)
  );

  hsa_dma #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_dma (
    .clk(clk),
    .rst(rst),
    .dma_cmd(dma_cmd),
    .dma_start(dma_start),
    .dma_rdy(dma_rdy),
    .dma_done(dma_done),
    .dma_err(dma_err),
    .wr_idle_i(wr_idle_i),
    .dma_perf(dma_perf),
    .dm_ren(dm_ren),
    .dm_raddr(dm_raddr),
    .dm_rben(dm_rben),
    .dm_rbad(dm_rbad),
    .dm_rdata(dm_rdata),
    .dm_wen(dm_wen),
    .dm_waddr(dm_waddr),
    .dm_wdata(dm_wdata),
    .lda_we(lda_we),
    .lda_row(lda_row),
    .lda_idx(lda_idx),
    .lda_data(lda_data),
    .lda_swe(lda_swe),
    .lda_srow(lda_srow),
    .lda_sblk(lda_sblk),
    .lda_sdata(lda_sdata),
    .act_busy(act_busy),
    .dma_b_req(dma_b_req),
    .dma_b_addr(dma_b_addr),
    .dma_b_we(dma_b_we),
    .dma_b_wmask(dma_b_wmask),
    .dma_b_wdata(dma_b_wdata),
    .dma_b_gnt(dma_b_gnt),
    .dma_b_rvalid(dma_b_rvalid),
    .dma_b_rdata(dma_b_rdata),
    .ww_held(ww_held),
    .ss_req(ss_req),
    .ss_cfg(ss_cfg),
    .ss_pe(ss_pe),
    .ss_in_v(ss_in_v),
    .ss_in_d(ss_in_d),
    .ss_fk(ss_fk),
    .ss_fi(ss_fi),
    .ss_fd(ss_fd),
    .ss_gnt(ss_gnt),
    .ss_y_v(ss_y_v),
    .ss_y_d(ss_y_d),
    .ss_o_v(ss_o_v),
    .ss_o_d(ss_o_d)
  );

  hsa_mem_frontend #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_mem_frontend (
    .clk(clk),
    .rst(rst),
    .im_we(im_we),
    .im_row(im_row),
    .im_data(im_data),
    .sc_we(sc_we),
    .sc_row(sc_row),
    .sc_data(sc_data),
    .ic_req(ic_req),
    .ic_addr(ic_addr),
    .ic_gnt(ic_gnt),
    .ic_rv(ic_rv),
    .ic_data(ic_data),
    .mem_frontend_perf(mem_frontend_perf),
    .dma_b_req(dma_b_req),
    .dma_b_addr(dma_b_addr),
    .dma_b_we(dma_b_we),
    .dma_b_wmask(dma_b_wmask),
    .dma_b_wdata(dma_b_wdata),
    .dma_b_gnt(dma_b_gnt),
    .dma_b_rvalid(dma_b_rvalid),
    .dma_b_rdata(dma_b_rdata),
    .mxu_b_req(mxu_b_req),
    .mxu_b_addr(mxu_b_addr),
    .mxu_b_gnt(mxu_b_gnt),
    .mxu_b_rvalid(mxu_b_rvalid),
    .mxu_b_rdata(mxu_b_rdata),
    .mxu_a_req(mxu_a_req),
    .mxu_a_addr(mxu_a_addr),
    .mxu_a_gnt(mxu_a_gnt),
    .mxu_a_rvalid(mxu_a_rvalid),
    .mxu_a_rdata(mxu_a_rdata),
    .ww_held(ww_held),
    .sw_want(sw_want),
    .sw_hold(sw_hold),
    .sw_req(sw_req),
    .sw_we(sw_we),
    .sw_addr(sw_addr),
    .sw_wdata(sw_wdata),
    .sw_be(sw_be),
    .sw_rdy(sw_rdy),
    .sw_wr_idle(wr_idle_i),
    .pf_level(pf_level),
    .pf_starve(pf_starve),
    .pf_blocked(pf_blocked),
    .pf_req(pf_req),
    .pf_code_addr(pf_code_addr),
    .pf_scale_addr(pf_scale_addr),
    .pf_tag(pf_tag),
    .pf_credit(pf_credit),
    .pf_grant(pf_grant),
    .pf_return_tag(pf_return_tag),
    .n_cvalid(n_cvalid),
    .n_cwe(n_cwe),
    .n_caddr(n_caddr),
    .n_wvalid(n_wvalid),
    .n_wdata(n_wdata),
    .n_wmask(n_wmask),
    .n_cready(n_cready),
    .n_wready(n_wready),
    .n_rvalid(n_rvalid),
    .n_rdata(n_rdata),
    .n_wdone(n_wdone),
    .n_err(n_err),
    .load_req(load_req),
    .prog_addr(prog_addr),
    .prog_n(prog_n),
    .loading(loading),
    .rd_idle(rd_idle),
    .wr_idle(wr_idle),
    .frontend_idle(frontend_idle),
    .frontend_error(frontend_error)
  );

  hsa_mxu #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_mxu (
    .clk(clk),
    .rst(rst),
    .clk_f(clk_f),
    .mxu_cmd(mxu_cmd),
    .mxu_start(mxu_start),
    .mxu_go(mxu_go),
    .mxu_rdy(mxu_rdy),
    .mxu_done(mxu_done),
    .mxu_err(mxu_err),
    .mxu_perf(mxu_perf),
    .mx_ren(mx_ren),
    .mx_raddr(mx_raddr),
    .mx_rben(mx_rben),
    .mx_rbad(mx_rbad),
    .mx_rdata(mx_rdata),
    .mx_wen(mx_wen),
    .mx_waddr(mx_waddr),
    .mx_wdata(mx_wdata),
    .mxu_gnt(mxu_gnt),
    .mx_lost(mx_lost),
    .act_ren(act_ren),
    .act_ruse(act_ruse),
    .act_rblk(act_rblk),
    .act_rblk2(act_rblk2),
    .act_rhi(act_rhi),
    .act_rgrp(act_rgrp),
    .act_rdata(act_rdata),
    .act_rscale(act_rscale),
    .mxu_b_req(mxu_b_req),
    .mxu_b_addr(mxu_b_addr),
    .mxu_b_gnt(mxu_b_gnt),
    .mxu_b_rvalid(mxu_b_rvalid),
    .mxu_b_rdata(mxu_b_rdata),
    .mxu_a_req(mxu_a_req),
    .mxu_a_addr(mxu_a_addr),
    .mxu_a_gnt(mxu_a_gnt),
    .mxu_a_rvalid(mxu_a_rvalid),
    .mxu_a_rdata(mxu_a_rdata),
    .pf_level(pf_level),
    .pf_starve(pf_starve),
    .pf_blocked(pf_blocked),
    .pf_req(pf_req),
    .pf_code_addr(pf_code_addr),
    .pf_scale_addr(pf_scale_addr),
    .pf_tag(pf_tag),
    .pf_credit(pf_credit),
    .pf_grant(pf_grant),
    .pf_return_tag(pf_return_tag),
    .mxu_fwd_valid(mxu_fwd_valid),
    .mxu_fwd_data(mxu_fwd_data),
    .mxu_fwd_mask(mxu_fwd_mask),
    .mxu_fwd_row(mxu_fwd_row),
    .mxu_fwd_blk(mxu_fwd_blk),
    .mxu_fwd_dst(mxu_fwd_dst),
    .mxu_fwd_first(mxu_fwd_first),
    .mxu_fwd_last(mxu_fwd_last),
    .mxu_fwd_tag(mxu_fwd_tag),
    .mxu_fwd_ready(mxu_fwd_ready)
  );

  hsa_vpu #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_vpu (
    .clk(clk),
    .rst(rst),
    .vpu_cmd(vpu_cmd),
    .vpu_start(vpu_start),
    .vpu_rdy(vpu_rdy),
    .vpu_done(vpu_done),
    .vpu_err(vpu_err),
    .vpu_perf(vpu_perf),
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
    .v_wen(v_wen),
    .v_waddr(v_waddr),
    .v_wdata(v_wdata),
    .vpu_gnt(vpu_gnt),
    .v_rhold(v_rhold),
    .v_ren(v_ren),
    .ss_req(ss_req),
    .ss_cfg(ss_cfg),
    .ss_pe(ss_pe),
    .ss_in_v(ss_in_v),
    .ss_in_d(ss_in_d),
    .ss_fk(ss_fk),
    .ss_fi(ss_fi),
    .ss_fd(ss_fd),
    .ss_gnt(ss_gnt),
    .ss_y_v(ss_y_v),
    .ss_y_d(ss_y_d),
    .ss_o_v(ss_o_v),
    .ss_o_d(ss_o_d),
    .vpu_fwd_valid(vpu_fwd_valid),
    .vpu_fwd_data(vpu_fwd_data),
    .vpu_fwd_mask(vpu_fwd_mask),
    .vpu_fwd_row(vpu_fwd_row),
    .vpu_fwd_blk(vpu_fwd_blk),
    .vpu_fwd_dst(vpu_fwd_dst),
    .vpu_fwd_first(vpu_fwd_first),
    .vpu_fwd_last(vpu_fwd_last),
    .vpu_fwd_tag(vpu_fwd_tag),
    .vpu_fwd_ready(vpu_fwd_ready)
  );

  hsa_quant #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_quant (
    .clk(clk),
    .rst(rst),
    .quant_cmd(quant_cmd),
    .quant_start(quant_start),
    .quant_rdy(quant_rdy),
    .quant_done(quant_done),
    .quant_err(quant_err),
    .quant_perf(quant_perf),
    .q_ren(q_ren),
    .q_raddr(q_raddr),
    .q_rben(q_rben),
    .q_rbad(q_rbad),
    .q_rdata(q_rdata),
    .q3_ren(q3_ren),
    .q3_raddr(q3_raddr),
    .q3_rdata(q3_rdata),
    .q2_ren(q2_ren),
    .q2_raddr(q2_raddr),
    .q2_rben(q2_rben),
    .q2_rbad(q2_rbad),
    .q2_rdata(q2_rdata),
    .quant_gnt(quant_gnt),
    .act_we(act_we),
    .act_row(act_row),
    .act_idx(act_idx),
    .act_data(act_data),
    .act_swe(act_swe),
    .act_srow(act_srow),
    .act_sblk(act_sblk),
    .act_sdata(act_sdata),
    .act_dup(act_dup),
    .act_off(act_off),
    .act_busy(act_busy),
    .sw_want(sw_want),
    .sw_hold(sw_hold),
    .sw_req(sw_req),
    .sw_we(sw_we),
    .sw_addr(sw_addr),
    .sw_wdata(sw_wdata),
    .sw_be(sw_be),
    .sw_rdy(sw_rdy),
    .sw_wr_idle(wr_idle_i),
    .mxu_fwd_valid(mxu_fwd_valid),
    .mxu_fwd_data(mxu_fwd_data),
    .mxu_fwd_mask(mxu_fwd_mask),
    .mxu_fwd_row(mxu_fwd_row),
    .mxu_fwd_blk(mxu_fwd_blk),
    .mxu_fwd_dst(mxu_fwd_dst),
    .mxu_fwd_first(mxu_fwd_first),
    .mxu_fwd_last(mxu_fwd_last),
    .mxu_fwd_tag(mxu_fwd_tag),
    .mxu_fwd_ready(mxu_fwd_ready),
    .vpu_fwd_valid(vpu_fwd_valid),
    .vpu_fwd_data(vpu_fwd_data),
    .vpu_fwd_mask(vpu_fwd_mask),
    .vpu_fwd_row(vpu_fwd_row),
    .vpu_fwd_blk(vpu_fwd_blk),
    .vpu_fwd_dst(vpu_fwd_dst),
    .vpu_fwd_first(vpu_fwd_first),
    .vpu_fwd_last(vpu_fwd_last),
    .vpu_fwd_tag(vpu_fwd_tag),
    .vpu_fwd_ready(vpu_fwd_ready)
  );

  hsa_actram #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_actram (
    .clk(clk),
    .rst(rst),
    .actram_perf(actram_perf),
    .act_we(act_we),
    .act_row(act_row),
    .act_idx(act_idx),
    .act_data(act_data),
    .act_swe(act_swe),
    .act_srow(act_srow),
    .act_sblk(act_sblk),
    .act_sdata(act_sdata),
    .act_dup(act_dup),
    .act_off(act_off),
    .lda_we(lda_we),
    .lda_row(lda_row),
    .lda_idx(lda_idx),
    .lda_data(lda_data),
    .lda_swe(lda_swe),
    .lda_srow(lda_srow),
    .lda_sblk(lda_sblk),
    .lda_sdata(lda_sdata),
    .act_ren(act_ren),
    .act_ruse(act_ruse),
    .act_rblk(act_rblk),
    .act_rblk2(act_rblk2),
    .act_rhi(act_rhi),
    .act_rgrp(act_rgrp),
    .act_rdata(act_rdata),
    .act_rscale(act_rscale)
  );

  hsa_tmem #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_tmem (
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
endmodule
`default_nettype wire
