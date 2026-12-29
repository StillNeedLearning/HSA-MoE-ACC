// Optional final-scan writeback. Capture the merged dirty word after its
// ordered read, then drain small batches in the same address order. This
// queue relies on a complete, row-major, 8192-beat V scan by the owner.
// No access may bypass the owner. The original mask survives until commit.
module flush_queue(
 input wire clk,rst,arm,input wire [3:0] column,input wire [15:0] dirty,
 input wire [2:0] log_batch,
 input wire iv,output wire ir,input wire [12:0] word_index,input wire [127:0] data,
 output wire av,input wire ar,output wire [16:0] addr,
 output wire wv,input wire wr,output wire [127:0] wd,output wire [15:0] mask,
 input wire bv,output wire br,input wire [1:0] resp,
 output reg done,failed,output wire [5:0] level
);
 reg [128:0] mem[0:31];
 reg [9:0] count,na,nw,nb;
 reg [15:0] frozen;
 reg [3:0] col;
 reg active;
 reg [9:0] batch_mask;
 assign level=count-nw;
 assign ir=active && count<512 && level<32;
 wire push=iv && ir;
 wire [9:0] released=count & batch_mask;
 wire [9:0] head_end={nb[9:7],7'd0}+10'd128;
 assign av=active && na<released && na<head_end && na-nb<8;
 assign addr={na[8:0],col,4'b0};
 assign wv=active && nw<released && nw<head_end && nw-nb<8;
 assign wd=mem[nw[4:0]][127:0];
 assign mask=mem[nw[4:0]][128] ? frozen : 16'b0;
 assign br=active && nb<na && nb<nw;
 always @(posedge clk)begin
   if(rst)begin
     active<=0;done<=0;failed<=0;count<=0;na<=0;nw<=0;nb<=0;
     frozen<=0;col<=0;batch_mask<=0;
   end else if(arm && !active)begin
     active<=1;done<=0;failed<=0;count<=0;na<=0;nw<=0;nb<=0;
     frozen<=dirty;col<=column;
     batch_mask<=10'h3ff << (log_batch>5 ? 5 : log_batch);
   end else if(active)begin
     if(push)begin
       if(word_index!=={count[8:0],col})failed<=1;
       mem[count[4:0]]<={word_index=={count[8:0],col},data};
       count<=count+1'b1;
     end
     if(av && ar)na<=na+1'b1;
     if(wv && wr)nw<=nw+1'b1;
     if(bv && br)begin
       nb<=nb+1'b1;
       if(resp!=0)failed<=1;
       if(nb==511)begin active<=0;done<=1;end
     end
   end
 end
endmodule
