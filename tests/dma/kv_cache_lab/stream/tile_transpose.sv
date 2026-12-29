// Read the existing B16 layout in pairs of adjacent 128-position halves.
// Each tile arrives as 256 positions x 16 dimensions and leaves as
// 16 dimensions x 256 positions. Exactly one 128-bit beat on each side.
// ROLL=0 uses two independent 4 KiB tiles. ROLL=1 reuses the 4 KiB tile:
// the next tile's write k uses the location freed by this tile's read k.
module tile_transpose #(parameter integer ROLL=1, EARLY=1, INGRESS=0)(
 input wire clk,rst,input wire iv,output wire irdy,input wire [127:0] idata,
 output reg ov,input wire ordy,output wire [127:0] odata
);
 localparam integer AW=ROLL ? 8 : 9;
 reg [9:0] wp,rp;
 reg [3:0] out_group;
 wire [9:0] core_words=wp-rp;
 wire [9:0] extra_words;
 wire [9:0] level=core_words+extra_words;
 // Output r = 16*d+a needs rows 16*a..16*a+15 of this tile.
 wire [10:0] received={1'b0,core_words}+{3'b0,rp[7:0]};
 wire [10:0] required=EARLY ? ({3'b0,rp[3:0],4'b0}+11'd16) : 11'd256;
 // A conventional ping-pong writer must wait for an entire bank to
 // become free. Only the rotating permutation can recycle individual words.
 wire slot_free=ROLL ? core_words<256 : received<512;
 wire push;
 wire [127:0] new_row;
 // A shallow synchronous ingress queue can absorb returns during a
 // transient stall. No extra read addresses or credits are allowed.
 // The additional staging edge is charged even on an empty queue.
 generate if(INGRESS!=0)begin: elasticity
   localparam integer IW=$clog2(INGRESS);
   reg [IW:0] front,back;
   (* ram_style="distributed" *) reg [127:0] queue[0:INGRESS-1];
   wire [IW:0] occupancy=back-front;
   assign extra_words=occupancy;
   assign irdy=occupancy<INGRESS;
   assign push=!rst && slot_free && occupancy!=0;
   assign new_row=queue[front[IW-1:0]];
   always @(posedge clk)begin
     if(rst)begin front<=0;back<=0;end
     else begin
       if(iv && irdy)begin queue[back[IW-1:0]]<=idata;back<=back+1'b1;end
       if(push)front<=front+1'b1;
     end
   end
`ifndef SYNTHESIS
   initial begin
     if(!ROLL || INGRESS<2 || INGRESS>64 || (1<<IW)!=INGRESS)
        $fatal(1,"ingress geometry");
     $display("INGRESS slots=%0d width=128",INGRESS);
   end
   always @(posedge clk)if(!rst && (occupancy>INGRESS || core_words>256 ||
        (iv && irdy && push && front[IW-1:0]==back[IW-1:0])))
        $fatal(1,"ingress collision or overflow");
`endif
 end else begin: direct
   assign irdy=slot_free;
   assign extra_words=0;
   assign push=!rst && iv && irdy;
   assign new_row=idata;
 end endgenerate
 wire pull=!rst && (!ov || ordy) && core_words!=0 && received>=required;
 wire [127:0] bank_data;
 // At bank j a logical row (a,b) is permuted by Tj(a,b)=(b,j xor a).
 // Tj^4 is the identity. Read generation g through Tj^(g+1), so the
 // next generation's write g+1 can reuse exactly the released byte.
 function automatic [7:0] rotate(input [7:0] x,input [3:0] j,input [1:0] phase);
   case(phase)
     2'd0:rotate=x;
     2'd1:rotate={x[3:0],x[7:4]^j};
     2'd2:rotate=x^{2{j}};
     default:rotate={x[3:0]^j,x[7:4]};
   endcase
 endfunction
 for(genvar b=0;b<16;b=b+1)begin:banks
   localparam [3:0] ID=b;
   wire [AW-1:0] waddr,raddr;
   if(ROLL)begin:in_place
      assign waddr=rotate(wp[7:0],ID,wp[9:8]);
      assign raddr=rotate(rp[7:0],ID,rp[9:8]+2'd1);
   end else begin:two
      assign waddr=wp[8:0];
      assign raddr={rp[8],rp[3:0],rp[7:4]^ID};
   end
   (* ram_style="distributed" *) reg [7:0] mem[0:(1<<AW)-1];
   reg [7:0] q;
   wire [3:0] lane=ID^wp[3:0];
   always @(posedge clk)begin
      if(push)mem[waddr]<=new_row[lane*8+:8];
      if(pull)q<=mem[raddr];
   end
   wire [3:0] sel=ID^out_group;
   assign bank_data[8*b+:8]=q;
   assign odata[8*b+:8]=bank_data[sel*8+:8];
 end
 always @(posedge clk)begin
    if(rst)begin wp<=0;rp<=0;ov<=0;out_group<=0;end
    else begin
       if(push)wp<=wp+1'b1;
       if(!ov || ordy)ov<=pull;
       if(pull)begin rp<=rp+1'b1;out_group<=rp[7:4];end
    end
 end
endmodule
