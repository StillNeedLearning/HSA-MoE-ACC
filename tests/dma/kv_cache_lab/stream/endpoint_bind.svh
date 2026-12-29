// Monitor the same upstream QST source, MXU requests and stall signals at
// the matched endpoint boundary. Check physical addresses on VALID cycles.
integer damage=0;
initial if(!$value$plusargs("damage=%d",damage))damage=0;
`ifdef READ_PAGES
integer page_half,page_spacing;
reg waiting_second=0;
initial begin
 if(!$value$plusargs("half=%d",page_half) || page_half<0 || page_half>1 ||
    !$value$plusargs("spacing=%d",page_spacing) || (page_spacing!=0 && page_spacing!=24))
    $fatal(1,"need layout and AR service");
 $display("PAGE_SETUP half=%0d spacing=%0d",page_half,page_spacing);
end
wire [31:0] END_BASE=page_half ? 32'h23450080 : 32'h23450100;
wire raw_rlast,restored_last;
`else
localparam [31:0] END_BASE=32'h23450100;
`endif
localparam integer END_MODE=`V_END_MODE;
`ifdef WITH_TILE
localparam integer END_ROLL=`TILE_ROLL;
`ifdef TILE_SLACK
localparam integer END_EXTRA=`TILE_SLACK;
`else
localparam integer END_EXTRA=0;
`endif
`else
localparam integer END_ROLL=1;
localparam integer END_EXTRA=4;
`endif
wire e_cfg,e_grant,e_done,e_admit,e_ar,e_ir,e_ov,e_sr,e_aw,e_w,e_b,e_active;
wire e_visible,e_dirty,e_idle,e_failure;
wire [31:0] e_addr,e_wa;
`ifdef PER_HEAD_LAYOUT
// Only the external memory model decodes physical addresses back to its
// separate V and scale arrays. The AXI capture keeps the physical values.
function automatic [31:0] unpack_region(input [31:0] addr);
 integer h,r;
 begin
   h=(addr-END_BASE)/67584;
   r=(addr-END_BASE)%67584;
   if(addr<END_BASE || h>=4 || r<33792)unpack_region=32'hffffffff;
   else if(r<66560)unpack_region=h*32768+r-33792;
   else unpack_region=131072+h*1024+r-66560;
 end
endfunction
wire [39:0] phys_aw,phys_ar;
wire [31:0] checked_wa=unpack_region(e_wa);
wire [31:0] checked_ra=unpack_region(e_addr);
initial begin
`ifdef READ_PAGES
 #1;
`endif
 $display("PER_HEAD base=%0d stride=67584 vt=33792 vs=66560",END_BASE);
end
`else
wire [31:0] checked_wa=e_wa-END_BASE;
wire [31:0] checked_ra=e_addr-END_BASE;
`endif
wire [127:0] e_out,e_wdata;
wire [15:0] e_mask;
wire e_bad_start=damage==2 && q_start && qh==1;
wire e_bad_scale=damage==3 && q_req && q_is_scale && q_active;
wire e_bad_code=damage==4 && q_req && !q_is_scale && q_active && q_codes==1;
wire e_bad_reply=damage==5 && q_active && ack==0 && bvo && bok;
wire e_bad_last=damage==8 && bvo && bok &&
                  (wc ? (!q_active && ack==511) : q_active && qh==3 && ack==q_external-1);
wire e_bad_r=damage==7 && read_on && rg==15 && rready && rvalid;
wire e_lost=damage==6 && arm_chain;
wire e_input=rvalid && permit && read_on;
`ifdef SHORT_RELEASE
`ifdef FIXED_FENCE
initial $display("RELEASE route=6");
localparam integer V_ROUTE=6;
`elsif TEST_BOUND
initial $display("RELEASE route=5");
localparam integer V_ROUTE=5;
`else
initial $display("RELEASE route=4");
localparam integer V_ROUTE=4;
`endif
`else
localparam integer V_ROUTE=3;
`endif
`ifdef RUNTIME_FIFO
`include "runtime_bind.svh"
wire mode_disagrees=variant!=measured_mode && !verify_on && !e_cfg;
`ifdef SHORT_IDLE_PATH
initial $display("QUIET checks=1");
localparam integer FAST_IDLE=1;
`else
localparam integer FAST_IDLE=0;
`endif
runtime_pair #(.GROUP(GROUP),.WINDOW_ROUTE(V_ROUTE),.SENSE(WATCH_FOR),.SHORT_IDLE(FAST_IDLE)) endpoint(
`ifdef STEP_RECHECK
 .rule(rule_select),.tap_offset(a_out[31:0]),.tap_mask(w_out[143:128]),
 .tap_single(a_out[39:32]==0),.tap_last(w_out[144]),.tap_response(sim_resp),
 .take_a(sampled_a),.take_w(sampled_w),.take_b(sampled_b),
