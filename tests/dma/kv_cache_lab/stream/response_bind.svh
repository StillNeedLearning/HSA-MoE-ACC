// Three passive copies. The job has only one real step left at the fork.
// The two 64-step estimates below describe hypothetical continuations.
wire scale_tap=(t==first_t) && q_active;
wire accept_scale_a=scale_tap && bus_done[0];
wire accept_scale_w=scale_tap && bus_done[1];
wire accept_scale_b=scale_tap && bus_done[2];
wire invalid_scale=(accept_scale_a && (a_out[39:32]!=0 || a_out[31:0]!=q_scale_addr)) ||
                   (accept_scale_w && (w_out[143:128]!=16'h000f || !w_out[144])) ||
                   (accept_scale_b && sim_resp!=0);
wire sample_step=verify_on && audit_addr==0;
wire [15:0] step_time=t3-t0;
always @(posedge clk)if(!rst)begin
 if(accept_scale_a || accept_scale_w || accept_scale_b)
   $display("SWATCH h=%0d tick=%0d a=%0d w=%0d b=%0d bad=%0d",qh,tick,accept_scale_a,accept_scale_w,accept_scale_b,invalid_scale);
 if(sample_step && (t3-t0>65535 || t3<=t0 || !e_idle || e_dirty || e_failure))$fatal(1,"step not public");
end
for(genvar m=0;m<3;m=m+1)begin: response_control
 wire advice,failed;
 wire [1:0] op;
 wire [6:0] price;
 wire [19:0] observed;
 wire [2:0] samples;
 wire [7:0] low,high;
 response_advisor monitor(.clk(clk),.rst(rst),.a(accept_scale_a),.w(accept_scale_w),
   .b(accept_scale_b),.bad_transaction(invalid_scale),.end_step(sample_step),.duration(step_time),
   .remaining(m==0 ? 16'd1 : 16'd64),.restore(m==2),.exclusive(1'b1),.every_step(1'b1),
   .clean(e_idle && !e_dirty && !e_failure),.work_known(1'b1),.relevant(1'b1),
   .fifo_ok(1'b1),.space_ok(1'b1),.grouped_ok(1'b1),.valid(advice),.action(op),.minimum(price),
   .observed(observed),.responses(samples),.shortest(low),.longest(high),.invalid(failed));
 always @(posedge clk)if(!rst)begin
   if(failed)$fatal(1,"scale monitor rejected valid traffic");
   if(advice)begin
     if(t!=first_t+15 || samples!=4)$fatal(1,"window decision time");
     $display("WATCH_RESULT t=%0d m=%0d samples=%0d lo=%0d hi=%0d seen=%0d threshold=%0d choice=%0d",
          t,m,samples,low,high,observed,price,op);
   end
 end
end
