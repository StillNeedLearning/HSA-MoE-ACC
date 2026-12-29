// Passive, dedicated ordered tap for one original-layout V owner.
// Inputs are handshakes, not VALID. AW supplies the offset within the V
// aperture (0..135167), not the AXI physical base. The first transfer of
// EACH QST is a scale. The following 128 FIFO stores must not be sampled.
// Rule 0 chooses once, 1 chooses each time, 2 waits for two fast steps to
// leave WC, 3 requires two confirmations in either direction. No migration.
// Current duration and the fact that another step exists come from the
// scheduler. No current or future service-delay setting reaches the RTL.
module step_choice(
 input wire clk,rst,input wire [1:0] rule,
 input wire use_fifo,q_start,q_active,input wire [1:0] head,input wire [7:0] slot,
 input wire a,w,b,input wire [31:0] offset,input wire [15:0] mask,
 input wire single_aw,last_w,input wire [1:0] response,input wire bad_tap,
 input wire end_step,more,permission,input wire [15:0] duration,
 output reg valid,invalid,output reg [1:0] action,
 output reg [19:0] observed,output reg [7:0] shortest,longest,output reg [2:0] samples,
 output wire applied,take_a,take_w,take_b
);
 reg once,tracking,seen_a,seen_w;
 reg [2:0] starts;
 reg [7:0] age;
 reg [1:0] prior;
 wire enabled=rule!=0 || !once;
 wire paired=seen_a && seen_w;
 assign take_a=enabled && q_active && tracking && !seen_a && a;
 assign take_w=enabled && q_active && tracking && !seen_w && w;
 assign take_b=enabled && q_active && tracking && b;
 wire [31:0] expected_address={20'h00020,head,slot[7:2],4'b0};
 wire [15:0] expected_mask=16'h000f<<{slot[1:0],2'b0};
 wire anomaly=bad_tap || (q_start && (tracking || starts!=head || !q_active || a || w || b)) ||
      (tracking && !q_active) || (take_a && (!single_aw || expected_address!=offset)) ||
      (take_w && (!last_w || expected_mask!=mask)) ||
      (take_b && (!paired || response!=0 || samples>=4)) || (tracking && paired && age==255);
 wire complete=!invalid && !anomaly && !tracking && samples==4 && starts==4 && !q_active;
 // Coarse measured duration ranges for this fixture only. One WC step
 // is the original 16-step band divided by 16. FIFO times include writing
 // all 512 bytes directly, so their time band must also include a slow FIFO.
 wire typical=use_fifo ? (duration>=11400 && duration<=13100) :
                        (duration>=11563 && duration<=12232);
 wire fast=shortest==9 && longest==9;
 wire slow=shortest==25 && longest==25;
 wire [1:0] suggest=complete && typical && permission ? (fast ? 1 : slow ? 2 : 0) : 0;
 wire confirm=rule==3 || (rule==2 && suggest==1);
 wire [1:0] choice=(confirm && prior!=suggest) ? 0 : suggest;
 // Final permission is sampled independently on the edge after deciding.
 assign applied=valid && permission && more && !invalid &&
                ((!use_fifo && action==1) || (use_fifo && action==2));
 always @(posedge clk)begin
    if(rst)begin
       once<=0;tracking<=0;seen_a<=0;seen_w<=0;starts<=0;samples<=0;
       shortest<=255;longest<=0;age<=0;prior<=0;observed<=0;action<=0;invalid<=0;valid<=0;
    end else if(valid)begin
       valid<=0;action<=0;once<=1;
       if(!permission || !more)prior<=0;
       samples<=0;starts<=0;tracking<=0;seen_a<=0;seen_w<=0;age<=0;
       shortest<=255;longest<=0;invalid<=0;
    end else if(enabled)begin
       if(anomaly)invalid<=1;
       if(q_start)begin
          tracking<=1;starts<=starts+1'b1;seen_a<=0;seen_w<=0;age<=0;
       end
       if(take_a)seen_a<=1;
       if(take_w)seen_w<=1;
       if(tracking && paired && !take_b && age!=255)age<=age+1'b1;
       if(take_b)begin
          tracking<=0;
          if(paired && !anomaly)begin
             if(age+1'b1<shortest)shortest<=age+1'b1;
             if(age+1'b1>longest)longest<=age+1'b1;
             samples<=samples+1'b1;
          end
       end
       if(end_step)begin
          observed<={4'd0,duration};prior<=suggest;valid<=more;
          invalid<=!complete;action<=more ? choice : 0;
          if(!more)once<=1;
       end
    end
 end
endmodule
