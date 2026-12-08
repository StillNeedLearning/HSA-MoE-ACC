// Step 8.3b-1. Complete upstream otpu_board + two conservative native->AXI bridges.
// Two virtual 512 MiB channels in PS DDR at 0x20000000 and 0x40000000.
// This entire 1 GiB aperture MUST be reserved from Linux before any later RUN/LOAD.
// No host/PCIe core: AXI-Lite control is PS HPM0; both AXI masters share PS HP0.
// Noncoherent: a later host driver must manage DMA/cache visibility and DDR ownership.
// Calibration is a PS-boot initialization precondition, not a PL DDR PHY measurement.
module zcu102_slice_axi(
input wire aclk,
input wire aresetn,
input wire [11:0] s_axi_awaddr,
input wire s_axi_awvalid,
output wire s_axi_awready,
input wire [31:0] s_axi_wdata,
input wire [3:0] s_axi_wstrb,
input wire s_axi_wvalid,
output wire s_axi_wready,
output wire [1:0] s_axi_bresp,
output wire s_axi_bvalid,
input wire s_axi_bready,
input wire [11:0] s_axi_araddr,
input wire s_axi_arvalid,
output wire s_axi_arready,
output wire [31:0] s_axi_rdata,
output wire [1:0] s_axi_rresp,
output wire s_axi_rvalid,
input wire s_axi_rready,
output wire [39:0] m0_axi_awaddr,
output wire [7:0] m0_axi_awlen,
output wire [2:0] m0_axi_awsize,
output wire [1:0] m0_axi_awburst,
output wire m0_axi_awlock,
output wire [3:0] m0_axi_awcache,
output wire [2:0] m0_axi_awprot,
output wire m0_axi_awvalid,
input wire m0_axi_awready,
output wire [511:0] m0_axi_wdata,
output wire [63:0] m0_axi_wstrb,
output wire m0_axi_wlast,
output wire m0_axi_wvalid,
input wire m0_axi_wready,
input wire [1:0] m0_axi_bresp,
input wire m0_axi_bvalid,
output wire m0_axi_bready,
output wire [39:0] m0_axi_araddr,
output wire [7:0] m0_axi_arlen,
output wire [2:0] m0_axi_arsize,
output wire [1:0] m0_axi_arburst,
output wire m0_axi_arlock,
output wire [3:0] m0_axi_arcache,
output wire [2:0] m0_axi_arprot,
output wire m0_axi_arvalid,
input wire m0_axi_arready,
input wire [511:0] m0_axi_rdata,
input wire [1:0] m0_axi_rresp,
input wire m0_axi_rlast,
input wire m0_axi_rvalid,
output wire m0_axi_rready,
output wire [39:0] m1_axi_awaddr,
output wire [7:0] m1_axi_awlen,
output wire [2:0] m1_axi_awsize,
output wire [1:0] m1_axi_awburst,
output wire m1_axi_awlock,
output wire [3:0] m1_axi_awcache,
output wire [2:0] m1_axi_awprot,
output wire m1_axi_awvalid,
input wire m1_axi_awready,
output wire [511:0] m1_axi_wdata,
output wire [63:0] m1_axi_wstrb,
output wire m1_axi_wlast,
output wire m1_axi_wvalid,
input wire m1_axi_wready,
input wire [1:0] m1_axi_bresp,
input wire m1_axi_bvalid,
output wire m1_axi_bready,
output wire [39:0] m1_axi_araddr,
output wire [7:0] m1_axi_arlen,
output wire [2:0] m1_axi_arsize,
output wire [1:0] m1_axi_arburst,
output wire m1_axi_arlock,
output wire [3:0] m1_axi_arcache,
output wire [2:0] m1_axi_arprot,
output wire m1_axi_arvalid,
input wire m1_axi_arready,
input wire [511:0] m1_axi_rdata,
input wire [1:0] m1_axi_rresp,
input wire m1_axi_rlast,
input wire m1_axi_rvalid,
output wire m1_axi_rready
);
wire rst = !aresetn;
wire [1:0] n_cvalid, n_cready, n_cwe, n_wvalid, n_wready, n_rvalid, n_err;
wire [1:0][22:0] n_caddr;
wire [1:0][511:0] n_wdata, n_rdata;
wire [1:0][63:0] n_wmask;
wire [1:0][15:0] n_wdone;
wire [1:0] bridge_idle;
wire [31:0] ctl_rdata;
reg bridge_status_read;
reg [31:0] bridge_status;
// Board-local extension, original upstream register map remains untouched.
// 0x3f0: magic M2, error bits 9:8, fully drained bits 1:0.
always @(posedge aclk) begin
 if(rst) begin bridge_status_read<=0; bridge_status<=0; end
 else if(s_axi_arvalid && s_axi_arready) begin
  bridge_status_read <= s_axi_araddr==12'h3f0;
  bridge_status <= 32'h4d320000 | {22'd0,n_err,6'd0,bridge_idle};
 end
