`include "hsa_defines.svh"
`default_nettype none
// HSA seq | 取指、调度和完成跟踪 | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8，SEQ 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/seq/otpu_seq.sv
// Neighbors: zcu102_shell, mem_frontend, dma, mxu, quant, vpu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_seq import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1,
  parameter int ISSUE_MODE = C.ISSUE_MODE
) (
  input  logic clk,
  input  logic rst,
  // ARG0 在低位，RUN 前稳定
  input  logic run,
  input  logic stop_req,
  input  logic clear_req,
  input  logic [8*32-1:0] rinit,
  input  logic ic_inv,
  input  logic [32-1:0] ic_base,
  input  logic [32-1:0] ic_n,
  // 程序与 WAITC 行写，装载期间禁止发射
  input  logic im_we,
  input  logic [32-1:0] im_row,
  input  logic [C.D*8-1:0] im_data,
  input  logic sc_we,
  input  logic [32-1:0] sc_row,
  input  logic [256-1:0] sc_data,
  // 核状态与 CHAIN，halted 不表示写排空
  output logic halted,
  output hsa_types_pkg::error_t seq_error,
  output logic [32-1:0] icount,
  output logic chain_req,
  output logic [C.AW-1:0] chain_addr,
  output logic [32-1:0] chain_n,
  output logic ic_busy,
  // 可选取指填充，B 口字地址
  output logic ic_req,
  output logic [32-1:0] ic_addr,
  // 取指返回
  input  logic ic_gnt,
  input  logic ic_rv,
  input  logic [C.D*8-1:0] ic_data,
  // 命令 start/rdy，MM go 单独释放
  output hsa_types_pkg::cmd_t dma_cmd,
  output logic dma_start,
  // 执行单元接受能力与完成
  input  logic dma_rdy,
  input  logic dma_done,
  input  hsa_types_pkg::error_t dma_err,
  // 命令 start/rdy，MM go 单独释放
  output hsa_types_pkg::cmd_t mxu_cmd,
  output logic mxu_start,
  output logic mxu_go,
  // 执行单元接受能力与完成
  input  logic mxu_rdy,
  input  logic mxu_done,
  input  hsa_types_pkg::error_t mxu_err,
  // 命令 start/rdy，MM go 单独释放
  output hsa_types_pkg::cmd_t quant_cmd,
  output logic quant_start,
  // 执行单元接受能力与完成
  input  logic quant_rdy,
  input  logic quant_done,
  input  hsa_types_pkg::error_t quant_err,
  // 命令 start/rdy，MM go 单独释放
  output hsa_types_pkg::cmd_t vpu_cmd,
  output logic vpu_start,
  // 执行单元接受能力与完成
  input  logic vpu_rdy,
  input  logic vpu_done,
  input  hsa_types_pkg::error_t vpu_err,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t seq_perf
);

  localparam config_t EFFECTIVE = with_issue(C, ISSUE_MODE);

  localparam int IMEM_SLOTS = C.IMEM_WORDS/INSN_WORDS;
  localparam int PC_BITS = bits_for(IMEM_SLOTS);
  localparam int COUNT_BITS = bits_for(IMEM_SLOTS+1);
  // 仅定义实现所需的静态选择，当前空壳不执行发射。
  localparam bit MULTI_INFLIGHT = ISSUE_MODE != ISSUE_SERIAL;
  localparam bit USE_SCOREBOARD = ISSUE_MODE == ISSUE_SCOREBOARD;
  localparam bit USE_WAITC = EFFECTIVE.SEQ_WC != 0;
  // FRZ-003: 窗口容量与在途执行数分开。B 每单元最多一笔，同拍逐路收 done。
  localparam int EXEC_LIMIT = !MULTI_INFLIGHT ? 1 :
      (PROFILE == PROFILE_B ? B_EXEC_UNITS * B_UNIT_LIMIT : C.WIN);
  // ACTIVE_SLOTS 只表示窗口槽，不是可同时接受命令的单元数。
  localparam int ACTIVE_SLOTS = MULTI_INFLIGHT ? C.WIN : 1;
  localparam int VARIANT = C.HSA_SEQ_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(EFFECTIVE)) u_contract ();

  // TODO(HSA-SEQ): 取指、调度和完成跟踪。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign halted = '0;
    assign seq_error = hsa_types_pkg::ERR_NONE;
    assign icount = '0;
    assign chain_req = '0;
    assign chain_addr = '0;
    assign chain_n = '0;
    assign ic_busy = '0;
    assign ic_req = '0;
    assign ic_addr = '0;
    assign dma_cmd = '0;
    assign dma_start = '0;
    assign mxu_cmd = '0;
    assign mxu_start = '0;
    assign mxu_go = '0;
    assign quant_cmd = '0;
    assign quant_start = '0;
    assign vpu_cmd = '0;
    assign vpu_start = '0;
    assign seq_perf = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_seq_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_seq_base");
  end else begin : g_experiment
    $error("HSA_MISSING_seq_experiment");
  end
endmodule
`default_nettype wire
