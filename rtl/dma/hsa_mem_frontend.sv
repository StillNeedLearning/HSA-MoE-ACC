`include "hsa_defines.svh"
`default_nettype none
// HSA mem_frontend | 外存仲裁、来源标签和排空 | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8，DMA 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/top/otpu_slice.sv
// Neighbors: seq, zcu102_shell, dma, mxu, quant. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_mem_frontend import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  logic clk,
  input  logic rst,
  // 程序与 WAITC 行写，装载期间禁止发射
  output logic im_we,
  output logic [32-1:0] im_row,
  output logic [C.D*8-1:0] im_data,
  output logic sc_we,
  output logic [32-1:0] sc_row,
  output logic [256-1:0] sc_data,
  // 可选取指填充，B 口字地址
  input  logic ic_req,
  input  logic [32-1:0] ic_addr,
  // 取指返回
  output logic ic_gnt,
  output logic ic_rv,
  output logic [C.D*8-1:0] ic_data,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t mem_frontend_perf,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  input  logic dma_b_req,
  input  logic [C.AW-1:0] dma_b_addr,
  input  logic dma_b_we,
  input  logic [C.D/4-1:0] dma_b_wmask,
  input  logic [C.D*8-1:0] dma_b_wdata,
  // 按源有序返回，gnt 表示接受
  output logic dma_b_gnt,
  output logic dma_b_rvalid,
  output logic [C.D*8-1:0] dma_b_rdata,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  input  logic mxu_b_req,
  input  logic [C.AW-1:0] mxu_b_addr,
  // 按源有序返回，gnt 表示接受
  output logic mxu_b_gnt,
  output logic mxu_b_rvalid,
  output logic [C.D*8-1:0] mxu_b_rdata,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  input  logic mxu_a_req,
  input  logic [C.AW-1:0] mxu_a_addr,
  // 按源有序返回，gnt 表示接受
  output logic mxu_a_gnt,
  output logic mxu_a_rvalid,
  output logic [256-1:0] mxu_a_rdata,
  // WAITW 保留
  input  logic ww_held,
  // QST 字地址、逐字节使能
  input  logic sw_want,
  input  logic sw_hold,
  input  logic sw_req,
  input  logic sw_we,
  input  logic [C.AW-1:0] sw_addr,
  input  logic [32*C.QUANT_SWW-1:0] sw_wdata,
  input  logic [4*C.QUANT_SWW-1:0] sw_be,
  // 写接受与全局写空
  output logic sw_rdy,
  // FRZ-001/009: ST 与 SW 共享排空，含待发、当拍新写和桥内未确认写。读按源有序，返回不可阻塞。
  output logic sw_wr_idle,
  // 候选预取字地址与消费水位
  input  logic [bits_for(C.FIFO_DEPTH+1)-1:0] pf_level,
  input  logic pf_starve,
  input  logic pf_blocked,
  input  logic pf_req,
  input  logic [C.AW-1:0] pf_code_addr,
  input  logic [C.AW-1:0] pf_scale_addr,
  input  hsa_types_pkg::tag_t pf_tag,
  // 预取数据复用 A/B，旧代只还信用
  output logic [bits_for(C.PREFETCH_SLOTS+1)-1:0] pf_credit,
  output logic pf_grant,
  output hsa_types_pkg::tag_t pf_return_tag,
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

  localparam int VARIANT = C.HSA_DMA_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-DMA): 外存仲裁、来源标签和排空。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign im_we = '0;
    assign im_row = '0;
    assign im_data = '0;
    assign sc_we = '0;
    assign sc_row = '0;
    assign sc_data = '0;
    assign ic_gnt = '0;
    assign ic_rv = '0;
    assign ic_data = '0;
    assign mem_frontend_perf = '0;
    assign dma_b_gnt = '0;
    assign dma_b_rvalid = '0;
    assign dma_b_rdata = '0;
    assign mxu_b_gnt = '0;
    assign mxu_b_rvalid = '0;
    assign mxu_b_rdata = '0;
    assign mxu_a_gnt = '0;
    assign mxu_a_rvalid = '0;
    assign mxu_a_rdata = '0;
    assign sw_rdy = '0;
    assign sw_wr_idle = '0;
    assign pf_credit = '0;
    assign pf_grant = '0;
    assign pf_return_tag = '0;
    assign n_cvalid = '0;
    assign n_cwe = '0;
    assign n_caddr = '0;
    assign n_wvalid = '0;
    assign n_wdata = '0;
    assign n_wmask = '0;
    assign loading = '0;
    assign rd_idle = '0;
    assign wr_idle = '0;
    assign frontend_idle = '0;
    assign frontend_error = hsa_types_pkg::ERR_NONE;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_mem_frontend_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_mem_frontend_base");
  end else begin : g_experiment
    $error("HSA_MISSING_mem_frontend_experiment");
  end
endmodule
`default_nettype wire
