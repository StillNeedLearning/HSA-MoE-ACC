// Capacity control: a plain 4 KiB FIFO. Word order is unchanged.
// The registered front word is mirrored in the ring and does not add capacity.
module fifo4k(
 input wire clk,rst,input wire iv,output wire irdy,input wire [127:0] idata,
 output wire ov,input wire ordy,output wire [127:0] odata);
 reg [8:0] wp,rp;
 reg [127:0] mem[0:255];
 reg [127:0] front;
 wire [8:0] level=wp-rp;
 wire [7:0] next_r=rp[7:0]+8'd1;
 assign irdy=level<9'd256;
 assign ov=level!=0;
 assign odata=front;
 wire push=iv && irdy;
 wire pop=ov && ordy;
 always @(posedge clk) begin
  if(rst) begin wp<=0; rp<=0; end
  else begin
   if(push) begin mem[wp[7:0]]<=idata; wp<=wp+1'b1; end
   if(pop) rp<=rp+1'b1;
   if(pop && level>1) front<=mem[next_r];
   else if(push && (level==0 || (level==1 && pop))) front<=idata;
  end
 end
endmodule
