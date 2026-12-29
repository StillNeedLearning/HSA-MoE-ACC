// An *additional* physical-address interlock for the host's S=1, WG=1,
// D=128, cap=256 layout. This does not replace TMEM / tag scoreboarding.
// Consult it at issue for each OTHER master's complete, resolved DRAM
// interval, before any burst is sent. End is inclusive. The allocator
// must check overflow before truncating a translated address to 32 bits.
// The private owner is a separate trusted connection, not a request bit.
// Only restore after the surrounding system has drained or isolated every
// old transaction and reconstructed the saved memory image.
module v_region #(parameter integer SPLIT=1)(
 input wire clk,rst,restore,acquire,quiescent,authorized,failure,
 input wire [31:0] base,
 input wire begin_step,end_step,retire,dirty,idle,
 input wire [31:0] first,last,input wire overflow,
 output wire safe,owned,public_ready,output reg fault
);
 localparam [1:0] COLD=0,FREE=1,HELD=2;
 reg [1:0] state;
 reg active,completed;
 localparam integer N=SPLIT?4:1;
 reg [24:0] low[0:N-1],high[0:N-1];
 wire [N-1:0] hit;
 for(genvar h=0;h<N;h=h+1)begin:g
   // 128-byte alignment makes these inclusive comparisons exact even
   // for a single byte at the end of the last allocation in 4 GiB.
   always @(posedge clk)if(acquire && state==FREE)begin
     low[h]<=base[31:7]+(SPLIT?528*h+264:0);
     high[h]<=base[31:7]+(SPLIT?528*h+527:2111);
   end
   assign hit[h]=first[31:7]<=high[h] && last[31:7]>=low[h];
 end
 wire bad_base=base[6:0]!=0 || base>32'hfffbe000;
 wire held=state==HELD;
 wire bad=failure ||
      (restore && (state!=COLD || !quiescent || dirty || !idle)) ||
      (acquire && (state!=FREE || bad_base || !quiescent || !authorized || dirty || !idle)) ||
      (held && !authorized) ||
      (begin_step && (!held || active || retire)) ||
      (end_step && (!held || !active || retire)) ||
      (retire && (!held || active || !completed || dirty || !idle));
 wire trusted=!rst && !fault && !bad;
 assign owned=trusted && held;
 assign public_ready=trusted && state==FREE && !acquire;
 // The cycle of reservation is closed to all other issues. A reader
 // of the protected interval must wait through the retirement edge.
 assign safe=trusted && !overflow && last>=first && !acquire &&
                    (state==FREE || (held && !(|hit)));
 always @(posedge clk)begin
    if(rst)begin state<=COLD;fault<=0;active<=0;completed<=0;end
    else if(bad || fault)fault<=1;
    else if(restore)state<=FREE;
    else if(acquire)begin state<=HELD;active<=0;completed<=0;end
    else if(retire)begin state<=FREE;completed<=0;end
    else if(begin_step)begin active<=1;completed<=0;end
    else if(end_step)begin active<=0;completed<=1;end
 end
endmodule
