// One ordinary, aligned, nonempty LD only. AW=32, D=128, TMEM=4096 words.
// A registered SEQ ustart transfers ownership; it cannot be refused on that
// edge by just dropping urdy. Hold the resolved command, expose its complete
// physical interval to v_region, and report only a genuine DMA completion.
// Acquire the region *before* running the protected program and drain all old
// users. Assertions of reset or fault require external isolation/recovery.
// A waiting load must never be needed to finish the protected writer.
module ld_slot import otpu_pkg::*; (
 input wire clk,rst,fail,
 input wire issue,input cmd_t incoming,output wire available,completed,
 output wire [31:0] first,last,input wire safe,
 input wire dma_ready,dma_done,dma_fault,output wire launch,output cmd_t command,
 output wire pending,inflight,output reg fault
);
 reg queued,running;
 reg [31:2] src;
 reg [11:0] dst;
 reg [12:0] count;
 reg [31:7] top_chunk;
 wire [33:0] high={2'd0,incoming.w1}+{incoming.w3,2'd0}-34'd1;
 wire [32:0] t_end={1'b0,incoming.w2}+{1'b0,incoming.w3};
 wire bad_cmd=incoming.op!=OP_LD || incoming.flags!=0 || incoming.lg!=0 ||
     incoming.w1h!=0 || incoming.w2h!=0 || incoming.w3h!=0 ||
     incoming.w1[1:0]!=0 || incoming.w3==0 || t_end>4096 || high[33:32]!=0 ||
     incoming.w4!=0 || incoming.w5!=0 || incoming.w6!=0 || incoming.w7!=0;
 wire blocked=fail || dma_fault || (dma_done && !running) ||
              (issue && (queued || running || bad_cmd)) || (running && !safe);
 wire ok=!rst && !fault && !blocked;
 assign available=!rst && !fault && !fail && !dma_fault && !queued && !running && !dma_done;
 assign pending=queued;
 assign inflight=running;
 assign first={src[31:7],7'd0};
 assign last={top_chunk,7'h7f};
 assign launch=ok && safe && queued && dma_ready;
 assign completed=ok && running && dma_done;
 always_comb begin
    command='0;
    command.op=OP_LD;
    command.w1={src,2'd0};
    command.w2={20'd0,dst};
    command.w3={19'd0,count};
 end
 always @(posedge clk)begin
    if(rst)begin queued<=0;running<=0;fault<=0;end
    else if(blocked || fault)fault<=1;
    else begin
       if(issue)begin
          src<=incoming.w1[31:2];dst<=incoming.w2[11:0];count<=incoming.w3[12:0];
          top_chunk<=high[31:7];queued<=1;
       end
       if(launch)begin queued<=0;running<=1;end
       if(completed)running<=0;
    end
 end
endmodule
