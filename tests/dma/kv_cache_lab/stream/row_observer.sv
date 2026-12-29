// Simulation only. One genuine upstream DMA issues two consecutive LDs
// into a separate TMEM. Respond from the V/scale model three clocks
// after each aligned chunk request. This independent observation port
// measures correctness, not throughput or arbitration on a shared HP port.
module row_observer #(parameter integer CHECKED=1)(
 input wire clk,rst,arm,permit,input wire [31:0] cyc,
 input wire [31:0] v_address,s_address,input wire [1023:0] v_bytes,s_bytes,
 output reg complete,output reg [31:0] code,scale
);
 import otpu_pkg::*;
 reg todo,started,op,seen,stored,audit,second;
 reg [31:0] requested,issued,fetched;
 wire ready,done,err,wait_hold,req,we;
 wire [31:0] mask,addr;
 wire [1023:0] unused;
 reg [1023:0] data;
 reg [2:0] pipe;
 wire [7:0] ren,wen;
 wire [7:0][31:0] ra,wa,wd;
 wire [1:0][7:0][31:0] td;
 wire [31:0] spare[8];
 for(genvar k=0;k<8;k=k+1)assign spare[k]=0;
 wire [31:0] src=op?s_address:v_address;
 wire [31:0] dst=op?2056:2048;
 cmd_t ins;
 always @*begin ins='0;ins.op=OP_LD;ins.w1=src;ins.w2=dst;ins.w3=1;end
 wire send=todo && !started && ready && permit && !audit && !second;
 wire [7:0] peek={7'b0,audit};
 otpu_tmem #(.WORDS(4096),.LANES(8),.NRP(2),.NWP(1),.IMPL(0)) local_mem(
  .clk(clk),.clk_f(clk),.rst(rst),.r_en({peek,ren}),.r_req({peek,ren}),
  .r_addr({224'b0,dst,ra}),.r_ben(16'b0),.r_bad(512'b0),.r_data(td),
  .w_en(wen),.w_req(wen),.w_gnt(1'b1),.w_addr(wa),.w_data(wd),.dump(1'b0));
 otpu_dma #(.D(128),.LANES(8),.DEPTH(128),.LDQ(1),.HAS_DSTEP(0)) dma(
  .clk(clk),.rst(rst),.cmd(ins),.start(send),.rdy(ready),.done(done),.err(err),.ww_held(wait_hold),
  .b_req(req),.b_gnt(1'b1),.b_we(we),.b_addr(addr),.b_wmask(mask),.b_wdata(unused),
  .b_rvalid(pipe[2]),.b_rdata(data),.wr_idle(1'b1),
  .t_ren(ren),.t_raddr(ra),.t_rdata(td[0]),.t_wen(wen),.t_waddr(wa),.t_wdata(wd),
  .ss_gnt(1'b0),.ss_y_v(1'b0),.ss_y_d(spare),.ss_o_v(1'b0),.ss_o_d(32'b0),.act_busy(1'b0));
 always @(posedge clk)begin
   if(rst)begin
     todo<=0;started<=0;op<=0;seen<=0;stored<=0;pipe<=0;complete<=0;
     second<=0;audit<=0;code<=0;scale<=0;
   end else begin
     pipe<={pipe[1:0],req};
     if(arm)begin
        if(todo || complete || started)$fatal(1,"repeated DMA observation");
        requested<=cyc;todo<=1;
     end
     if(send)begin issued<=cyc;started<=1;seen<=0;stored<=0;end
     if(err || wait_hold || (started && !permit))$fatal(1,"observer control");
     if(req)begin
        if(!started || seen || addr!==(src>>2) || addr[4:0]!=0 || we || !permit)
          $fatal(1,"DMA chunk %x vs %x",addr,src>>2);
        data<=op?s_bytes:v_bytes;seen<=1;fetched<=cyc;
     end
     if(|wen)begin
        if(wen!==1 || wa[0]!==dst || wd[0]!==data[31:0] || !seen || stored)
          $fatal(1,"LD result");
        stored<=1;
     end
     if(done)begin
        if(!started || !seen || !(stored || |wen))$fatal(1,"LD completion");
        audit<=1;
     end
     if(audit)begin audit<=0;second<=1;end
     if(second)begin
        if(td[1][0]!==data[31:0] || (^td[1][0])===1'bx)$fatal(1,"LD readback");
        $display("EXTLD guarded=%0d kind=%0d raw_arm=%0d raw_issue=%0d raw_accept=%0d raw_result=%0d source=%0d tmem=%0d low=%0d next=%0d lo16=%0d hi16=%0d",
          CHECKED,op,requested,issued,fetched,cyc,src,dst,td[1][0][7:0],td[1][0][15:8],td[1][0][15:0],td[1][0][31:16]);
        second<=0;started<=0;
        if(op)begin scale<=td[1][0];complete<=1;todo<=0;end
        else begin code<=td[1][0];op<=1;end
     end
   end
 end
endmodule
