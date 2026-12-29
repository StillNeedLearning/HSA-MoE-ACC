// Optional advice at a closed V window. This block never changes the DDR
// format or publishes a destination. Count 16 fully committed step durations.
// Compare only observed V time against prior period / smooth / random runs.
// The owner supplies remaining work, compatibility and real release status.
// Keep all feasibility checks in the actual mover even after a recommendation.
module layout_advisor(
 input wire clk,rst,
 input wire sample,input wire [15:0] elapsed,
 input wire assess,input wire [15:0] remaining,
 input wire restore,every_step,exclusive,clean,space_for_copy,
 input wire other_format_ok,work_known,history_relevant,
 output reg valid,try_b,output reg [1:0] profile,output reg [8:0] minimum,
 output wire [19:0] observed,output wire complete
);
 reg [19:0] ticks;
 reg [4:0] count;
 reg invalid;
 // Constants are re-derived by layout_advisor.py from 6 pilot sessions.
 // Profiles 0,1,2,3 are outside, smooth, periodic and random respectively.
 wire [1:0] estimate=(ticks<144273 || ticks>=195718) ? 0 :
                     ticks<167856 ? 1 : ticks<185004 ? 2 : 3;
 wire [8:0] threshold=estimate==1 ? (restore ? 45 : 23) :
                      estimate==2 ? (restore ? 274 : 137) :
                      estimate==3 ? (restore ? 72 : 36) : 0;
 wire feasible=every_step && exclusive && clean && space_for_copy &&
               other_format_ok && work_known && history_relevant;
 assign observed=ticks;
 assign complete=count==16 && !invalid;
 always @(posedge clk)begin
   if(rst)begin
     ticks<=0;count<=0;invalid<=0;valid<=0;try_b<=0;profile<=0;minimum<=0;
   end else begin
     valid<=0;try_b<=0;
     if(sample)begin
       if(count==16 || elapsed==0 || assess)invalid<=1;
       else begin count<=count+1'b1;ticks<=ticks+elapsed;end
     end
     if(assess && complete && !sample)begin
       valid<=1;profile<=estimate;minimum<=threshold;
       try_b<=feasible && estimate!=0 && remaining>=threshold;
       ticks<=0;count<=0;
     end
   end
 end
endmodule
