// One isolated 4 KiB tile of 16 dimensions x 256 positions. No aliasing:
// the caller uses distinct source and destination DDR regions, fences all
// readers before launch and publishes the new base only after every B is OK.
// Forward (dimension,slot[7:4],slot[3:0]) -> (slot[7:4],slot[3:0],dimension).
// Reverse applies the inverse permutation. Input and output never overlap.
module layout_tile(
 input wire clk,rst,reverse,
 input wire iv,output wire ready,input wire [127:0] data,
 output reg ov,input wire take,output wire [127:0] result,output wire idle
);
 reg [7:0] wp,rp;
 reg full,dir;
 reg [3:0] select_q;
 assign ready=!full && !ov;
 assign idle=ready && wp==0;
 wire push=iv && ready;
 wire pop=full && (!ov || take);
 wire [3:0] qcol=dir ? rp[7:4] : rp[3:0];
 wire [3:0] wcol=reverse ? wp[3:0] : wp[7:4];
 wire [127:0] block;
 for(genvar j=0;j<16;j=j+1)begin: banks
   localparam [3:0] BANK=j;
   (* ram_style="distributed" *) reg [7:0] bytes[0:255];
   reg [7:0] q;
   wire [3:0] from=BANK ^ wcol;
   wire [7:0] addr=dir ? {rp[3:0],BANK ^ qcol} : {BANK ^ qcol,rp[7:4]};
   wire [3:0] sel=BANK ^ select_q;
   always @(posedge clk)begin
     if(push)bytes[wp]<=data[8*from+:8];
     if(pop)q<=bytes[addr];
   end
   assign block[j*8+:8]=q;
   assign result[j*8+:8]=block[8*sel+:8];
 end
 always @(posedge clk)begin
   if(rst)begin wp<=0;rp<=0;ov<=0;full<=0;dir<=0;select_q<=0;end
   else begin
     if(push)begin
       if(wp==0)dir<=reverse;
       wp<=wp+1'b1;
       if(&wp)full<=1;
     end
     if(ov && take)ov<=0;
     if(pop)begin
       ov<=1;select_q<=qcol;
       rp<=rp+1'b1;
       if(&rp)full<=0;
     end
   end
 end
endmodule