`endif
 .cfg_observe(monitoring),.cfg_fifo(runtime_case==2),
 .sample_a(scale_aw),.sample_w(scale_w),.sample_b(scale_b),.bad_sample(invalid_sample),
 .end_step(step_capture),.duration(duration),.remaining(remaining_steps),.every_step(1'b1),
 .work_known(1'b1),.relevant(1'b1),.fifo_ok(release_command),
 .use_fifo(use_fifo),.advice(decision_ok),.applied(apply_fifo),.watch_error(watch_fault),.choice(action),
 .observed(watch_time),.samples(watch_count),.shortest(observed_lo),.longest(observed_hi),
`else
wire [31:0] measured_mode=END_MODE;
wire mode_disagrees=variant!=END_MODE;
wire withdraw=1'b0;
`ifdef PER_HEAD_LAYOUT
`ifdef HEAD_ADDR_REG
localparam integer HEAD_CAPTURE=1;
initial $display("HEAD_PORT rs=1");
// The internal connections below feed the passive, pre-slice monitors.
assign phys_aw[39:32]=8'd0;
`ifndef READ_PAGES
assign phys_ar[39:32]=8'd15;
`endif
assign e_wa=endpoint.mapped_w;assign e_addr=endpoint.mapped_r;
assign e_ar=endpoint.pre_ar;assign e_aw=endpoint.pre_aw;
assign arr=endpoint.pre_arr;assign ardi=endpoint.pre_awr;
`else
localparam integer HEAD_CAPTURE=0;
`endif
`ifdef READ_PAGES
head_window #(.MODE(END_MODE),.GROUP(GROUP),.WINDOW_ROUTE(V_ROUTE),.REGISTER_ADDR(HEAD_CAPTURE),.PAGES(1)) endpoint(
 .ar_len(phys_ar[39:32]),.logical_last(restored_last),
`else
head_window #(.MODE(END_MODE),.GROUP(GROUP),.WINDOW_ROUTE(V_ROUTE),.REGISTER_ADDR(HEAD_CAPTURE)) endpoint(
`endif
`else
v_endpoint #(.MODE(END_MODE),.GROUP(GROUP),.ROLL(END_ROLL),.WINDOW_ROUTE(V_ROUTE),.INGRESS(SMALL_SLOTS),
             .B_EXTRA(END_EXTRA)) endpoint(
`endif
`endif
`ifdef WINDOW_POLICY
 .read_policy(window_policy[2:0]),.other_transfer(peer_transfer),.extra_ahead(endpoint_lead),
`endif
 .clk(clk),.rst(rst),.cfg_valid(1'b1),.cfg_ready(e_cfg),
`ifdef READ_PAGES
 .cfg_base(damage==1 ? END_BASE+32'd64 : END_BASE),
`elsif PER_HEAD_LAYOUT
 .cfg_base(damage==1 ? END_BASE+32'd128 : END_BASE),
`elsif TEST_BOUND
 // Exercise attempts to rebind after configuration, including unaligned
 // addresses. Both paths must ignore them until the next system reset.
 .cfg_base(damage==1 ? 32'hfffdf100 : (rst || e_cfg) ? END_BASE : (cyc[0] ? 32'h12345678 : 32'hfffff000)),
`else
 .cfg_base(damage==1 ? 32'hfffdf100 : END_BASE),
`endif
 .authorized(!e_lost && !withdraw),.other_idle(!write_on && !q_active),
 .layer(3'd1),.head(e_bad_start ? 2'd2 : qh[1:0]),.slot(slot[7:0]),
 .q_start(q_start),.q_active(q_active),.q_want(q_want),.q_req(q_req),.q_we(q_we),
 .q_addr(e_bad_code ? q_addr^32'd4 : q_addr),.q_data(q_data),.q_be(e_bad_scale ? 16'hffff : q_be),
 .q_grant(e_grant),.head_idle(e_done),.admit(e_admit),
 .start_window(arm_chain),.read_on(read_on),
`ifdef FIXED_FENCE
 // The reference requests per-step publication. The strict endpoint must
 // enforce the same contract even when the external hint is held low.
 .fence_at_end(1'b0),
`else
 .fence_at_end(need_fence),
`endif
 .abort_window(1'b0),.credit(credit[3:0]),.row_req(req),
`ifdef HEAD_ADDR_REG
 .ar_ready(arok),.ar_valid(arvo),.ar_addr(phys_ar[31:0]),
`else
 .ar_ready(arr),.ar_valid(e_ar),.ar_addr(e_addr),
`endif
`ifdef READ_PAGES
 .iv(e_input),.ir(e_ir),.idata(rdata[127:0]),.last(raw_rlast),.read_resp(e_bad_r ? 2'b10 : rdata[130:129]),
`else
 .iv(e_input),.ir(e_ir),.idata(rdata[127:0]),.last(rdata[128]),.read_resp(e_bad_r ? 2'b10 : rdata[130:129]),
`endif
 .ov(e_ov),.ordy(ordy),.odata(e_out),.serial_flush(flush),.serial_ready(e_sr),
`ifdef HEAD_ADDR_REG
 .aw_valid(avo),.aw_ready(aok),.aw_addr(phys_aw[31:0]),
`else
 .aw_valid(e_aw),.aw_ready(ardi),.aw_addr(e_wa),
`endif
 .w_valid(e_w),.w_ready(wrdi),.w_data(e_wdata),.w_mask(e_mask),
 .b_valid(bvo && bok),.b_ready(e_b),.b_resp(e_bad_reply || e_bad_last ? 2'b10 : resp),
 .active(e_active),.visible(e_visible),.dirty(e_dirty),.public_idle(e_idle),.fault(e_failure));
integer e_a=0,e_d=0,e_c=0,e_n=0,e_r=0,e_o=0,e_q=0,e_f=0,e_h=0;
reg e_injected=0;
always @(posedge clk)if(!rst)begin
 if(e_aw && ardi)e_a<=e_a+1;
 if(e_w && wrdi)e_d<=e_d+1;
 if(e_b && bvo && bok)e_c<=e_c+1;
 if(e_ar && arr)e_n<=e_n+1;
 if(e_input && e_ir)e_r<=e_r+1;
 if(e_ov && ordy)e_o<=e_o+1;
 if(q_active && q_req)e_q<=e_q+1;
 if(q_active && q_want && !e_grant)e_f<=e_f+1;
 if(q_start)e_h<=e_h+1;
 if(damage)begin
   if((e_cfg && damage==1) || e_bad_start || e_bad_scale || e_bad_code ||
      e_bad_reply || e_lost || e_bad_r || e_bad_last)e_injected<=1;
   if(e_failure)begin
     if(!e_injected || e_admit || e_idle || e_done || e_visible ||
        ((damage<=6 || (damage==8 && !wc)) && e_n!=0))
        $fatal(1,"wrong failure timing");
     $fatal(1,"EXPECTED_ENDPOINT_FAULT mode=%0d reason=%0d ar=%0d received=%0d b=%0d published=0",END_MODE,damage,e_n,e_r,e_c);
   end
   if(e_injected || verify_on)$fatal(1,"endpoint failure not detected");
 end else begin
   if(mode_disagrees || e_failure || (q_start && !e_admit) ||
      (q_active && (e_grant!==q_gnt || e_done!==q_idle)) ||
      (q_active && e_idle) || (read_on && (!e_visible || e_idle)))
     $fatal(1,"endpoint control t=%d cycle=%d h=%d q=%b gr=%b/%b idle=%b/%b visible=%b pub=%b fault=%b codes=%d scales=%d",
        t,cyc,qh,q_start,e_grant,q_gnt,e_done,q_idle,e_visible,e_idle,e_failure,q_codes,q_scales);
   if(e_aw!==av || e_w!==wv || (av && checked_wa!==wa_in) ||
      (wv && {e_mask,e_wdata}!=={mask,bytes_in}) || (bvo && (e_b && bok)!==accept_b))
     $fatal(1,"endpoint write t=%d c=%d aw=%b/%b wa=%h/%h w=%b/%b b=%b/%b",t,cyc,e_aw,av,e_wa,END_BASE+wa_in,e_w,wv,e_b,accept_b);
   if(e_ar!==arv || (arv && checked_ra!==ara) || (e_ir && e_input)!==(rvalid && rready) ||
      e_ov!==ov || (ov && e_out!==od) || e_active!==chain_active)
     $fatal(1,"endpoint read t=%d cycle=%d",t,cyc);
   if(verify_on && audit_addr==0)begin
     if(e_a!=ack+q_v_aw+4 || e_a!=e_d || e_d!=e_c || e_h!=4 || e_q!=q_v_aw+q_local_beats+4 ||
        e_n!=512 || e_r!=8192 || e_o!=8192 || e_f!=q_freezes || e_active || !e_visible ||
        e_idle!==(wc ? wr_idle : 1'b1) || e_dirty!==(wc && dirty))
        $fatal(1,"endpoint accounting");
     $display("ENDPOINT t=%0d mode=%0d roll=%0d group=%0d base=%0d starts=%0d accepted=%0d pauses=%0d aw=%0d w=%0d b=%0d ar=%0d received=%0d sent=%0d visible=%0d published=%0d",
        t,measured_mode,END_ROLL,GROUP,END_BASE,e_h,e_q,e_f,e_a,e_d,e_c,e_n,e_r,e_o,e_visible,e_idle);
     e_a<=0;e_d<=0;e_c<=0;e_h<=0;e_q<=0;e_n<=0;e_r<=0;e_o<=0;e_f<=0;
   end
 end
end
