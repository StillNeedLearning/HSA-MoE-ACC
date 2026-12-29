// Clock charging and cross-checks for ordered, repeated same-layout choices.
// Only the synthetic memory model consumes service.hex. No delay input
// connects to the observer or owner. Veto controls are external permissions.
localparam integer WATCH_FOR=1;
integer runtime_case,paid=0,choice_count=0,applied_count=0;
reg [15:0] service[0:143];
initial begin
 if(!$value$plusargs("router=%d",runtime_case) || runtime_case<0 || runtime_case>5)
    $fatal(1,"invalid recheck rule");
 $readmemh("service.hex",service);
 $display("STEP_CHOICE rule=%0d",runtime_case);
end
wire monitoring=runtime_case!=0 && runtime_case!=2;
wire [1:0] rule_select=runtime_case>2 ? runtime_case-2 : 0;
wire [15:0] environment_word=service[t-first_t];
wire use_fifo,decision_ok,apply_fifo,watch_fault,sampled_a,sampled_w,sampled_b;
wire [1:0] action;
wire [19:0] watch_time;
wire [2:0] watch_count;
wire [7:0] observed_lo,observed_hi;
wire scale_aw=avo && aok;
wire scale_w=wvo && wok;
wire scale_b=bv && bready;
wire invalid_sample=environment_word[10] && q_start && qh==2;
wire step_capture=verify_on && audit_addr==0;
wire [15:0] remaining_steps=first_t+count-t-1;
wire [15:0] duration=t3-t0;
wire [31:0] measured_mode=use_fifo ? 4 : 6;
wire withdraw=environment_word[8] && decision_ok;
wire release_command=!(environment_word[9] && decision_ok);
wire check_now=monitoring && (rule_select!=0 || t==first_t);
wire charge_now=check_now && remaining_steps!=0;
reg should_match=0,wanted_fifo=0;
integer before_change,previous_checks=0;
// The testbench's independent per-QST counters are not connected to
// step_choice. They give a reference for every first handshake.
always @(posedge clk)begin
 if(rst)begin
    should_match<=0;choice_count<=0;applied_count<=0;
 end else begin
`ifdef TEST_BOUND
    if(!damage && !e_cfg && (endpoint.engines[0].path.base!==END_BASE ||
       endpoint.engines[1].path.base!==END_BASE))$fatal(1,"changed base after binding");
`endif
    if(q_active && check_now && (sampled_a!==(scale_aw && awgot==0) ||
          sampled_w!==(scale_w && wgot==0) || sampled_b!==(scale_b && bout==0)))
       $fatal(1,"mis-tagged scale t=%0d h=%0d",t,qh);
    if(sampled_a || sampled_w || sampled_b)begin
       if(!check_now || !q_active || (sampled_a && (a_out[39:32]!=0 || a_out[31:4]!=q_scale_addr[31:4])) ||
         (sampled_w && (w_out[143:128]!=(16'h000f<<(q_scale_addr%16)) || !w_out[144])) ||
         (sampled_b && sim_resp!=0))$fatal(1,"invalid scale handshake");
       $display("SCALE_TAP t=%0d h=%0d tick=%0d a=%0d w=%0d b=%0d",t,qh,tick,sampled_a,sampled_w,sampled_b);
    end
    if(q_start && (variant!=measured_mode || decision_ok || q_cmd.w7!=(use_fifo ? 256 : 1)))
       $fatal(1,"wrong QST owner");
    if(step_capture)begin
       if(!e_idle || e_dirty || e_failure || t3<=t0 || t3-t0>65535 ||
          environment_word[7:0]!==delay_b[7:0] || (check_now && watch_count!==4))
          $fatal(1,"not an eligible boundary");
       $display("PUBLIC t=%0d cycles=%0d paid=%0d route=%0d",t,offset,paid,measured_mode);
    end
    if(decision_ok)begin
       if(!charge_now || cyc!=t3+1 || watch_count!=4 || !e_idle || e_dirty || e_failure ||
          !verify_on || action==3 || watch_fault!==environment_word[10] ||
          (apply_fifo && (withdraw || !release_command || watch_fault)))$fatal(1,"invalid decision");
       choice_count<=choice_count+1;applied_count<=applied_count+apply_fifo;
       before_change<=cyc;wanted_fifo<=use_fifo^apply_fifo;should_match<=1;
       $display("CHANGE t=%0d seen=%0d low=%0d high=%0d remaining=%0d choice=%0d allowed=%0d accepted=%0d invalid=%0d",
          t,watch_time,observed_lo,observed_hi,remaining_steps,action,!withdraw && release_command,
          apply_fifo,watch_fault);
    end
    if(should_match)begin
       if(use_fifo!==wanted_fifo || cyc!=before_change+1 || cyc!=t3+2 || !e_idle || e_dirty)
          $fatal(1,"wrong next owner");
       should_match<=0;
    end
 end
end
task reissue_owner;
 begin
   if(choice_count!=previous_checks+charge_now || !e_idle || e_dirty || e_failure ||
      bvo || write_on || read_on || should_match)$fatal(1,"missing decision or dirty transfer");
   previous_checks=choice_count;
   if(charge_now)begin paid=paid+2;offset=offset+2;end
   if(remaining_steps!=0)begin
      delay_b=service[t-first_t+1][7:0];
      if(delay_b<1 || delay_b>64)$fatal(1,"bad service time");
   end
   variant=use_fifo ? 4 : 6;
   if(t==first_t+count-1)
      $display("ROUTER final=%0d paid=%0d checks=%0d changed=%0d",variant,paid,choice_count,applied_count);
 end
endtask
