module vpath #(parameter integer GROUPED=1)(
 input wire clk,rst,input wire iv, output wire irdy,input wire [127:0] idata,
 output wire ov,input wire ordy,output wire [127:0] odata);
 reg valid;
 wire advance=(!valid || ordy);
 assign ov=valid;
 generate if(GROUPED==0) begin: direct
  reg [127:0] dout;
  assign irdy=advance;
  assign odata=dout;
  always @(posedge clk) begin
   if(rst) valid<=0;
   else if(advance) begin valid<=iv; if(iv) dout<=idata; end
  end
 end else begin: grouped
  reg [1:0] full;
  reg wp,rp;
  reg [6:0] wi,ri;
  reg [3:0] index_d;
  assign irdy=!full[wp];
  wire take=iv && irdy && !rst;
  wire issue=advance && full[rp] && !rst;
  wire [7:0] waddr={wp,wi};
  wire [127:0] bank_out;
  for(genvar j=0;j<16;j=j+1) begin: banks
   localparam [3:0] ID=j;
   (* ram_style="distributed" *) reg [7:0] mem[0:255];
   reg [7:0] q;
   wire [3:0] wcol = ID ^ wi[3:0];
   wire [7:0] raddr = {rp,ri[2:0],(ID ^ ri[6:3])};
   always @(posedge clk) begin
    if(take) mem[waddr]<=idata[wcol*8+:8];
    if(issue) q<=mem[raddr];
   end
   assign bank_out[8*j+:8]=q;
   wire [3:0] sel=ID ^ index_d;
   assign odata[8*j+:8]=bank_out[sel*8+:8];
  end
  always @(posedge clk) begin
   if(rst) begin valid<=0;wp<=0;rp<=0;full<=0;wi<=0;ri<=0;index_d<=0; end
   else begin
    if(advance) valid<=issue;
    if(take) begin
     wi<=wi+1'b1;
     if(&wi) begin full[wp]<=1;wp<=~wp; end
    end
    if(issue) begin
     index_d<=ri[6:3];ri<=ri+1'b1;
     if(&ri) begin full[rp]<=0;rp<=~rp;end
    end
   end
  end
 end endgenerate
endmodule
