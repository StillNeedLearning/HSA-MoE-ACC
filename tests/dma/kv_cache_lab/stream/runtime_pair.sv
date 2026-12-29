// Experimental single-window owner. The optional second path uses the
// SAME column image. No destination is published by a format change.
// By default it may switch ONCE, from forced-publication WC to direct FIFO.
// A separate STEP_RECHECK build permits changes both ways after a fence. The
// caller changes the next QST's address and stride according to use_fifo.
// Independent endpoints simplify verification. Do not assume shared area.
// The response monitor's a/w/b events are only for the first four scales.
module runtime_pair #(
 parameter integer GROUP=16, WINDOW_ROUTE=4, SENSE=16, SHORT_IDLE=0
)(
 input wire clk,rst,cfg_valid,input wire [31:0] cfg_base,output wire cfg_ready,
 input wire cfg_observe,cfg_fifo,
`ifdef STEP_RECHECK
 input wire [1:0] rule,input wire [31:0] tap_offset,input wire [15:0] tap_mask,
 input wire tap_single,tap_last,input wire [1:0] tap_response,
 output wire take_a,take_w,take_b,
`endif
 input wire sample_a,sample_w,sample_b,bad_sample,end_step,input wire [15:0] duration,remaining,
 input wire every_step,work_known,relevant,fifo_ok,
 output reg use_fifo,output wire advice,applied,watch_error,output wire [1:0] choice,
 output wire [19:0] observed,output wire [2:0] samples,output wire [7:0] shortest,longest,
 input wire authorized,other_idle,input wire [2:0] layer,input wire [1:0] head,input wire [7:0] slot,
 input wire q_start,q_active,q_want,q_req,q_we,input wire [31:0] q_addr,
 input wire [127:0] q_data,input wire [15:0] q_be,output wire q_grant,head_idle,admit,
 input wire start_window,read_on,fence_at_end,abort_window,input wire [3:0] credit,
 input wire row_req,ar_ready,output wire ar_valid,output wire [31:0] ar_addr,
 input wire iv,output wire ir,input wire [127:0] idata,input wire last,input wire [1:0] read_resp,
 output wire ov,input wire ordy,output wire [127:0] odata,
 input wire serial_flush,output wire serial_ready,
 output wire aw_valid,input wire aw_ready,output wire [31:0] aw_addr,
 output wire w_valid,input wire w_ready,output wire [127:0] w_data,output wire [15:0] w_mask,
 input wire b_valid,output wire b_ready,input wire [1:0] b_resp,
 output wire active,visible,dirty,public_idle,fault
);
 reg track;
 wire [1:0] set_ok,grant,head_ok,allow_cmd,av,ir_i,ov_i,flush_ok,wa_v,wd_v,br;
 wire [1:0] live,readable,modified,idle,bad;
 wire [1:0][31:0] ac,wa;
 wire [1:0][127:0] data,wd;
 wire [1:0][15:0] be;
 assign cfg_ready=&set_ok;
 assign fault=|bad;
 assign active=|live;
 assign dirty=|modified;
 assign public_idle=(&idle) && !fault && !active && !dirty;
 assign q_grant=grant[use_fifo];
 assign head_idle=head_ok[use_fifo] && !fault;
 assign visible=readable[use_fifo] && !fault;
 assign admit=allow_cmd[use_fifo] && !fault && !advice;
 assign ar_valid=av[use_fifo];
 assign ar_addr=ac[use_fifo];
 assign ir=ir_i[use_fifo];
 assign ov=ov_i[use_fifo];
 assign odata=data[use_fifo];
 assign serial_ready=flush_ok[use_fifo];
 assign aw_valid=wa_v[use_fifo];
 assign aw_addr=wa[use_fifo];
 assign w_valid=wd_v[use_fifo];
 assign w_data=wd[use_fifo];
 assign w_mask=be[use_fifo];
 assign b_ready=br[use_fifo];
 for(genvar i=0;i<2;i=i+1)begin: engines
    wire sel=(use_fifo==i);
    v_endpoint #(.MODE(i?4:6),.GROUP(GROUP),.WINDOW_ROUTE(WINDOW_ROUTE)) path(
      .clk(clk),.rst(rst),.cfg_valid(cfg_valid && cfg_ready),.cfg_ready(set_ok[i]),.cfg_base(cfg_base),
      .authorized(authorized),.other_idle(other_idle),.layer(layer),.head(head),.slot(slot),
      .q_start(sel && q_start && !advice),.q_active(sel && q_active),.q_want(sel && q_want),
      .q_req(sel && q_req),.q_we(q_we),.q_addr(q_addr),.q_data(q_data),.q_be(q_be),
      .q_grant(grant[i]),.head_idle(head_ok[i]),.admit(allow_cmd[i]),
      .start_window(sel && start_window),.read_on(sel && read_on),.fence_at_end(fence_at_end),
      .abort_window(sel && abort_window),.credit(credit),.row_req(sel && row_req),
      .ar_ready(sel && ar_ready),.ar_valid(av[i]),.ar_addr(ac[i]),
      .iv(sel && iv),.ir(ir_i[i]),.idata(idata),.last(last),.read_resp(read_resp),
      .ov(ov_i[i]),.ordy(sel && ordy),.odata(data[i]),.serial_flush(sel && serial_flush),
      .serial_ready(flush_ok[i]),.aw_valid(wa_v[i]),.aw_ready(sel && aw_ready),.aw_addr(wa[i]),
      .w_valid(wd_v[i]),.w_ready(sel && w_ready),.w_data(wd[i]),.w_mask(be[i]),
      .b_valid(sel && b_valid),.b_ready(br[i]),.b_resp(b_resp),
      .active(live[i]),.visible(readable[i]),.dirty(modified[i]),.public_idle(idle[i]),.fault(bad[i]));
 end
 // Both original-layout readers gate ar_valid with their own active.
 // public_idle implies !active for both. Do not chain the full address
 // credit subtract/compare into the public change indication again.
 wire clear_now=public_idle && other_idle && !q_active && !q_start && !read_on && !start_window &&
                !abort_window && !serial_flush && !iv && !b_valid && !q_req && !row_req &&
                (SHORT_IDLE || !ar_valid) && !aw_valid && !w_valid && !ov;
