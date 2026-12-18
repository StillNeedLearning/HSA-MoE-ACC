`include "hsa_defines.svh"
`default_nettype none
// HSA quant | 激活量化和 QST | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8，QUANT 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/vpu/otpu_quant.sv
// Neighbors: seq, zcu102_shell, tmem, actram, dma, mem_frontend, mxu, vpu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_quant import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  logic clk,
  input  logic rst,
  // 命令 start/rdy，MM go 单独释放
  input  hsa_types_pkg::cmd_t quant_cmd,
  input  logic quant_start,
  // 执行单元接受能力与完成
  output logic quant_rdy,
  output logic quant_done,
  output hsa_types_pkg::error_t quant_err,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t quant_perf,
  // TMEM P2，低 lane 在低位，32 位字地址
  output logic [C.ULANES-1:0] q_ren,
  output logic [C.ULANES*32-1:0] q_raddr,
  output logic [C.LANES-1:0] q_rben,
  output logic [C.LANES*32-1:0] q_rbad,
  // TMEM P2，低 lane 在低位，32 位字地址，定拍返回
  input  logic [C.ULANES*32-1:0] q_rdata,
  // TMEM P5，低 lane 在低位，32 位字地址
  output logic q3_ren,
  output logic [1*32-1:0] q3_raddr,
  // TMEM P5，低 lane 在低位，32 位字地址，定拍返回
  input  logic [1*32-1:0] q3_rdata,
  // TMEM P6，低 lane 在低位，32 位字地址
  output logic [C.ULANES-1:0] q2_ren,
  output logic [C.ULANES*32-1:0] q2_raddr,
  output logic [C.LANES-1:0] q2_rben,
  output logic [C.LANES*32-1:0] q2_rbad,
  // TMEM P6，低 lane 在低位，32 位字地址，定拍返回
  input  logic [C.ULANES*32-1:0] q2_rdata,
  // 整组授权 G4
  input  logic quant_gnt,
  // A8 元素写掩码，64 位尺度独立写
  output logic [C.ULANES*C.QUANT_PW-1:0] act_we,
  output logic [8-1:0] act_row,
  output logic [32-1:0] act_idx,
  output logic [C.ULANES*C.QUANT_PW*8-1:0] act_data,
  output logic act_swe,
  output logic [8-1:0] act_srow,
  output logic [16-1:0] act_sblk,
  output logic [64-1:0] act_sdata,
  output logic act_dup,
  output logic [8-1:0] act_off,
  // QONCE 写口互斥
  output logic act_busy,
  // QST 字地址、逐字节使能
  output logic sw_want,
  output logic sw_hold,
  output logic sw_req,
  output logic sw_we,
  output logic [C.AW-1:0] sw_addr,
  output logic [32*C.QUANT_SWW-1:0] sw_wdata,
  output logic [4*C.QUANT_SWW-1:0] sw_be,
  // 写接受与全局写空
  input  logic sw_rdy,
  // FRZ-001/006: QST 末写后等全局排空；QACT 的 done 与 ACT 实际落 RAM 分开。
  input  logic sw_wr_idle,
  // 候选直通，停顿时保持完整载荷
  input  logic mxu_fwd_valid,
  input  logic [C.ULANES*32-1:0] mxu_fwd_data,
  input  logic [C.ULANES-1:0] mxu_fwd_mask,
  input  logic [8-1:0] mxu_fwd_row,
  input  logic [16-1:0] mxu_fwd_blk,
  input  logic [32-1:0] mxu_fwd_dst,
  input  logic mxu_fwd_first,
  input  logic mxu_fwd_last,
  input  hsa_types_pkg::tag_t mxu_fwd_tag,
  // 仅 Q_SOURCE 选中源可见 ready
  output logic mxu_fwd_ready,
  // 候选直通，停顿时保持完整载荷
  input  logic vpu_fwd_valid,
  input  logic [C.LANES*32-1:0] vpu_fwd_data,
  input  logic [C.LANES-1:0] vpu_fwd_mask,
  input  logic [8-1:0] vpu_fwd_row,
  input  logic [16-1:0] vpu_fwd_blk,
  input  logic [32-1:0] vpu_fwd_dst,
  input  logic vpu_fwd_first,
  input  logic vpu_fwd_last,
  input  hsa_types_pkg::tag_t vpu_fwd_tag,
  // 仅 Q_SOURCE 选中源可见 ready
  output logic vpu_fwd_ready
);

  localparam int QG = 4*C.ACT_BLOCKS>C.TMEM_WORDS/C.D ? 4*C.ACT_BLOCKS : C.TMEM_WORDS/C.D;
  localparam int Q_GR = QG<=8 ? 8 : 1<<bits_for(QG);
  localparam int VARIANT = C.HSA_QUANT_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-QUANT): 激活量化和 QST。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign quant_rdy = '0;
    assign quant_done = '0;
    assign quant_err = hsa_types_pkg::ERR_NONE;
    assign quant_perf = '0;
    assign q_ren = '0;
    assign q_raddr = '0;
    assign q_rben = '0;
    assign q_rbad = '0;
    assign q3_ren = '0;
    assign q3_raddr = '0;
    assign q2_ren = '0;
    assign q2_raddr = '0;
    assign q2_rben = '0;
    assign q2_rbad = '0;
    assign act_we = '0;
    assign act_row = '0;
    assign act_idx = '0;
    assign act_data = '0;
    assign act_swe = '0;
    assign act_srow = '0;
    assign act_sblk = '0;
    assign act_sdata = '0;
    assign act_dup = '0;
    assign act_off = '0;
    assign act_busy = '0;
    assign sw_want = '0;
    assign sw_hold = '0;
    assign sw_req = '0;
    assign sw_we = '0;
    assign sw_addr = '0;
    assign sw_wdata = '0;
    assign sw_be = '0;
    assign mxu_fwd_ready = '0;
    assign vpu_fwd_ready = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_quant_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_quant_base");
  end else begin : g_experiment
    $error("HSA_MISSING_quant_experiment");
  end
endmodule
`default_nettype wire
