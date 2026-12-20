// Dedicated Shell bringup ONLY: not hsa_core, no IMEM or model execution.
`ifdef SYNTHESIS
`default_nettype wire
`else
`default_nettype none
`endif
module hsa_shell_bringup_top (
  (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK", X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF S_AXIL:M_HP0:M_HP1, ASSOCIATED_RESET aresetn, FREQ_HZ 99990005" *) input wire aclk,
  (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST", X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *) input wire aresetn,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL ARVALID", X_INTERFACE_PARAMETER = "XIL_INTERFACENAME S_AXIL, PROTOCOL AXI4LITE, DATA_WIDTH 32, ADDR_WIDTH 12" *) input wire  s_axil_arvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL ARADDR" *) input wire [12-1:0] s_axil_araddr,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL ARPROT" *) input wire [3-1:0] s_axil_arprot,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL ARREADY" *) output wire  s_axil_arready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL AWVALID" *) input wire  s_axil_awvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL AWADDR" *) input wire [12-1:0] s_axil_awaddr,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL AWPROT" *) input wire [3-1:0] s_axil_awprot,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL AWREADY" *) output wire  s_axil_awready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL WVALID" *) input wire  s_axil_wvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL WDATA" *) input wire [32-1:0] s_axil_wdata,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL WSTRB" *) input wire [32/8-1:0] s_axil_wstrb,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL BREADY" *) input wire  s_axil_bready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL RREADY" *) input wire  s_axil_rready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL WREADY" *) output wire  s_axil_wready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL BVALID" *) output wire  s_axil_bvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL BRESP" *) output wire [2-1:0] s_axil_bresp,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL RVALID" *) output wire  s_axil_rvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL RDATA" *) output wire [32-1:0] s_axil_rdata,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXIL RRESP" *) output wire [2-1:0] s_axil_rresp,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARVALID", X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_HP0, PROTOCOL AXI4, DATA_WIDTH 128, ADDR_WIDTH 40, ID_WIDTH 6, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 4" *) output wire  m_hp0_arvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARADDR" *) output wire [40-1:0] m_hp0_araddr,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARPROT" *) output wire [3-1:0] m_hp0_arprot,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARLEN" *) output wire [8-1:0] m_hp0_arlen,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARSIZE" *) output wire [3-1:0] m_hp0_arsize,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARBURST" *) output wire [2-1:0] m_hp0_arburst,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARCACHE" *) output wire [4-1:0] m_hp0_arcache,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARLOCK" *) output wire  m_hp0_arlock,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARQOS" *) output wire [4-1:0] m_hp0_arqos,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARID" *) output wire [6-1:0] m_hp0_arid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 ARREADY" *) input wire  m_hp0_arready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWVALID" *) output wire  m_hp0_awvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWADDR" *) output wire [40-1:0] m_hp0_awaddr,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWPROT" *) output wire [3-1:0] m_hp0_awprot,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWLEN" *) output wire [8-1:0] m_hp0_awlen,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWSIZE" *) output wire [3-1:0] m_hp0_awsize,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWBURST" *) output wire [2-1:0] m_hp0_awburst,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWCACHE" *) output wire [4-1:0] m_hp0_awcache,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWLOCK" *) output wire  m_hp0_awlock,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWQOS" *) output wire [4-1:0] m_hp0_awqos,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWID" *) output wire [6-1:0] m_hp0_awid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 AWREADY" *) input wire  m_hp0_awready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 WVALID" *) output wire  m_hp0_wvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 WDATA" *) output wire [128-1:0] m_hp0_wdata,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 WSTRB" *) output wire [128/8-1:0] m_hp0_wstrb,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 BREADY" *) output wire  m_hp0_bready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 RREADY" *) output wire  m_hp0_rready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 WLAST" *) output wire  m_hp0_wlast,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 WREADY" *) input wire  m_hp0_wready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 BVALID" *) input wire  m_hp0_bvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 BRESP" *) input wire [2-1:0] m_hp0_bresp,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 RVALID" *) input wire  m_hp0_rvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 RDATA" *) input wire [128-1:0] m_hp0_rdata,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 RRESP" *) input wire [2-1:0] m_hp0_rresp,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 BID" *) input wire [6-1:0] m_hp0_bid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 RID" *) input wire [6-1:0] m_hp0_rid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP0 RLAST" *) input wire  m_hp0_rlast,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARVALID", X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_HP1, PROTOCOL AXI4, DATA_WIDTH 128, ADDR_WIDTH 40, ID_WIDTH 6, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 4" *) output wire  m_hp1_arvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARADDR" *) output wire [40-1:0] m_hp1_araddr,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARPROT" *) output wire [3-1:0] m_hp1_arprot,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARLEN" *) output wire [8-1:0] m_hp1_arlen,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARSIZE" *) output wire [3-1:0] m_hp1_arsize,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARBURST" *) output wire [2-1:0] m_hp1_arburst,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARCACHE" *) output wire [4-1:0] m_hp1_arcache,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARLOCK" *) output wire  m_hp1_arlock,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARQOS" *) output wire [4-1:0] m_hp1_arqos,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARID" *) output wire [6-1:0] m_hp1_arid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 ARREADY" *) input wire  m_hp1_arready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWVALID" *) output wire  m_hp1_awvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWADDR" *) output wire [40-1:0] m_hp1_awaddr,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWPROT" *) output wire [3-1:0] m_hp1_awprot,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWLEN" *) output wire [8-1:0] m_hp1_awlen,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWSIZE" *) output wire [3-1:0] m_hp1_awsize,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWBURST" *) output wire [2-1:0] m_hp1_awburst,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWCACHE" *) output wire [4-1:0] m_hp1_awcache,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWLOCK" *) output wire  m_hp1_awlock,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWQOS" *) output wire [4-1:0] m_hp1_awqos,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWID" *) output wire [6-1:0] m_hp1_awid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 AWREADY" *) input wire  m_hp1_awready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 WVALID" *) output wire  m_hp1_wvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 WDATA" *) output wire [128-1:0] m_hp1_wdata,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 WSTRB" *) output wire [128/8-1:0] m_hp1_wstrb,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 BREADY" *) output wire  m_hp1_bready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 RREADY" *) output wire  m_hp1_rready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 WLAST" *) output wire  m_hp1_wlast,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 WREADY" *) input wire  m_hp1_wready,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 BVALID" *) input wire  m_hp1_bvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 BRESP" *) input wire [2-1:0] m_hp1_bresp,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 RVALID" *) input wire  m_hp1_rvalid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 RDATA" *) input wire [128-1:0] m_hp1_rdata,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 RRESP" *) input wire [2-1:0] m_hp1_rresp,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 BID" *) input wire [6-1:0] m_hp1_bid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 RID" *) input wire [6-1:0] m_hp1_rid,
  (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_HP1 RLAST" *) input wire  m_hp1_rlast
);
  import hsa_types_pkg::*;
  wire rst = !aresetn;
  logic run, stop_req, clear_req, load_req, ic_inv;
  logic [255:0] rinit;
  logic [31:0] prog_addr, prog_n, ic_base, ic_n;
  logic [1:0] n_cvalid, n_cwe, n_wvalid, n_cready, n_wready, n_rvalid, n_err;
  logic [49:0] n_caddr;
  logic [1023:0] n_wdata, n_rdata;
  logic [127:0] n_wmask;
  logic [31:0] n_wdone;
  logic halted;
  error_t tester_error;
  perf_t seq_perf, dma_perf;
  logic [63:0] busy_cycles, stall_cycles, completed_runs, completed_rows;
  logic [31:0] line_count;
  typedef enum logic [2:0] {IDLE, FETCH, READ_WAIT, STORE, WRITE_WAIT} state_t;
  state_t state;
  logic channel;
  logic [1:0] channels;
  logic [24:0] source_row, dest_row;
  logic [31:0] rows, row_index;
  logic [1:0] mask_mode;
  logic [511:0] transformed;
  logic command_sent, data_sent;
  logic [15:0] expected_wdone;
  wire idle = state == IDLE;
  wire [31:0] arg0 = rinit[0*32 +:32], arg1 = rinit[1*32 +:32];
  wire [31:0] arg2 = rinit[2*32 +:32], arg3 = rinit[3*32 +:32], arg4 = rinit[4*32 +:32];
  wire [32:0] source_end = {1'b0,arg0}+{1'b0,arg3};
  wire [32:0] dest_end = {1'b0,arg1}+{1'b0,arg3};
  wire args_ok = arg2 >= 1 && arg2 <= 3 && arg3 >= 1 && arg3 <= 256 && arg4 <= 2 &&
                 source_end <= 33'd8388608 && dest_end <= 33'd8388608 &&
                 ({1'b0,arg1} >= source_end || {1'b0,arg0} >= dest_end) && rinit[255:160] == 0;
  // LOAD is a Shell handshake only: this tester has no instruction memory.
  /* verilator lint_off UNUSEDSIGNAL */
  wire unused_loader = ^{load_req,ic_inv,prog_addr,prog_n,ic_base,ic_n};
  /* verilator lint_on UNUSEDSIGNAL */
  assign seq_perf = '{valid:1'b1,busy_cycles:busy_cycles,stall_cycles:64'd0,commits:completed_runs};
  assign dma_perf = '{valid:1'b1,busy_cycles:busy_cycles,stall_cycles:stall_cycles,commits:completed_rows};
  always_comb begin
    n_cvalid=0; n_cwe=0; n_caddr=0; n_wvalid=0; n_wdata=0; n_wmask=0;
    if (!stop_req && tester_error == ERR_NONE) begin
      if (state == FETCH) begin
        n_cvalid[channel]=1;
        n_caddr[channel*25 +:25]=source_row+25'(row_index);
      end
      if (state == STORE) begin
        n_cvalid[channel]=!command_sent;
        n_cwe[channel]=1;
        n_caddr[channel*25 +:25]=dest_row+25'(row_index);
        n_wvalid[channel]=!data_sent;
        n_wdata[channel*512 +:512]=transformed;
        case(mask_mode)
          0: n_wmask[channel*64 +:64]=64'hffffffffffffffff;
          1: n_wmask[channel*64 +:64]=64'h5555555555555555;
          default: n_wmask[channel*64 +:64]=64'haaaaaaaaaaaaaaaa;
        endcase
      end
    end
  end
  always_ff @(posedge aclk) begin
    if (rst) begin
      state<=IDLE; halted<=1; tester_error<=ERR_NONE;
      channel<=0; channels<=0; source_row<=0; dest_row<=0; rows<=0; row_index<=0; mask_mode<=0;
      transformed<=0; command_sent<=0; data_sent<=0; expected_wdone<=0;
      busy_cycles<=0; stall_cycles<=0; completed_runs<=0; completed_rows<=0; line_count<=0;
    end else begin
      if (clear_req) begin
        busy_cycles<=0; stall_cycles<=0; completed_runs<=0; completed_rows<=0; line_count<=0;
      end
      if (!idle) begin
        busy_cycles<=busy_cycles+1'b1;
        if ((state==FETCH && !n_cready[channel]) || state==READ_WAIT || state==WRITE_WAIT ||
            (state==STORE && ((!command_sent && !n_cready[channel]) || (!data_sent && !n_wready[channel]))))
          stall_cycles<=stall_cycles+1'b1;
      end
      if (stop_req) begin state<=IDLE; halted<=1; end
      else if (run && idle) begin
        if (!args_ok) begin tester_error<=ERR_RANGE; halted<=1; end
        else begin
          channels<=arg2[1:0]; channel<=!arg2[0]; source_row<=arg0[24:0]; dest_row<=arg1[24:0];
          rows<=arg3; row_index<=0; mask_mode<=arg4[1:0]; state<=FETCH; halted<=0;
        end
      end else case(state)
        IDLE: ;
        FETCH: if (n_cvalid[channel] && n_cready[channel]) state<=READ_WAIT;
        READ_WAIT: if (n_rvalid[channel]) begin
          for (int b=0;b<64;b++)
            transformed[b*8 +:8]<=n_rdata[channel*512+b*8 +:8] ^ 8'ha5 ^ {7'd0,channel} ^ row_index[7:0] ^ 8'(b);
          command_sent<=0; data_sent<=0;
          expected_wdone<=n_wdone[channel*16 +:16]+16'd1;
          state<=STORE;
        end
        STORE: begin
          if (n_cvalid[channel] && n_cready[channel]) command_sent<=1;
          if (n_wvalid[channel] && n_wready[channel]) data_sent<=1;
          if ((command_sent || n_cready[channel]) && (data_sent || n_wready[channel])) state<=WRITE_WAIT;
        end
        WRITE_WAIT: if (n_wdone[channel*16 +:16]==expected_wdone) begin
          completed_rows<=completed_rows+1'b1; line_count<=line_count+1'b1;
          if (row_index+1 < rows) begin row_index<=row_index+1'b1; state<=FETCH; end
          else if (!channel && channels[1]) begin channel<=1; row_index<=0; state<=FETCH; end
          else begin state<=IDLE; halted<=1; completed_runs<=completed_runs+1'b1; end
        end
        default: begin state<=IDLE; halted<=1; tester_error<=ERR_PROTOCOL; end
      endcase
    end
  end
  hsa_zcu102_shell #(.PROFILE(0),.HSA_SCAFFOLD(0),.VARIANT(1),.COMMON_CLOCK(1)) shell (
    .clk(aclk),.rst(rst),.ctrl_clk(aclk),.hp_clk(aclk),.ctrl_rst_n(aresetn),.hp_rst_n(aresetn),
    .run(run),.stop_req(stop_req),.clear_req(clear_req),.rinit(rinit),
    .ic_inv(ic_inv),.ic_base(ic_base),.ic_n(ic_n),.halted(halted),.seq_error(tester_error),.icount(line_count),
    .chain_req(1'b0),.chain_addr(32'd0),.chain_n(32'd0),.ic_busy(1'b0),
    .seq_perf(seq_perf),.dma_perf(dma_perf),.mxu_perf('0),.quant_perf('0),.vpu_perf('0),
    .tmem_perf('0),.actram_perf('0),.mem_frontend_perf('0),
    .n_cvalid(n_cvalid),.n_cwe(n_cwe),.n_caddr(n_caddr),.n_wvalid(n_wvalid),.n_wdata(n_wdata),.n_wmask(n_wmask),
    .n_cready(n_cready),.n_wready(n_wready),.n_rvalid(n_rvalid),.n_rdata(n_rdata),.n_wdone(n_wdone),.n_err(n_err),
    .load_req(load_req),.prog_addr(prog_addr),.prog_n(prog_n),.loading(1'b0),
    .rd_idle(idle),.wr_idle(idle),.frontend_idle(idle),.frontend_error(ERR_NONE),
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
endmodule
`default_nettype wire
