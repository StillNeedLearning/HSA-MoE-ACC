// Passive advisory signals only. No commands, writes or publication.
// Measure the four single-beat scale transactions in the FIRST private
// QST update on a dedicated, ordered tap. a/w/b are handshakes after the
// memory-side register slices (B at the input of the return slice).
// Step costs are supplied once per completed V step. The owner resets
// between observations. Unknown regimes abstain. No inference about
// unmeasured channels or times beyond these pilot thresholds.
module response_advisor #(parameter integer SENSE=16)(
 input wire clk,rst,input wire a,w,b,bad_transaction,
 input wire end_step,input wire [15:0] duration,
 input wire [15:0] remaining,input wire restore,
 input wire exclusive,clean,every_step,work_known,relevant,fifo_ok,space_ok,grouped_ok,
 output reg valid,output reg [1:0] action,output reg [6:0] minimum,
 output reg [19:0] observed,output reg [2:0] responses,
 output reg [7:0] shortest,longest,output reg invalid
);
 // Coding: abstain (0), FIFO (1), keep per-step WC (2), grouped B (3).
 reg [4:0] count;
 reg got_a,got_w;
 reg [7:0] age;
 wire paired=got_a && got_w;
 wire event_seen=a || w || b;
 wire error_now=bad_transaction || (event_seen && (count!=0 || responses>=4 || end_step)) ||
     (got_a && a) || (got_w && w) || (b && !paired) || (paired && age==255) ||
     (end_step && (duration==0 || responses!=4 || got_a || got_w));
 // Compare with the earlier calibration only if all four observations
 // are consistent. An actual board would need new bands and a new policy.
 wire [19:0] total=observed+{4'b0,duration};
 // An optional early trial extrapolates just one observed duration. Keep
 // the original 16-step band unchanged; validate the extrapolation separately.
 wire [19:0] estimated=SENSE==1 ? {duration,4'b0} : total;
 wire known=estimated>=185004 && estimated<195718 && (shortest==9 || shortest==25) && shortest==longest;
 wire fast=shortest==9;
 wire [6:0] price=fast ? (restore ? 79 : 40) : (restore ? 72 : 36);
 wire authorized=exclusive && clean && every_step && work_known && relevant &&
                 remaining!=0 && (!fast || fifo_ok);
 wire move=space_ok && grouped_ok && remaining>=price;
 always @(posedge clk)begin
   if(rst)begin
     count<=0;observed<=0;responses<=0;age<=0;got_a<=0;got_w<=0;invalid<=0;
     shortest<=255;longest<=0;valid<=0;action<=0;minimum<=0;
   end else begin
     valid<=0;action<=0;minimum<=0;
     if(count<SENSE)begin
       if(error_now)invalid<=1;
       if(a)got_a<=1;
       if(w)got_w<=1;
       if(paired && !b && age<255)age<=age+1'b1;
       if(b && paired && !error_now)begin
         if(age+1'b1<shortest)shortest<=age+1'b1;
         if(age+1'b1>longest)longest<=age+1'b1;
         age<=0;got_a<=0;got_w<=0;responses<=responses+1'b1;
       end
       if(end_step)begin
         count<=count+1'b1;observed<=total;
         if(count==SENSE-1 && !invalid && !error_now)begin
           valid<=1;
           if(known)begin
             minimum<=price;
             if(authorized)action<=move ? 3 : fast ? 1 : 2;
           end
         end
       end
     end
   end
 end
`ifndef SYNTHESIS
 initial if(SENSE!=16 && SENSE!=1)$fatal(1,"sense 1 or 16 complete steps");
`endif
endmodule
