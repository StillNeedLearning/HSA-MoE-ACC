`include "hsa_defines.svh"
`default_nettype none
// HSA top | 板级顶层连接 | structural wiring / 仅结构
// Spec: 架构 v2 §4、§8
// Reference: third_party/opentpu/rtl/shell/otpu_board.sv
// Neighbors: ext. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_top import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1,
  parameter int ISSUE_MODE = C.ISSUE_MODE
) (
  input  logic clk,
  input  logic rst,
  input  logic clk_f,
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

  localparam config_t EFFECTIVE = with_issue(C, ISSUE_MODE);

  logic run;
  logic stop_req;
  logic clear_req;
  logic [8*32-1:0] rinit;
  logic ic_inv;
  logic [32-1:0] ic_base;
  logic [32-1:0] ic_n;
  logic halted;
  hsa_types_pkg::error_t seq_error;
  logic [32-1:0] icount;
  logic chain_req;
  logic [C.AW-1:0] chain_addr;
  logic [32-1:0] chain_n;
  logic ic_busy;
  hsa_types_pkg::perf_t seq_perf;
  hsa_types_pkg::perf_t dma_perf;
  hsa_types_pkg::perf_t mxu_perf;
  hsa_types_pkg::perf_t quant_perf;
  hsa_types_pkg::perf_t vpu_perf;
  hsa_types_pkg::perf_t tmem_perf;
  hsa_types_pkg::perf_t actram_perf;
  hsa_types_pkg::perf_t mem_frontend_perf;
  logic [C.NCH-1:0] n_cvalid;
  logic [C.NCH-1:0] n_cwe;
  logic [25*C.NCH-1:0] n_caddr;
  logic [C.NCH-1:0] n_wvalid;
  logic [C.NCH*C.CB*8-1:0] n_wdata;
  logic [C.NCH*C.CB-1:0] n_wmask;
  logic [C.NCH-1:0] n_cready;
  logic [C.NCH-1:0] n_wready;
  logic [C.NCH-1:0] n_rvalid;
  logic [C.NCH*C.CB*8-1:0] n_rdata;
  logic [16*C.NCH-1:0] n_wdone;
  logic [C.NCH-1:0] n_err;
  logic load_req;
  logic [32-1:0] prog_addr;
  logic [32-1:0] prog_n;
  logic loading;
  logic rd_idle;
  logic wr_idle;
  logic frontend_idle;
  hsa_types_pkg::error_t frontend_error;

  hsa_zcu102_shell #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_shell (
    .clk(clk),
    .rst(rst),
    .run(run),
    .stop_req(stop_req),
    .clear_req(clear_req),
    .rinit(rinit),
    .ic_inv(ic_inv),
    .ic_base(ic_base),
    .ic_n(ic_n),
    .halted(halted),
    .seq_error(seq_error),
    .icount(icount),
    .chain_req(chain_req),
    .chain_addr(chain_addr),
    .chain_n(chain_n),
    .ic_busy(ic_busy),
    .seq_perf(seq_perf),
    .dma_perf(dma_perf),
    .mxu_perf(mxu_perf),
    .quant_perf(quant_perf),
    .vpu_perf(vpu_perf),
    .tmem_perf(tmem_perf),
    .actram_perf(actram_perf),
    .mem_frontend_perf(mem_frontend_perf),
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
    .frontend_error(frontend_error),
    .ctrl_clk(ctrl_clk),
    .ctrl_rst_n(ctrl_rst_n),
    .hp_clk(hp_clk),
    .hp_rst_n(hp_rst_n),
    .s_axil_arvalid(s_axil_arvalid),
    .s_axil_araddr(s_axil_araddr),
    .s_axil_arprot(s_axil_arprot),
    .s_axil_arready(s_axil_arready),
    .s_axil_awvalid(s_axil_awvalid),
    .s_axil_awaddr(s_axil_awaddr),
    .s_axil_awprot(s_axil_awprot),
    .s_axil_awready(s_axil_awready),
    .s_axil_wvalid(s_axil_wvalid),
    .s_axil_wdata(s_axil_wdata),
    .s_axil_wstrb(s_axil_wstrb),
    .s_axil_bready(s_axil_bready),
    .s_axil_rready(s_axil_rready),
    .s_axil_wready(s_axil_wready),
    .s_axil_bvalid(s_axil_bvalid),
    .s_axil_bresp(s_axil_bresp),
    .s_axil_rvalid(s_axil_rvalid),
    .s_axil_rdata(s_axil_rdata),
    .s_axil_rresp(s_axil_rresp),
    .m_hp0_arvalid(m_hp0_arvalid),
    .m_hp0_araddr(m_hp0_araddr),
    .m_hp0_arprot(m_hp0_arprot),
    .m_hp0_arlen(m_hp0_arlen),
    .m_hp0_arsize(m_hp0_arsize),
    .m_hp0_arburst(m_hp0_arburst),
    .m_hp0_arcache(m_hp0_arcache),
    .m_hp0_arlock(m_hp0_arlock),
    .m_hp0_arqos(m_hp0_arqos),
    .m_hp0_arid(m_hp0_arid),
    .m_hp0_arready(m_hp0_arready),
    .m_hp0_awvalid(m_hp0_awvalid),
    .m_hp0_awaddr(m_hp0_awaddr),
    .m_hp0_awprot(m_hp0_awprot),
    .m_hp0_awlen(m_hp0_awlen),
    .m_hp0_awsize(m_hp0_awsize),
    .m_hp0_awburst(m_hp0_awburst),
    .m_hp0_awcache(m_hp0_awcache),
    .m_hp0_awlock(m_hp0_awlock),
    .m_hp0_awqos(m_hp0_awqos),
    .m_hp0_awid(m_hp0_awid),
    .m_hp0_awready(m_hp0_awready),
    .m_hp0_wvalid(m_hp0_wvalid),
    .m_hp0_wdata(m_hp0_wdata),
    .m_hp0_wstrb(m_hp0_wstrb),
    .m_hp0_bready(m_hp0_bready),
    .m_hp0_rready(m_hp0_rready),
    .m_hp0_wlast(m_hp0_wlast),
    .m_hp0_wready(m_hp0_wready),
    .m_hp0_bvalid(m_hp0_bvalid),
    .m_hp0_bresp(m_hp0_bresp),
    .m_hp0_rvalid(m_hp0_rvalid),
    .m_hp0_rdata(m_hp0_rdata),
    .m_hp0_rresp(m_hp0_rresp),
    .m_hp0_bid(m_hp0_bid),
    .m_hp0_rid(m_hp0_rid),
    .m_hp0_rlast(m_hp0_rlast),
    .m_hp1_arvalid(m_hp1_arvalid),
    .m_hp1_araddr(m_hp1_araddr),
    .m_hp1_arprot(m_hp1_arprot),
    .m_hp1_arlen(m_hp1_arlen),
    .m_hp1_arsize(m_hp1_arsize),
    .m_hp1_arburst(m_hp1_arburst),
    .m_hp1_arcache(m_hp1_arcache),
    .m_hp1_arlock(m_hp1_arlock),
    .m_hp1_arqos(m_hp1_arqos),
    .m_hp1_arid(m_hp1_arid),
    .m_hp1_arready(m_hp1_arready),
    .m_hp1_awvalid(m_hp1_awvalid),
    .m_hp1_awaddr(m_hp1_awaddr),
    .m_hp1_awprot(m_hp1_awprot),
    .m_hp1_awlen(m_hp1_awlen),
    .m_hp1_awsize(m_hp1_awsize),
    .m_hp1_awburst(m_hp1_awburst),
    .m_hp1_awcache(m_hp1_awcache),
    .m_hp1_awlock(m_hp1_awlock),
    .m_hp1_awqos(m_hp1_awqos),
    .m_hp1_awid(m_hp1_awid),
    .m_hp1_awready(m_hp1_awready),
    .m_hp1_wvalid(m_hp1_wvalid),
    .m_hp1_wdata(m_hp1_wdata),
    .m_hp1_wstrb(m_hp1_wstrb),
    .m_hp1_bready(m_hp1_bready),
    .m_hp1_rready(m_hp1_rready),
    .m_hp1_wlast(m_hp1_wlast),
    .m_hp1_wready(m_hp1_wready),
    .m_hp1_bvalid(m_hp1_bvalid),
    .m_hp1_bresp(m_hp1_bresp),
    .m_hp1_rvalid(m_hp1_rvalid),
    .m_hp1_rdata(m_hp1_rdata),
    .m_hp1_rresp(m_hp1_rresp),
    .m_hp1_bid(m_hp1_bid),
    .m_hp1_rid(m_hp1_rid),
    .m_hp1_rlast(m_hp1_rlast)
  );

  hsa_core #(
    .PROFILE(PROFILE),
    .C(EFFECTIVE),
    .HSA_SCAFFOLD(HSA_SCAFFOLD)
  ) u_core (
    .clk(clk),
    .rst(rst),
    .clk_f(clk_f),
    .run(run),
    .stop_req(stop_req),
    .clear_req(clear_req),
    .rinit(rinit),
    .ic_inv(ic_inv),
    .ic_base(ic_base),
    .ic_n(ic_n),
    .halted(halted),
    .seq_error(seq_error),
    .icount(icount),
    .chain_req(chain_req),
    .chain_addr(chain_addr),
    .chain_n(chain_n),
    .ic_busy(ic_busy),
    .seq_perf(seq_perf),
    .dma_perf(dma_perf),
    .mxu_perf(mxu_perf),
    .quant_perf(quant_perf),
    .vpu_perf(vpu_perf),
    .tmem_perf(tmem_perf),
    .actram_perf(actram_perf),
    .mem_frontend_perf(mem_frontend_perf),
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
endmodule
`default_nettype wire