end
assign s_axi_rdata = bridge_status_read ? bridge_status : ctl_rdata;
otpu_board #(
`include "board_params.vh"
) u_board (
 .clk(aclk), .clk_f(aclk), .rst(rst), .ctl_mrst(rst),
 .calib(2'b11), .ded(2'b00), .temp(12'd0), .i2c_pin(5'b11111),
 .x2_s_tready(2'b00), .x2_m_tdata(512'd0), .x2_m_tvalid(2'b00),
 .x2_m_tlast(2'b00), .x2_m_thdr(2'b00), .x2_up(2'b00), .x2_rx_err(2'b00),
 .x2_abort_in(2'b00), .x2_c_rd(32'd0),
 .n_cvalid(n_cvalid), .n_cready(n_cready), .n_cwe(n_cwe), .n_caddr(n_caddr),
 .n_wvalid(n_wvalid), .n_wready(n_wready), .n_wdata(n_wdata), .n_wmask(n_wmask),
 .n_rvalid(n_rvalid), .n_rdata(n_rdata), .n_wdone(n_wdone), .n_wfree(12'd0), .n_err(n_err),
 .p_clk(aclk), .p_we(2'b00), .p_q(4'd0), .p_slot(70'd0), .p_d(2048'd0), .p_cntg(18'd0),
 .s_ctl_awaddr(s_axi_awaddr),
 .s_ctl_awvalid(s_axi_awvalid),
 .s_ctl_awready(s_axi_awready),
 .s_ctl_wdata(s_axi_wdata),
 .s_ctl_wstrb(s_axi_wstrb),
 .s_ctl_wvalid(s_axi_wvalid),
 .s_ctl_wready(s_axi_wready),
 .s_ctl_bresp(s_axi_bresp),
 .s_ctl_bvalid(s_axi_bvalid),
 .s_ctl_bready(s_axi_bready),
 .s_ctl_araddr(s_axi_araddr),
 .s_ctl_arvalid(s_axi_arvalid),
 .s_ctl_arready(s_axi_arready),
 .s_ctl_rdata(ctl_rdata),
 .s_ctl_rresp(s_axi_rresp),
 .s_ctl_rvalid(s_axi_rvalid),
 .s_ctl_rready(s_axi_rready)
);
zcu102_native_axi #(.BASE(40'h0020000000)) u_channel0(
 .clk(aclk), .rst(rst),
 .n_cvalid(n_cvalid[0]),
 .n_cready(n_cready[0]),
 .n_cwe(n_cwe[0]),
 .n_caddr(n_caddr[0]),
 .n_wvalid(n_wvalid[0]),
 .n_wready(n_wready[0]),
 .n_wdata(n_wdata[0]),
 .n_wmask(n_wmask[0]),
 .n_rvalid(n_rvalid[0]),
 .n_rdata(n_rdata[0]),
 .n_wdone(n_wdone[0]),
 .n_err(n_err[0]),
 .n_idle(bridge_idle[0]),
 .m_axi_awaddr(m0_axi_awaddr),
 .m_axi_awlen(m0_axi_awlen),
 .m_axi_awsize(m0_axi_awsize),
 .m_axi_awburst(m0_axi_awburst),
 .m_axi_awlock(m0_axi_awlock),
 .m_axi_awcache(m0_axi_awcache),
 .m_axi_awprot(m0_axi_awprot),
 .m_axi_awvalid(m0_axi_awvalid),
 .m_axi_awready(m0_axi_awready),
 .m_axi_wdata(m0_axi_wdata),
 .m_axi_wstrb(m0_axi_wstrb),
 .m_axi_wlast(m0_axi_wlast),
 .m_axi_wvalid(m0_axi_wvalid),
 .m_axi_wready(m0_axi_wready),
 .m_axi_bresp(m0_axi_bresp),
 .m_axi_bvalid(m0_axi_bvalid),
 .m_axi_bready(m0_axi_bready),
 .m_axi_araddr(m0_axi_araddr),
 .m_axi_arlen(m0_axi_arlen),
 .m_axi_arsize(m0_axi_arsize),
 .m_axi_arburst(m0_axi_arburst),
 .m_axi_arlock(m0_axi_arlock),
 .m_axi_arcache(m0_axi_arcache),
 .m_axi_arprot(m0_axi_arprot),
 .m_axi_arvalid(m0_axi_arvalid),
 .m_axi_arready(m0_axi_arready),
 .m_axi_rdata(m0_axi_rdata),
 .m_axi_rresp(m0_axi_rresp),
 .m_axi_rlast(m0_axi_rlast),
 .m_axi_rvalid(m0_axi_rvalid),
 .m_axi_rready(m0_axi_rready)
);
zcu102_native_axi #(.BASE(40'h0040000000)) u_channel1(
 .clk(aclk), .rst(rst),
 .n_cvalid(n_cvalid[1]),
 .n_cready(n_cready[1]),
 .n_cwe(n_cwe[1]),
 .n_caddr(n_caddr[1]),
 .n_wvalid(n_wvalid[1]),
 .n_wready(n_wready[1]),
 .n_wdata(n_wdata[1]),
 .n_wmask(n_wmask[1]),
 .n_rvalid(n_rvalid[1]),
 .n_rdata(n_rdata[1]),
 .n_wdone(n_wdone[1]),
 .n_err(n_err[1]),
 .n_idle(bridge_idle[1]),
 .m_axi_awaddr(m1_axi_awaddr),
 .m_axi_awlen(m1_axi_awlen),
 .m_axi_awsize(m1_axi_awsize),
 .m_axi_awburst(m1_axi_awburst),
 .m_axi_awlock(m1_axi_awlock),
 .m_axi_awcache(m1_axi_awcache),
 .m_axi_awprot(m1_axi_awprot),
 .m_axi_awvalid(m1_axi_awvalid),
 .m_axi_awready(m1_axi_awready),
 .m_axi_wdata(m1_axi_wdata),
 .m_axi_wstrb(m1_axi_wstrb),
 .m_axi_wlast(m1_axi_wlast),
 .m_axi_wvalid(m1_axi_wvalid),
 .m_axi_wready(m1_axi_wready),
 .m_axi_bresp(m1_axi_bresp),
 .m_axi_bvalid(m1_axi_bvalid),
 .m_axi_bready(m1_axi_bready),
 .m_axi_araddr(m1_axi_araddr),
 .m_axi_arlen(m1_axi_arlen),
 .m_axi_arsize(m1_axi_arsize),
 .m_axi_arburst(m1_axi_arburst),
 .m_axi_arlock(m1_axi_arlock),
 .m_axi_arcache(m1_axi_arcache),
 .m_axi_arprot(m1_axi_arprot),
 .m_axi_arvalid(m1_axi_arvalid),
 .m_axi_arready(m1_axi_arready),
 .m_axi_rdata(m1_axi_rdata),
 .m_axi_rresp(m1_axi_rresp),
 .m_axi_rlast(m1_axi_rlast),
 .m_axi_rvalid(m1_axi_rvalid),
 .m_axi_rready(m1_axi_rready)
);
endmodule

// One native command and one data beat may handshake independently and in either order.
// Hold all AXI payloads until accepted; accept no next command before B/final R.
// n_wdone is a B-response-completed binary count, so WR_IDLE cannot precede PS acceptance.
// 64-byte aligned single AXI beat (512b). Vivado interconnect downsizes it to 4x128b.
module zcu102_native_axi #(parameter [39:0] BASE=40'h0020000000)(
input wire clk,
input wire rst,
input wire n_cvalid,
output wire n_cready,
input wire n_cwe,
input wire [22:0] n_caddr,
input wire n_wvalid,
output wire n_wready,
input wire [511:0] n_wdata,
input wire [63:0] n_wmask,
output wire n_rvalid,
output wire [511:0] n_rdata,
output wire [15:0] n_wdone,
output wire n_err,
output wire n_idle,
output wire [39:0] m_axi_awaddr,
output wire [7:0] m_axi_awlen,
output wire [2:0] m_axi_awsize,
output wire [1:0] m_axi_awburst,
output wire m_axi_awlock,
output wire [3:0] m_axi_awcache,
output wire [2:0] m_axi_awprot,
output wire m_axi_awvalid,
input wire m_axi_awready,
output wire [511:0] m_axi_wdata,
output wire [63:0] m_axi_wstrb,
output wire m_axi_wlast,
output wire m_axi_wvalid,
input wire m_axi_wready,
input wire [1:0] m_axi_bresp,
input wire m_axi_bvalid,
output wire m_axi_bready,
output wire [39:0] m_axi_araddr,
output wire [7:0] m_axi_arlen,
output wire [2:0] m_axi_arsize,
output wire [1:0] m_axi_arburst,
output wire m_axi_arlock,
output wire [3:0] m_axi_arcache,
output wire [2:0] m_axi_arprot,
output wire m_axi_arvalid,
input wire m_axi_arready,
input wire [511:0] m_axi_rdata,
input wire [1:0] m_axi_rresp,
input wire m_axi_rlast,
input wire m_axi_rvalid,
output wire m_axi_rready
);
// All reads use the same implicit AXI ID: the slave must return them in order.
// Eight queued commands, up to four accepted ARs; writes are strict barriers.
reg [22:0] addresses [0:7];
reg write_commands [0:7];
reg [2:0] put_ptr, get_ptr;
reg [3:0] queued;
reg [2:0] in_flight;
reg data_have, write_busy;
reg [22:0] write_addr, read_addr;
reg ar_pending;
reg [511:0] data_buf;
reg [63:0] mask_buf;
reg aw_pending, w_pending;
reg [15:0] completed_writes;
reg failed, read_valid;
reg [511:0] read_data;
wire enqueue = n_cvalid && n_cready;
wire ar_take = m_axi_arvalid && m_axi_arready;
wire r_take = m_axi_rvalid && m_axi_rready;
wire launch_read = !rst && !failed && !write_busy && !ar_pending && queued!=0 &&
                   !write_commands[get_ptr] && in_flight<4;
wire launch_write = !rst && !failed && queued!=0 && write_commands[get_ptr] &&
                    !write_busy && !ar_pending && in_flight==0 && data_have;
wire dequeue = launch_read || launch_write;
assign n_cready = !rst && !failed && queued<8;
assign n_wready = !rst && !failed && !data_have;
assign n_rvalid = read_valid;
assign n_rdata = read_data;
assign n_wdone = completed_writes;
assign n_err = failed;
assign n_idle = queued==0 && in_flight==0 && !ar_pending && !write_busy && !data_have &&
                !read_valid && !n_cvalid && !n_wvalid;
assign m_axi_awaddr = BASE + {11'd0,write_addr,6'b0};
assign m_axi_araddr = BASE + {11'd0,read_addr,6'b0};
assign m_axi_awlen=8'd0; assign m_axi_arlen=8'd0;
assign m_axi_awsize=3'd6; assign m_axi_arsize=3'd6;
assign m_axi_awburst=2'b01; assign m_axi_arburst=2'b01;
assign m_axi_awlock=1'b0; assign m_axi_arlock=1'b0;
assign m_axi_awcache=4'b0011; assign m_axi_arcache=4'b0011;
assign m_axi_awprot=3'd0; assign m_axi_arprot=3'd0;
assign m_axi_awvalid = !rst && write_busy && aw_pending;
assign m_axi_wvalid = !rst && write_busy && w_pending;
assign m_axi_wdata = data_buf; assign m_axi_wstrb = mask_buf;
assign m_axi_wlast = 1'b1;
assign m_axi_bready = !rst && write_busy && !aw_pending && !w_pending;
assign m_axi_arvalid = !rst && ar_pending;
// Keep draining already accepted reads after an error; never cancel an AXI beat.
assign m_axi_rready = !rst && in_flight!=0;
always @(posedge clk) begin
 if (rst) begin
  put_ptr<=0;get_ptr<=0;queued<=0;in_flight<=0;data_have<=0;write_busy<=0;
  write_addr<=0;read_addr<=0;ar_pending<=0; data_buf<=0; mask_buf<=0;
  aw_pending<=0; w_pending<=0; completed_writes<=0;
  failed<=0; read_valid<=0; read_data<=0;
 end else begin
  read_valid<=0;
  if(enqueue) begin addresses[put_ptr]<=n_caddr;write_commands[put_ptr]<=n_cwe;put_ptr<=put_ptr+1'b1;end
  if(dequeue) get_ptr<=get_ptr+1'b1;
  case({enqueue,dequeue})
   2'b10: queued<=queued+1'b1;
   2'b01: queued<=queued-1'b1;
   default: queued<=queued;
  endcase
  case({ar_take,r_take})
   2'b10: in_flight<=in_flight+1'b1;
   2'b01: in_flight<=in_flight-1'b1;
   default: in_flight<=in_flight;
  endcase
  if(n_wvalid && n_wready) begin data_have<=1; data_buf<=n_wdata; mask_buf<=n_wmask; end
  if(launch_read) begin read_addr<=addresses[get_ptr];ar_pending<=1;end
  if(ar_take) ar_pending<=0;
  if(launch_write) begin write_addr<=addresses[get_ptr];write_busy<=1;aw_pending<=1;w_pending<=1;end
  if(m_axi_awvalid && m_axi_awready) aw_pending<=0;
  if(m_axi_wvalid && m_axi_wready) w_pending<=0;
  if(m_axi_bvalid && m_axi_bready) begin
   completed_writes<=completed_writes+1'b1;data_have<=0;write_busy<=0;
   if(m_axi_bresp!=0) failed<=1;
  end
  if(r_take) begin
   read_data<=m_axi_rdata;read_valid<=1;
   if(m_axi_rresp!=0 || !m_axi_rlast) failed<=1;
  end
  // Discard only native commands not yet issued to AXI after a fatal error.
  // An asserted ARVALID/AWVALID/WVALID is never cancelled; accepted reads drain.
  if(failed) begin queued<=0;get_ptr<=put_ptr;if(!write_busy) data_have<=0;end
 end
end
endmodule
