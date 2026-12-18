`include "hsa_defines.svh"
`default_nettype none
// HSA zcu102_shell | PS 对接、CDC 及地址转换 | scaffold / 不接收事务
// Spec: 架构 v2 §4、§8
// Reference: third_party/opentpu/rtl/shell/otpu_board.sv
// Neighbors: seq, dma, mxu, quant, vpu, tmem, actram, mem_frontend, ext. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_zcu102_shell import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  logic clk,
  input  logic rst,
  // ARG0 在低位，RUN 前稳定
  // FRZ-008: 清旧事务、核验映像后单拍 RUN；停止后排空，禁止旧响应跨轮。
  output logic run,
  output logic stop_req,
  output logic clear_req,
  output logic [8*32-1:0] rinit,
  output logic ic_inv,
  output logic [32-1:0] ic_base,
  output logic [32-1:0] ic_n,
  // 核状态与 CHAIN，halted 不表示写排空
  input  logic halted,
  input  hsa_types_pkg::error_t seq_error,
  input  logic [32-1:0] icount,
  input  logic chain_req,
  input  logic [C.AW-1:0] chain_addr,
  input  logic [32-1:0] chain_n,
  input  logic ic_busy,
  // 核域性能快照，空壳 valid=0
  input  hsa_types_pkg::perf_t seq_perf,
  input  hsa_types_pkg::perf_t dma_perf,
  input  hsa_types_pkg::perf_t mxu_perf,
  input  hsa_types_pkg::perf_t quant_perf,
  input  hsa_types_pkg::perf_t vpu_perf,
  input  hsa_types_pkg::perf_t tmem_perf,
  input  hsa_types_pkg::perf_t actram_perf,
  input  hsa_types_pkg::perf_t mem_frontend_perf,
  // 原生口：命令与写数据独立，25 位行号，逐字节写掩码
  input  logic [C.NCH-1:0] n_cvalid,
  input  logic [C.NCH-1:0] n_cwe,
  input  logic [25*C.NCH-1:0] n_caddr,
  input  logic [C.NCH-1:0] n_wvalid,
  input  logic [C.NCH*C.CB*8-1:0] n_wdata,
  input  logic [C.NCH*C.CB-1:0] n_wmask,
  // 按通道顺序返回无 ready，写完按通道计数
  output logic [C.NCH-1:0] n_cready,
  output logic [C.NCH-1:0] n_wready,
  output logic [C.NCH-1:0] n_rvalid,
  output logic [C.NCH*C.CB*8-1:0] n_rdata,
  output logic [16*C.NCH-1:0] n_wdone,
  output logic [C.NCH-1:0] n_err,
  // LOAD 地址为逻辑字节，长度为指令条数
  output logic load_req,
  output logic [32-1:0] prog_addr,
  output logic [32-1:0] prog_n,
  // 核内装载、读写排空分开报告
  input  logic loading,
  input  logic rd_idle,
  input  logic wr_idle,
  // 所有来源停止发出且无待合并写
  input  logic frontend_idle,
  input  hsa_types_pkg::error_t frontend_error,
  // PS 控制与 HP 域，CDC 属 Shell
  input  logic ctrl_clk,
  input  logic ctrl_rst_n,
  input  logic hp_clk,
  input  logic hp_rst_n,
  // AXI 地址，字节单位
  input  logic s_axil_arvalid,
  input  logic [12-1:0] s_axil_araddr,
  input  logic [3-1:0] s_axil_arprot,
  // 地址接收
  output logic s_axil_arready,
  // AXI 地址，字节单位
  input  logic s_axil_awvalid,
  input  logic [12-1:0] s_axil_awaddr,
  input  logic [3-1:0] s_axil_awprot,
  // 地址接收
  output logic s_axil_awready,
  // AXI 写数据与响应接收
  input  logic s_axil_wvalid,
  input  logic [32-1:0] s_axil_wdata,
  input  logic [32/8-1:0] s_axil_wstrb,
  input  logic s_axil_bready,
  input  logic s_axil_rready,
  // AXI 写响应与读数据
  output logic s_axil_wready,
  output logic s_axil_bvalid,
  output logic [2-1:0] s_axil_bresp,
  output logic s_axil_rvalid,
  output logic [32-1:0] s_axil_rdata,
  output logic [2-1:0] s_axil_rresp,
  // AXI 地址，字节单位
  output logic m_hp0_arvalid,
  output logic [C.AXI_AW-1:0] m_hp0_araddr,
  output logic [3-1:0] m_hp0_arprot,
  output logic [8-1:0] m_hp0_arlen,
  output logic [3-1:0] m_hp0_arsize,
  output logic [2-1:0] m_hp0_arburst,
  output logic [4-1:0] m_hp0_arcache,
  output logic m_hp0_arlock,
  output logic [4-1:0] m_hp0_arqos,
  output logic [6-1:0] m_hp0_arid,
  // 地址接收
  input  logic m_hp0_arready,
  // AXI 地址，字节单位
  output logic m_hp0_awvalid,
  output logic [C.AXI_AW-1:0] m_hp0_awaddr,
  output logic [3-1:0] m_hp0_awprot,
  output logic [8-1:0] m_hp0_awlen,
  output logic [3-1:0] m_hp0_awsize,
  output logic [2-1:0] m_hp0_awburst,
  output logic [4-1:0] m_hp0_awcache,
  output logic m_hp0_awlock,
  output logic [4-1:0] m_hp0_awqos,
  output logic [6-1:0] m_hp0_awid,
  // 地址接收
  input  logic m_hp0_awready,
  // AXI 写数据与响应接收
  output logic m_hp0_wvalid,
  output logic [C.HP_BITS-1:0] m_hp0_wdata,
  output logic [C.HP_BITS/8-1:0] m_hp0_wstrb,
  output logic m_hp0_bready,
  output logic m_hp0_rready,
  output logic m_hp0_wlast,
  // AXI 写响应与读数据
  input  logic m_hp0_wready,
  input  logic m_hp0_bvalid,
  input  logic [2-1:0] m_hp0_bresp,
  input  logic m_hp0_rvalid,
  input  logic [C.HP_BITS-1:0] m_hp0_rdata,
  input  logic [2-1:0] m_hp0_rresp,
  input  logic [6-1:0] m_hp0_bid,
  input  logic [6-1:0] m_hp0_rid,
  input  logic m_hp0_rlast,
  // AXI 地址，字节单位
  output logic m_hp1_arvalid,
  output logic [C.AXI_AW-1:0] m_hp1_araddr,
  output logic [3-1:0] m_hp1_arprot,
  output logic [8-1:0] m_hp1_arlen,
  output logic [3-1:0] m_hp1_arsize,
  output logic [2-1:0] m_hp1_arburst,
  output logic [4-1:0] m_hp1_arcache,
  output logic m_hp1_arlock,
  output logic [4-1:0] m_hp1_arqos,
  output logic [6-1:0] m_hp1_arid,
  // 地址接收
  input  logic m_hp1_arready,
  // AXI 地址，字节单位
  output logic m_hp1_awvalid,
  output logic [C.AXI_AW-1:0] m_hp1_awaddr,
  output logic [3-1:0] m_hp1_awprot,
  output logic [8-1:0] m_hp1_awlen,
  output logic [3-1:0] m_hp1_awsize,
  output logic [2-1:0] m_hp1_awburst,
  output logic [4-1:0] m_hp1_awcache,
  output logic m_hp1_awlock,
  output logic [4-1:0] m_hp1_awqos,
  output logic [6-1:0] m_hp1_awid,
  // 地址接收
  input  logic m_hp1_awready,
  // AXI 写数据与响应接收
  output logic m_hp1_wvalid,
  output logic [C.HP_BITS-1:0] m_hp1_wdata,
  output logic [C.HP_BITS/8-1:0] m_hp1_wstrb,
  output logic m_hp1_bready,
  output logic m_hp1_rready,
  output logic m_hp1_wlast,
  // AXI 写响应与读数据
  input  logic m_hp1_wready,
  input  logic m_hp1_bvalid,
  input  logic [2-1:0] m_hp1_bresp,
  input  logic m_hp1_rvalid,
  input  logic [C.HP_BITS-1:0] m_hp1_rdata,
  input  logic [2-1:0] m_hp1_rresp,
  input  logic [6-1:0] m_hp1_bid,
  input  logic [6-1:0] m_hp1_rid,
  input  logic m_hp1_rlast
);

  localparam int VARIANT = 0;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-SHELL): PS 对接、CDC 及地址转换。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign run = '0;
    assign stop_req = '0;
    assign clear_req = '0;
    assign rinit = '0;
    assign ic_inv = '0;
    assign ic_base = '0;
    assign ic_n = '0;
    assign n_cready = '0;
    assign n_wready = '0;
    assign n_rvalid = '0;
    assign n_rdata = '0;
    assign n_wdone = '0;
    assign n_err = '0; // 每通道一个错误位
    assign load_req = '0;
    assign prog_addr = '0;
    assign prog_n = '0;
    assign s_axil_arready = '0;
    assign s_axil_awready = '0;
    assign s_axil_wready = '0;
    assign s_axil_bvalid = '0;
    assign s_axil_bresp = '0;
    assign s_axil_rvalid = '0;
    assign s_axil_rdata = '0;
    assign s_axil_rresp = '0;
    assign m_hp0_arvalid = '0;
    assign m_hp0_araddr = '0;
    assign m_hp0_arprot = '0;
    assign m_hp0_arlen = '0;
    assign m_hp0_arsize = '0;
    assign m_hp0_arburst = '0;
    assign m_hp0_arcache = '0;
    assign m_hp0_arlock = '0;
    assign m_hp0_arqos = '0;
    assign m_hp0_arid = '0;
    assign m_hp0_awvalid = '0;
    assign m_hp0_awaddr = '0;
    assign m_hp0_awprot = '0;
    assign m_hp0_awlen = '0;
    assign m_hp0_awsize = '0;
    assign m_hp0_awburst = '0;
    assign m_hp0_awcache = '0;
    assign m_hp0_awlock = '0;
    assign m_hp0_awqos = '0;
    assign m_hp0_awid = '0;
    assign m_hp0_wvalid = '0;
    assign m_hp0_wdata = '0;
    assign m_hp0_wstrb = '0;
    assign m_hp0_bready = '0;
    assign m_hp0_rready = '0;
    assign m_hp0_wlast = '0;
    assign m_hp1_arvalid = '0;
    assign m_hp1_araddr = '0;
    assign m_hp1_arprot = '0;
    assign m_hp1_arlen = '0;
    assign m_hp1_arsize = '0;
    assign m_hp1_arburst = '0;
    assign m_hp1_arcache = '0;
    assign m_hp1_arlock = '0;
    assign m_hp1_arqos = '0;
    assign m_hp1_arid = '0;
    assign m_hp1_awvalid = '0;
    assign m_hp1_awaddr = '0;
    assign m_hp1_awprot = '0;
    assign m_hp1_awlen = '0;
    assign m_hp1_awsize = '0;
    assign m_hp1_awburst = '0;
    assign m_hp1_awcache = '0;
    assign m_hp1_awlock = '0;
    assign m_hp1_awqos = '0;
    assign m_hp1_awid = '0;
    assign m_hp1_wvalid = '0;
    assign m_hp1_wdata = '0;
    assign m_hp1_wstrb = '0;
    assign m_hp1_bready = '0;
    assign m_hp1_rready = '0;
    assign m_hp1_wlast = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_zcu102_shell_reference");
  end else if (VARIANT == 1) begin : g_base
    $error("HSA_MISSING_zcu102_shell_base");
  end else begin : g_experiment
    $error("HSA_MISSING_zcu102_shell_experiment");
  end
endmodule
`default_nettype wire
