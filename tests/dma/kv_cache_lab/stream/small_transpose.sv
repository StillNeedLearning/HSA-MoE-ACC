// Two banks for a window in groups of DIMS dimensions (4/8/16).
// One input word contains 16/DIMS positions of DIMS consecutive values.
// Output word d*16+a must deliver positions 16*a..16*a+15 of dimension d.
// A byte bank is (position % (16/DIMS), d XOR (input_index % DIMS)).
// Thus both 16-byte vectors touch each byte bank exactly once.
module small_transpose #(parameter integer DIMS=8)(
 input wire clk,rst,iv,output wire irdy,input wire [127:0] idata,
 output reg ov,input wire ordy,output wire [127:0] odata
);
 localparam integer L=$clog2(DIMS),N=16*DIMS,PACK=16/DIMS,A=L+4;
 reg [A+1:0] wp,rp;
 reg [L-1:0] out_dim;
 wire [A+1:0] level=wp-rp;
 wire [A+2:0] arrived={1'b0,level}+rp[A-1:0];
 wire [A:0] required=(rp[3:0]+5'd1)*DIMS;
 wire [L-1:0] dim=rp[A-1:4];
 assign irdy=arrived<2*N;
 wire push=iv && irdy;
 wire pull=(!ov || ordy) && level!=0 && arrived>=required;
 wire [127:0] cols;
 for(genvar b=0;b<16;b=b+1)begin:banks
   localparam [L-1:0] ID=b%DIMS;
   localparam integer K=b/DIMS;
   (* ram_style="distributed" *) reg [7:0] mem[0:2*N-1];
   reg [7:0] result;
   wire [A:0] rd={rp[A],rp[3:0],ID^dim};
   wire [3:0] lane=K*DIMS+(ID^wp[L-1:0]);
   always @(posedge clk)begin
     if(push)mem[wp[A:0]]<=idata[8*lane+:8];
     if(pull)result<=mem[rd];
   end
   assign cols[8*b+:8]=result;
   localparam [L-1:0] J=b/PACK;
   wire [3:0] sel=(b%PACK)*DIMS+(J^out_dim);
   assign odata[8*b+:8]=cols[8*sel+:8];
 end
 always @(posedge clk)begin
   if(rst)begin wp<=0;rp<=0;ov<=0;out_dim<=0;end
   else begin
     if(push)wp<=wp+1'b1;
     if(!ov || ordy)ov<=pull;
     if(pull)begin rp<=rp+1'b1;out_dim<=dim;end
   end
 end
`ifndef SYNTHESIS
 initial if(DIMS!=4 && DIMS!=8 && DIMS!=16)$fatal(1,"invalid tile");
 always @(posedge clk)if(!rst)begin
    if(arrived>2*N || level>2*N || (pull && push && wp[A]==rp[A] && wp[A-1:L]==rp[3:0]))
       $fatal(1,"byte bank collision or capacity");
 end
`endif
endmodule

// The same linear burst pattern, 8-credit cap, issuer and two physical
// banks. Bundling four or eight dimensions changes the geometry only.
module small_reader #(parameter integer DIMS=8,EXTRA_BURSTS=4)(
 input wire clk,rst,arm,authorized,input wire [31:0] base_addr,
 input wire [3:0] credit,input wire row_req,ar_ready,
 output wire ar_valid,output wire [31:0] ar_addr,
 input wire iv,output wire ir,input wire [127:0] idata,
 output wire ov,input wire ordy,output wire [127:0] odata,
 output wire active,denied
);
 wire can_load;
 assign ir=can_load && active;
 small_transpose #(.DIMS(DIMS)) store(
   .clk(clk),.rst(rst),.iv(iv && active),.irdy(can_load),.idata(idata),
   .ov(ov),.ordy(ordy),.odata(odata));
 window_issue #(.TILE(2),.LINEAR(1),.BURSTS(DIMS),.EXTRA_BURSTS(EXTRA_BURSTS)) issue(
   .clk(clk),.rst(rst),.arm(arm),.authorized(authorized),.grouped(1'b1),
   .base_addr(base_addr),.credit(credit),.row_req(row_req),
   .in_beat(iv && ir),.out_beat(ov && ordy),.ar_ready(ar_ready),
   .ar_valid(ar_valid),.ar_addr(ar_addr),.active(active),.denied(denied));
endmodule
