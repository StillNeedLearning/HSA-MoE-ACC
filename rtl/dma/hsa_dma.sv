`include "hsa_defines.svh"
`default_nettype none
// HSA dma | LD/ST、状态搬运与 SE 控制 | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8，DMA 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/dma/otpu_dma.sv
// Neighbors: seq, zcu102_shell, tmem, actram, quant, mem_frontend, vpu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_dma import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  logic clk,
  input  logic rst,
  // 命令 start/rdy，MM go 单独释放
  input  hsa_types_pkg::cmd_t dma_cmd,
  input  logic dma_start,
  // 执行单元接受能力与完成
  output logic dma_rdy,
  output logic dma_done,
  output hsa_types_pkg::error_t dma_err,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t dma_perf,
  // TMEM P1，低 lane 在低位，32 位字地址
  output logic [C.LANES-1:0] dm_ren,
  output logic [C.LANES*32-1:0] dm_raddr,
  output logic [C.LANES-1:0] dm_rben,
  output logic [C.LANES*32-1:0] dm_rbad,
  // TMEM P1，低 lane 在低位，32 位字地址，定拍返回
  input  logic [C.LANES*32-1:0] dm_rdata,
  // TMEM W0，按 lane 提交
  output logic [C.LANES-1:0] dm_wen,
  output logic [C.LANES*32-1:0] dm_waddr,
  output logic [C.LANES*32-1:0] dm_wdata,
  // A8 元素写掩码，64 位尺度独立写
  output logic [C.ULANES*C.QUANT_PW-1:0] lda_we,
  output logic [8-1:0] lda_row,
  output logic [32-1:0] lda_idx,
  output logic [C.ULANES*C.QUANT_PW*8-1:0] lda_data,
  output logic lda_swe,
  output logic [8-1:0] lda_srow,
  output logic [16-1:0] lda_sblk,
  output logic [64-1:0] lda_sdata,
  // QONCE 写口互斥
  input  logic act_busy,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  output logic dma_b_req,
  output logic [C.AW-1:0] dma_b_addr,
  output logic dma_b_we,
  output logic [C.D/4-1:0] dma_b_wmask,
  output logic [C.D*8-1:0] dma_b_wdata,
  // 按源有序返回，gnt 表示接受
  // FRZ-001: 核域全局写排空。末笔获准后等待此反馈，gnt 不等于写完成。
  input  logic wr_idle_i,
  input  logic dma_b_gnt,
  input  logic dma_b_rvalid,
  input  logic [C.D*8-1:0] dma_b_rdata,
  // WAITW 保留
  output logic ww_held,
  // 可选共享 SE，SR=1
  output logic ss_req,
  output hsa_types_pkg::ss_cfg_t ss_cfg,
  output logic ss_pe,
  output logic ss_in_v,
  output logic [C.LANES*32-1:0] ss_in_d,
  output logic [3-1:0] ss_fk,
  output logic [5-1:0] ss_fi,
  output logic [C.LANES*32-1:0] ss_fd,
  // SE 返回
  input  logic ss_gnt,
  input  logic ss_y_v,
  input  logic [C.LANES*32-1:0] ss_y_d,
  input  logic ss_o_v,
  input  logic [32-1:0] ss_o_d
);

  localparam int FIFO_PTR_BITS = bits_for(C.DMA_DEPTH);
  localparam bit LDA = C.QONCE!=0;
  localparam int VARIANT = C.HSA_DMA_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-DMA): LD/ST、状态搬运与 SE 控制。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign dma_rdy = '0;
    assign dma_done = '0;
    assign dma_err = hsa_types_pkg::ERR_NONE;
    assign dma_perf = '0;
    assign dm_ren = '0;
    assign dm_raddr = '0;
    assign dm_rben = '0;
    assign dm_rbad = '0;
    assign dm_wen = '0;
    assign dm_waddr = '0;
    assign dm_wdata = '0;
    assign lda_we = '0;
    assign lda_row = '0;
    assign lda_idx = '0;
    assign lda_data = '0;
    assign lda_swe = '0;
    assign lda_srow = '0;
    assign lda_sblk = '0;
    assign lda_sdata = '0;
    assign dma_b_req = '0;
    assign dma_b_addr = '0;
    assign dma_b_we = '0;
    assign dma_b_wmask = '0;
    assign dma_b_wdata = '0;
    assign ww_held = '0;
    assign ss_req = '0;
    assign ss_cfg = '0;
    assign ss_pe = '0;
    assign ss_in_v = '0;
    assign ss_in_d = '0;
    assign ss_fk = '0;
    assign ss_fi = '0;
    assign ss_fd = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_dma_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_dma_base");
  end else begin : g_experiment
    $error("HSA_MISSING_dma_experiment");
  end
endmodule
`default_nettype wire
