// One read-only, immutable, 128 KiB V window. The address issuer is
// coupled to the 4 or 8 KiB transpose, without the rest of the TPU.
// Every input is an ordered accepted R beat. The fabric retains the
// ability to stop on RREADY=0; outstanding credit is limited separately.
module tiled_reader #(
 parameter integer ROLL=1,EARLY=1,LINEAR=0,EXTRA_BURSTS=0,INGRESS=0
)(
 input wire clk,rst,arm,authorized,input wire [31:0] base_addr,
 input wire [3:0] credit,input wire row_req,ar_ready,
 output wire ar_valid,output wire [31:0] ar_addr,
 input wire iv,output wire ir,input wire [127:0] idata,
 output wire ov,input wire ordy,output wire [127:0] odata,
 output wire active,denied
);
 wire can_load;
 assign ir=can_load && active;
 tile_transpose #(.ROLL(ROLL),.EARLY(EARLY),.INGRESS(INGRESS)) store(
    .clk(clk),.rst(rst),.iv(iv && active),.irdy(can_load),.idata(idata),
    .ov(ov),.ordy(ordy),.odata(odata));
 window_issue #(.TILE(2-ROLL),.LINEAR(LINEAR),.EXTRA_BURSTS(EXTRA_BURSTS)) issue(
    .clk(clk),.rst(rst),.arm(arm),.authorized(authorized),.grouped(1'b1),
    .base_addr(base_addr),.credit(credit),.row_req(row_req),
    .in_beat(iv && ir),.out_beat(ov && ordy),.ar_ready(ar_ready),
    .ar_valid(ar_valid),.ar_addr(ar_addr),.active(active),.denied(denied));
endmodule
