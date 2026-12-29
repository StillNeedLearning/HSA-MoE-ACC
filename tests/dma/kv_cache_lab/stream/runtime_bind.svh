// Wait for the real private/public distinction before allowing a decision.
// The scheduler charges TWO edges: latch duration, then check ownership
// again and select. The untimed result audit cannot hide either clock.
integer runtime_case;
`ifdef EARLY_FIFO
localparam integer WATCH_FOR=1;
integer post_delay;
initial if(!$value$plusargs("post_delay=%d",post_delay) || post_delay<1 || post_delay>64)
    $fatal(1,"missing service time after the first step");
`else
localparam integer WATCH_FOR=16;
`endif
integer paid=0,choice_count=0,applied_count=0;
initial begin
 if(!$value$plusargs("router=%d",runtime_case) || runtime_case<0 || runtime_case>4)
    $fatal(1,"invalid runtime router");
end
wire use_fifo,decision_ok,apply_fifo,watch_fault;
wire [1:0] action;
wire [19:0] watch_time;
wire [2:0] watch_count;
wire [7:0] observed_lo,observed_hi;
wire monitoring=(runtime_case==1 || runtime_case==3 || runtime_case==4);
wire measure_origin=monitoring && t==first_t && q_active;
wire scale_aw=measure_origin && avo && aok;
wire scale_w=measure_origin && wvo && wok;
wire scale_b=measure_origin && bv && bready;
wire invalid_sample=(scale_aw && (a_out[39:32]!=0 || a_out[31:0]!=q_scale_addr)) ||
        (scale_w && (w_out[143:128]!=16'h000f || !w_out[144])) ||
        (scale_b && sim_resp!=0);
wire step_capture=verify_on && audit_addr==0;
wire [15:0] remaining_steps=first_t+count-t-1;
wire [15:0] duration=t3-t0;
wire [31:0] measured_mode=use_fifo ? 4 : 6;
wire withdraw=runtime_case==3 && decision_ok;
wire release_command=runtime_case!=4 || !decision_ok;
reg should_match=0,wanted_fifo=0;
integer before_change;
always @(posedge clk)begin
 if(rst)begin
   should_match<=0;choice_count<=0;applied_count<=0;
 end else begin
   if(scale_aw || scale_w || scale_b)
     $display("OBSERVE h=%0d tick=%0d a=%0d w=%0d b=%0d bad=%0d",qh,tick,scale_aw,scale_w,scale_b,invalid_sample);
   if(watch_fault || invalid_sample)$fatal(1,"bad first scale sample");
   if(q_start && (variant!=measured_mode || decision_ok || q_cmd.w7!=(use_fifo ? 256 : 1)))
     $fatal(1,"QST did not follow the selected owner");
   if(step_capture)begin
     if(!e_idle || e_dirty || e_failure || t3<=t0 || t3-t0>65535)$fatal(1,"dirty or stalled boundary");
     $display("PUBLIC t=%0d cycles=%0d paid=%0d route=%0d",t,offset,paid,measured_mode);
   end
   if(decision_ok)begin
     if(!monitoring || t!=first_t+WATCH_FOR-1 || cyc!=t3+1 || choice_count || watch_count!=4 ||
        use_fifo || !e_idle || e_dirty || e_failure || !verify_on || action==3)
       $fatal(1,"invalid decision edge");
     choice_count<=choice_count+1;applied_count<=applied_count+apply_fifo;
     before_change<=cyc;
     wanted_fifo<=apply_fifo;should_match<=1;
     $display("ROUTE t=%0d seen=%0d low=%0d high=%0d remaining=%0d choice=%0d allowed=%0d accepted=%0d",
       t,watch_time,observed_lo,observed_hi,remaining_steps,action,!withdraw && release_command,apply_fifo);
   end
   if(should_match)begin
     if(use_fifo!==wanted_fifo || cyc!=before_change+1 || cyc!=t3+2 || !e_idle || e_dirty)
       $fatal(1,"wrong owner after decision");
     should_match<=0;
   end
 end
end
task reissue_owner;
 begin
   if(t==first_t+WATCH_FOR-1 && monitoring)begin
     if(choice_count!=1 || !e_idle || e_dirty || e_failure || applied_count!=use_fifo)
       $fatal(1,"missing decision or unsafe change");
     paid=paid+2;offset=offset+2;
   end
`ifdef EARLY_FIFO
   if(t==first_t)begin
     if(!e_idle || e_dirty || e_failure || bvo || write_on || read_on)$fatal(1,"service changed mid-step");
     delay_b=post_delay;
   end
`endif
   // This is the simulated command scheduler. The RTL selection, not the
   // configured write latency, decides what addresses the next QST uses.
   variant=use_fifo ? 4 : 6;
   if(t==first_t+count-1)
     $display("ROUTER final=%0d paid=%0d checks=%0d changed=%0d",variant,paid,choice_count,applied_count);
 end
endtask
