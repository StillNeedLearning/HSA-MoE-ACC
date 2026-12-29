// Synthesizable, single-layer V data path for the laboratory. Build vcombine
// with WITH_STACK and WITH_SCAN_FLUSH. The scheduler still owns the window,
// routes scale traffic, tracks issued/complete bursts and handles recovery.
// It must exclude new commands from the start of a scan until commit.
// One FIFO, no storage or throughput assumptions about the rest of the TPU.
module v_transport #(parameter integer GROUP=16, ENABLE_SCAN=1, READ_POLICY=2, REGISTER_ROUTE=0)(
 input wire clk,rst,
 input wire q_start,authorized,other_idle,input wire [2:0] layer,
 input wire [1:0] head,input wire [7:0] slot,
 input wire scale_posted,scale_reply,input wire [1:0] scale_resp,
 input wire fill_valid,input wire [127:0] fill_data,output wire fill_ready,
 output wire admit,head_idle,data_visible,external_idle,
 output wire boundary,dirty,fault,
 input wire read_on,launch,input wire [2:0] policy,input wire [3:0] credit,
 input wire [8:0] requests,input wire [7:0] issued,limit,complete,
 input wire ar_ready,r_present,output wire issue,output wire [2:0] lead,
 input wire ri_valid,output wire ri_ready,input wire [12:0] r_word,input wire [127:0] ri_data,
 output wire out_valid,input wire out_ready,output wire [127:0] out_data,
 input wire flush,output wire flush_ready,
 input wire scan,arm,commit,output wire scan_done,scan_failed,
 output wire aw_valid,input wire aw_ready,output wire [16:0] aw_addr,
 output wire w_valid,input wire w_ready,output wire [127:0] w_data,output wire [15:0] w_mask,
 input wire b_valid,output wire b_ready,input wire [1:0] b_resp
);
 wire held,filled,draining,packing,cache_bad,guard_bad,raw_idle;
 wire [15:0] dirty_mask,forward_mask;
 wire [127:0] merged;
 wire ca,cw,cb,qa,qw,qb,qr,qdone,qbad;
 wire [16:0] a0,a1;
 wire [127:0] d0,d1;
 wire [15:0] m0,m1;
 wire fifo_ready,can_flush;
 wire using_queue=ENABLE_SCAN && scan;
 reg scan_pending;
 // The queue cannot issue until after arm, and is empty on the commit
 // edge. Its registered pending bit can therefore select all bus payloads
 // without routing today's combinational admission logic to every bit.
 wire route_queue=REGISTER_ROUTE ? scan_pending : using_queue;
 // In wc_window an arm always has read_on, and commit always has
 // scan_pending. Do not feed the full owner decision back through
 // admission or the serial enable. The registered bit covers the drain.
 wire scan_reserved=(REGISTER_ROUTE>=2) ? read_on || scan_pending :
                       using_queue || scan_pending;
 wire guard_occupied=read_on || draining || flush || scan_reserved ||
                      ((REGISTER_ROUTE<2) && ENABLE_SCAN && commit);
 wire start_queue=arm && using_queue && can_flush && !scan_pending;
 // A previous queue's sticky done must never release a later dirty group.
 always @(posedge clk)begin
    if(rst || commit)scan_pending<=0;
    else if(start_queue)scan_pending<=1;
 end
 wire can_forward=!route_queue || !(|forward_mask) || qr;
 wire forward_ready=read_on && fifo_ready && can_forward;
 wire save_word=route_queue && read_on && fifo_ready && held && (|forward_mask);
 reg [12:0] word_q;
 reg [6:0] level;
 wire push=ri_valid && ri_ready;
 wire pop=out_valid && out_ready;
 always @(posedge clk)begin
    if(rst)begin level<=0;word_q<=0;end
    else begin
       if(push)word_q<=r_word;
       case({push,pop})
          2'b10:level<=level+1'b1;
          2'b01:level<=level-1'b1;
          default:level<=level;
       endcase
    end
 end
 assign fault=cache_bad || guard_bad;
 assign flush_ready=can_flush && !scan_reserved;
 assign scan_done=ENABLE_SCAN && scan_pending && qdone;
 assign scan_failed=ENABLE_SCAN && scan_pending && qbad;
 assign aw_valid=route_queue ? qa : ca;
 assign aw_addr=route_queue ? a1 : a0;
 assign w_valid=route_queue ? qw : cw;
 assign w_data=route_queue ? d1 : d0;
 assign w_mask=route_queue ? m1 : m0;
 assign b_ready=route_queue ? qb : cb;
 vcombine #(.GROUP(GROUP),.BANKS(4)) storage(
   .clk(clk),.rst(rst),.packing_busy(packing),
   .scan_complete(ENABLE_SCAN && commit),
   .scan_failure(scan_failed || !scan_done || read_on || using_queue),
   .fill_valid(fill_valid),.fill_ready(fill_ready),.fill_data(fill_data),.slot(slot),
   .filled(filled),.boundary(boundary),.dirty(dirty),.dirty_mask(dirty_mask),
   .ri_valid(ri_valid),.ri_ready(ri_ready),.ri_data(ri_data),.r_word(r_word),
   .ro_valid(held),.ro_ready(forward_ready),.ro_data(merged),.ro_mask(forward_mask),
   .flush(flush && !scan_reserved),.flush_ready(can_flush),.draining(draining),
   .wr_idle(raw_idle),.fault(cache_bad),
   .aw_valid(ca),.aw_ready(aw_ready && !route_queue),.aw_addr(a0),
   .w_valid(cw),.w_ready(w_ready && !route_queue),.w_data(d0),.w_mask(m0),
   .b_valid(b_valid && !route_queue),.b_ready(cb),.b_resp(b_resp));
 qst_guard #(.PUBLISH_EACH(REGISTER_ROUTE==6)) completion(
   .clk(clk),.rst(rst),.start(q_start),.authorized(authorized),
   .occupied(guard_occupied),
   .at_boundary(boundary),.dirty(dirty),.layer(layer),.head(head),.slot(slot),
   .local_accept(fill_valid && fill_ready),.packing(packing),.token_stored(filled),
   .scale_accept(scale_posted),.scale_reply(scale_reply),.scale_status(scale_resp),
   .cache_idle(raw_idle),.other_idle(other_idle),.cache_fault(cache_bad),.admit(admit),
   .head_idle(head_idle),.data_visible(data_visible),.external_idle(external_idle),.fault(guard_bad));
 flush_queue batch(
   .clk(clk),.rst(rst),.arm(start_queue),.column(slot[7:4]),.dirty(dirty_mask),.log_batch(3'd3),
   .iv(save_word),.ir(qr),.word_index(word_q),.data(merged),.av(qa),.ar(aw_ready && route_queue),
   .addr(a1),.wv(qw),.wr(w_ready && route_queue),.wd(d1),.mask(m1),
   .bv(b_valid && route_queue),.br(qb),.resp(b_resp),.done(qdone),.failed(qbad),.level());
 fifo4k fifo(clk,rst,held && read_on && can_forward,fifo_ready,merged,out_valid,out_ready,out_data);
 lookahead #(.BUDGET(READ_POLICY)) prefetch(
`ifdef SHARING_HINT
   .peer_transfer(1'b0),
`endif
   .clk(clk),.rst(rst),.launch(launch),.active(read_on),.mode(policy),.credit(credit),
   .requests(requests),.issued(issued),.limit(limit),.complete(complete),.level(level),
   .have(out_valid),.consumer_ready(out_ready),.r_valid(r_present),.ar_ready(ar_ready),
   .issue(issue),.ahead(lead));
endmodule