`ifndef SYNTHESIS
 if(SHORT_IDLE)begin: verify_quiet
    always @(posedge clk)if(!rst && ((!active && (|av)!==1'b0) ||
                                     (clear_now && ar_valid!==1'b0)))
       $fatal(1,"inactive reader still driving AR");
 end
`endif
`ifdef STEP_RECHECK
 wire permitted=track && clear_now && authorized && fifo_ok && every_step && work_known && relevant;
 step_choice judge(.clk(clk),.rst(rst || !track),.rule(rule),.use_fifo(use_fifo),
    .q_start(q_start),.q_active(q_active),.head(head),.slot(slot),
    .a(sample_a),.w(sample_w),.b(sample_b),.offset(tap_offset),.mask(tap_mask),
    .single_aw(tap_single),.last_w(tap_last),.response(tap_response),.bad_tap(bad_sample),
    .end_step(end_step),.duration(duration),.more(remaining!=0),.permission(permitted),
    .valid(advice),.action(choice),.observed(observed),.samples(samples),.shortest(shortest),
    .longest(longest),.invalid(watch_error),.applied(applied),.take_a(take_a),.take_w(take_w),.take_b(take_b));
`else
 response_advisor #(.SENSE(SENSE)) judge(.clk(clk),.rst(rst || !track),.a(sample_a),.w(sample_w),.b(sample_b),
    .bad_transaction(bad_sample),.end_step(end_step),.duration(duration),.remaining(remaining),
    .restore(1'b0),.exclusive(authorized),.clean(clear_now),.every_step(every_step),
    .work_known(work_known),.relevant(relevant),.fifo_ok(fifo_ok),
    .space_ok(1'b0),.grouped_ok(1'b0),.valid(advice),.action(choice),.minimum(),
    .observed(observed),.responses(samples),.shortest(shortest),.longest(longest),.invalid(watch_error));
 // Re-check irrevocable preconditions after the registered advice arrives.
 // Losing permission at that edge must leave the old owner unchanged.
 assign applied=track && !use_fifo && advice && choice==1 && !watch_error && clear_now &&
                authorized && fifo_ok && every_step && work_known && relevant && remaining!=0;
`endif
 always @(posedge clk)begin
   if(rst)begin use_fifo<=0;track<=0;end
   else if(cfg_valid && cfg_ready)begin
     use_fifo<=cfg_fifo;track<=cfg_observe && !cfg_fifo;
`ifdef STEP_RECHECK
   end else if(applied)use_fifo<=~use_fifo;
`else
   end else if(applied)use_fifo<=1;
`endif
 end
endmodule
