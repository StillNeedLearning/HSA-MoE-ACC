`include "hsa_defines.svh"
`default_nettype none
// HSA mxu | 权重流、矩阵阵列与写回 | HSA_SCAFFOLD=0 且 VARIANT=1/2 为 W8 基础版/跨块流水版
// Spec: 架构 v2 §4、§8，MXU 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/mxu/otpu_mxu.sv
// Neighbors: seq, zcu102_shell, tmem, actram, mem_frontend, quant. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_mxu import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1,
  parameter int VARIANT = C.HSA_MXU_VARIANT,
  // 每个 ACT 行的 K 并行度。单行时可把 4 个物理列改接到同一行的不同 K 段。
  parameter int K_PAR = 16,
  parameter int FOLD_M1 = 0,
  parameter int FAST_K = 0,
  parameter int STREAM_ROWS = 0,
  parameter int EPI_OVERLAP = 0,
  parameter int ROW_PINGPONG = 0
) (
  input  wire logic clk,
  input  wire logic rst,
  input  wire logic clk_f,
  // 命令 start/rdy，MM go 单独释放
  input  wire hsa_types_pkg::cmd_t mxu_cmd,
  input  wire logic mxu_start,
  // FRZ-004: B 每次 start 后仅一次 go。放行前不得消费 ACT、动态 KV、旧累加或写回。
  input  wire logic mxu_go,
  // 执行单元接受能力与完成
  output logic mxu_rdy,
  output logic mxu_done,
  output hsa_types_pkg::error_t mxu_err,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t mxu_perf,
  // TMEM P0，低 lane 在低位，32 位字地址
  output logic [C.ULANES-1:0] mx_ren,
  output logic [C.ULANES*32-1:0] mx_raddr,
  output logic [C.LANES-1:0] mx_rben,
  output logic [C.LANES*32-1:0] mx_rbad,
  // TMEM P0，低 lane 在低位，32 位字地址，定拍返回
  input  wire logic [C.ULANES*32-1:0] mx_rdata,
  // TMEM W1，按 lane 提交
  output logic [C.ULANES-1:0] mx_wen,
  output logic [C.ULANES*32-1:0] mx_waddr,
  output logic [C.ULANES*32-1:0] mx_wdata,
  // 整组授权 G3
  input  wire logic mxu_gnt,
  // MXU 读重放
  input  wire logic mx_lost,
  // ACT 按列读使能和成对块号
  output logic [C.MCOLS-1:0] act_ren,
  output logic act_ruse,
  output logic [16-1:0] act_rblk,
  output logic [16-1:0] act_rblk2,
  output logic [C.MCOLS-1:0] act_rhi,
  output logic [8-1:0] act_rgrp,
  // ACT 每列 D 字节和一份尺度
  input  wire logic [C.MCOLS*C.D*8-1:0] act_rdata,
  input  wire logic [C.MCOLS*64-1:0] act_rscale,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  output logic mxu_b_req,
  output logic [C.AW-1:0] mxu_b_addr,
  // 按源有序返回，gnt 表示接受
  input  wire logic mxu_b_gnt,
  input  wire logic mxu_b_rvalid,
  input  wire logic [C.D*8-1:0] mxu_b_rdata,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  output logic mxu_a_req,
  output logic [C.AW-1:0] mxu_a_addr,
  // 按源有序返回，gnt 表示接受
  input  wire logic mxu_a_gnt,
  input  wire logic mxu_a_rvalid,
  input  wire logic [256-1:0] mxu_a_rdata,
  // 候选预取字地址与消费水位
  output logic [bits_for(C.FIFO_DEPTH+1)-1:0] pf_level,
  output logic pf_starve,
  output logic pf_blocked,
  output logic pf_req,
  output logic [C.AW-1:0] pf_code_addr,
  output logic [C.AW-1:0] pf_scale_addr,
  output hsa_types_pkg::tag_t pf_tag,
  // 预取数据复用 A/B，旧代只还信用
  input  wire logic [bits_for(C.PREFETCH_SLOTS+1)-1:0] pf_credit,
  input  wire logic pf_grant,
  input  wire hsa_types_pkg::tag_t pf_return_tag,
  // 候选直通，停顿时保持完整载荷
  output logic mxu_fwd_valid,
  output logic [C.ULANES*32-1:0] mxu_fwd_data,
  output logic [C.ULANES-1:0] mxu_fwd_mask,
  output logic [8-1:0] mxu_fwd_row,
  output logic [16-1:0] mxu_fwd_blk,
  output logic [32-1:0] mxu_fwd_dst,
  output logic mxu_fwd_first,
  output logic mxu_fwd_last,
  output hsa_types_pkg::tag_t mxu_fwd_tag,
  // 仅 Q_SOURCE 选中源可见 ready
  input  wire logic mxu_fwd_ready
);

  localparam int EL = C.MXU_E==0 ? C.MCOLS/2 : C.MXU_E;
  localparam int CLS = C.MXU_CL<C.D/8 ? C.MXU_CL : C.D/8;
  localparam int LROW = CLS+C.MCOLS+5;
  localparam int RF = C.MXU_RF_ROWS!=0 ? C.MXU_RF_ROWS : (LROW+7<=32 ? 32 : 64);
  localparam int FIFO_PTR_BITS = bits_for(C.FIFO_DEPTH);
  localparam bit TQ = C.TMEM_IMPL==3 && C.TMEM_RPL!=0;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // 同一端口和数值路径。阵列与供数参数正交，默认保留 R1/R3。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign mxu_rdy = '0;
    assign mxu_done = '0;
    assign mxu_err = hsa_types_pkg::ERR_NONE;
    assign mxu_perf = '0;
    assign mx_ren = '0;
    assign mx_raddr = '0;
    assign mx_rben = '0;
    assign mx_rbad = '0;
    assign mx_wen = '0;
    assign mx_waddr = '0;
    assign mx_wdata = '0;
    assign act_ren = '0;
    assign act_ruse = '0;
    assign act_rblk = '0;
    assign act_rblk2 = '0;
    assign act_rhi = '0;
    assign act_rgrp = '0;
    assign mxu_b_req = '0;
    assign mxu_b_addr = '0;
    assign mxu_a_req = '0;
    assign mxu_a_addr = '0;
    assign pf_level = '0;
    assign pf_starve = '0;
    assign pf_blocked = '0;
    assign pf_req = '0;
    assign pf_code_addr = '0;
    assign pf_scale_addr = '0;
    assign pf_tag = '0;
    assign mxu_fwd_valid = '0;
    assign mxu_fwd_data = '0;
    assign mxu_fwd_mask = '0;
    assign mxu_fwd_row = '0;
    assign mxu_fwd_blk = '0;
    assign mxu_fwd_dst = '0;
    assign mxu_fwd_first = '0;
    assign mxu_fwd_last = '0;
    assign mxu_fwd_tag = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_mxu_reference");
  end else if (VARIANT == 1 || VARIANT == 2) begin : g_base
    // FRZ-004/006/009。首轮仅固定几何，禁止用未实现的特性冒充成功。
    if (C.D!=128 || C.MCOLS!=4 || C.WG!=1 || C.LANES!=8 || C.ULANES!=8 ||
        C.AW!=32 || C.ACT_BLOCKS!=128 || C.ACT_ROWS!=16 || C.FIFO_DEPTH<128 ||
        C.MXU_PUMP!=0 || C.MXU_SPL!=0 || C.KT!=0 || C.Q_SOURCE==2 ||
        C.PREFETCH_SLOTS!=0 || C.DSP_PACK!=0 || C.SUBBLOCK!=32 || C.WEIGHT_BUF!=0) begin : g_unsupported
      $error("HSA_CFG_mxu_w8_geometry");
    end
    if ((K_PAR!=16 && K_PAR!=32 && K_PAR!=64 && K_PAR!=128) ||
        (FOLD_M1!=0 && (FOLD_M1!=1 || K_PAR>32)) ||
        (FAST_K!=0 && (FAST_K!=1 || VARIANT!=2)) ||
        (STREAM_ROWS!=0 && STREAM_ROWS!=1) ||
        (EPI_OVERLAP!=0 && (EPI_OVERLAP!=1 || STREAM_ROWS!=1)) ||
        (ROW_PINGPONG!=0 && (ROW_PINGPONG!=1 || STREAM_ROWS!=1))) begin : g_invalid_array
      $error("HSA_CFG_mxu_array");
    end
    hsa_mxu_w8 #(.C(C), .OVERLAP_K(VARIANT==2), .K_PAR(K_PAR),
                 .FOLD_M1(FOLD_M1!=0), .FAST_K(FAST_K!=0), .STREAM_ROWS(STREAM_ROWS!=0),
                 .EPI_OVERLAP(EPI_OVERLAP!=0), .ROW_PINGPONG(ROW_PINGPONG!=0)) u_w8 (
      .clk(clk),
      .rst(rst),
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
      .pf_blocked(pf_blocked)
    );
    assign pf_req = '0;
    assign pf_code_addr = '0;
    assign pf_scale_addr = '0;
    assign pf_tag = '0;
    assign mxu_fwd_valid = '0;
    assign mxu_fwd_data = '0;
    assign mxu_fwd_mask = '0;
    assign mxu_fwd_row = '0;
    assign mxu_fwd_blk = '0;
    assign mxu_fwd_dst = '0;
    assign mxu_fwd_first = '0;
    assign mxu_fwd_last = '0;
    assign mxu_fwd_tag = '0;

  end
endmodule
`default_nettype wire
