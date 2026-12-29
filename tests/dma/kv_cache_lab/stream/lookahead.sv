// Command-bounded read scheduling for a single ordered 128-bit stream.
// Four demand bursts cover 8 requested 128-byte chunks. Extra bursts reserve
// DDR work, not FIFO slots: RREADY must be allowed to stop returning data.
// mode=0..4 fixed extra bursts, mode=5 adapts to observed handshakes.
// A shared arbiter can optionally report actual service to another owner.
module lookahead #(parameter integer BUDGET=0, COUNT_W=8)(
 input wire clk,rst,launch,active,
`ifdef SHARING_HINT
 input wire peer_transfer,
`endif
 input wire [2:0] mode,input wire [3:0] credit,
 input wire [COUNT_W:0] requests, input wire [COUNT_W-1:0] issued,limit,
 input wire [COUNT_W-1:0] complete, input wire [6:0] level,
 input wire have,consumer_ready,r_valid,ar_ready,
 output wire issue,output wire [2:0] ahead
);
 reg held,priming,warm;
 reg [7:0] age;
 reg [2:0] lead;
 reg [1:0] slow_history;
 reg [5:0] phase;
 reg [6:0] taken,hungry,blocked,high;
 assign ahead=mode==5 ? lead : mode;
 wire [COUNT_W+1:0] allowed={1'b0,requests}+{ahead,1'b0};
 wire eligible=active && requests!=0 && issued<limit &&
               ({1'b0,issued,1'b0}+2'd2<=allowed) && (issued-complete<credit);
 // Maintain valid during AR backpressure even if the adaptive target shrinks.
 assign issue=held || eligible;
 wire go=issue && ar_ready;
 wire pop=have && consumer_ready;
 // A missing external beat, as distinct from a voluntary R throttle.
 wire empty_slot=consumer_ready && !have && !r_valid && issued>complete;
`ifdef SHARING_HINT
 // The real R channel goes through otpu_rs. Delay the arbiter's indication
 // by one cycle too. This never synthesizes a data beat or frees a credit.
 reg peer_q;
 always @(posedge clk)
   if(rst || launch || !active) peer_q<=0;
   else peer_q<=peer_transfer;
 wire dry=empty_slot && !(BUDGET>=3 && peer_q);
`else
 wire dry=empty_slot;
`endif
 wire [6:0] samples_high=high+(level>=40);
 wire [6:0] samples_taken=taken+pop;
 wire [6:0] samples_blocked=blocked+(have && !consumer_ready);
 wire slow=(samples_high>=12) || (samples_blocked>=18 && samples_taken<=43);
 wire exposed=(hungry+dry)>=3 && samples_blocked<18 && samples_taken>=18;
 // At half-rate the burst service interval is 32 cycles. Keep a small
 // reserve for a long-latency interface, unless it is already backing up.
 wire [2:0] floor_lead=(!BUDGET || samples_high>=12) ? 0 :
                      (age>=112 ? 2 : (age>=80 ? 1 : 0));
 // BUDGET=2: a short pause is different from a sustained slow reader.
 // Wait for three slow epochs before cutting the speculative budget.
 // A hungry fast reader can reacquire two burst slots at a time.
 wire persistent=slow && (&slow_history);
 wire demand_gap=(hungry+dry)>=3 && samples_blocked<18;
 // A consumer issuing long bursts may keep the FIFO high even in its
 // fast phase. BUDGET=4 remembers real opportunities to consume, including
 // time the reader was ready but data had not arrived. Avoid oscillating
 // when a peak of at least 3/4 beat per clock has just been observed.
 reg [6:0] willing;
 reg [2:0] recent_fast;
 wire fast_now=(willing+consumer_ready)>=48;
 wire allow_cut=BUDGET<4 || !(fast_now || |recent_fast);
 // BUDGET=5: the first burst may itself be late. Add one reservation
 // before each 16-cycle service deadline instead of waiting for its R.
 // Reserve one less burst than the cold full-rate estimate when slowing
 // down. Restore full depth after a sustained, unserved request.
 wire [2:0] reserve_min=(age>=93) ? 3 : (age>=77) ? 2 : (age>=61) ? 1 : 0;
 wire [2:0] minimum=(BUDGET==5) ? reserve_min : floor_lead;
 reg [1:0] starvation;
 always @(posedge clk)begin
    if(rst || launch || !active || !warm || have || r_valid)starvation<=0;
    else if(dry && !(&starvation))starvation<=starvation+1'b1;
 end
 wire refill=(BUDGET==5) && dry && starvation==2;
 always @(posedge clk)begin
   if(rst || launch || !active)begin
     willing<=0;recent_fast<=0;
   end else if(warm)begin
     if(&phase)begin
       willing<=0;
       recent_fast<={recent_fast[1:0],fast_now};
     end else if(consumer_ready)willing<=willing+1'b1;
   end
 end
 always @(posedge clk) begin
   if(rst || launch || !active) begin
     held<=0;priming<=0;warm<=0;age<=0;lead<=0;slow_history<=0;
     phase<=0;taken<=0;hungry<=0;blocked<=0;high<=0;
   end else begin
     held<=issue && !ar_ready;
     if(go && issued==0) begin priming<=1;age<=0;end
     if(priming && !(&age)) age<=age+1'b1;
     if(BUDGET==5 && priming && !r_valid &&
        (age==44 || age==60 || age==76 || age==92))lead<=lead+1'b1;
     if(priming && r_valid) begin
       priming<=0;warm<=1;
       // Estimate the additional flight needed at one beat per cycle.
       // BUDGET also reserves the 15 beats left after the first R beat.
       // A credit is released only after the entire burst has arrived.
       if(age>=(BUDGET ? 93 : 108))lead<=4;
       else if(age>=(BUDGET ? 77 : 92))lead<=3;
       else if(age>=(BUDGET ? 61 : 76))lead<=2;
       else if(age>=(BUDGET ? 45 : 60))lead<=1;
       else lead<=0;
     end
     if(warm) begin
       if(&phase) begin
         slow_history<={slow_history[0],slow};
         if(BUDGET>=2) begin
           if(persistent && allow_cut && lead>minimum)lead<=lead-1'b1;
           else if(!slow && demand_gap && lead<4)lead<=lead<2 ? lead+2 : 4;
         end else begin
           if(slow) begin if(lead>floor_lead) lead<=lead-1'b1; end
           else if(exposed && lead<4) lead<=lead+1'b1;
         end
         phase<=0;taken<=0;hungry<=0;blocked<=0;high<=0;
       end else begin
         phase<=phase+1'b1;
         if(pop)taken<=taken+1'b1;
         if(dry)hungry<=hungry+1'b1;
         if(have && !consumer_ready)blocked<=blocked+1'b1;
         if(level>=40)high<=high+1'b1;
       end
       if(refill)begin lead<=4;slow_history<=0;end
     end
   end
 end
endmodule
