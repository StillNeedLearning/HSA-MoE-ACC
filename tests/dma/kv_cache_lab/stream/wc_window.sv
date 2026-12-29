// One session, one L4-shaped V window. External control routes QST and scale
// writes, owns the physical range and issues only a complete ordered scan.
// The owner holds authorization, layer, slot and base through the last beat.
// On fault, the supervisor isolates the window and drains or discards old
// traffic before reset. This is not an AXI interconnect or a recovery engine.
module wc_window #(parameter integer GROUP=16, REGISTER_ROUTE=0, LOCKED_INPUT=0)(
 input wire clk,rst,authorized,other_idle,
`ifdef WINDOW_POLICY
 input wire [2:0] policy,input wire other_transfer,output wire [2:0] extra_ahead,
`endif
 input wire [31:0] base_addr,input wire [2:0] layer,input wire [1:0] head,input wire [7:0] slot,
 input wire q_start,scale_posted,scale_reply,input wire [1:0] scale_resp,
 input wire fill_valid,input wire [127:0] fill_data,output wire fill_ready,
 output wire admit,head_idle,visible,public_idle,dirty,boundary,fault,
 input wire start_window,read_on,fence_at_end,abort_window,input wire [3:0] credit,
 input wire row_req,ar_ready,output wire ar_valid,output wire [31:0] ar_addr,
 input wire iv,output wire ir,input wire [127:0] idata,input wire last,input wire [1:0] read_resp,
 output wire ov,input wire ordy,output wire [127:0] odata,
 input wire serial_flush,output wire serial_ready,
 output wire aw_valid,input wire aw_ready,output wire [31:0] aw_addr,
 output wire w_valid,input wire w_ready,output wire [127:0] w_data,output wire [15:0] w_mask,
 input wire b_valid,output wire b_ready,input wire [1:0] b_resp,
 output wire active,scan,commit
);
 reg [31:0] pinned_base;
 reg pinned,rejected;
 reg [13:0] received;
 wire legal=base_addr[7:0]==0 && base_addr<=32'hfffe0000;
 wire match_base;
 // LOCKED_INPUT is only for v_endpoint's internal write-once register.
 // That wrapper validates the entire V plus scale interval on config.
 // Standalone ports must continue checking an externally mutable base.
 generate if(LOCKED_INPUT)begin: locked
   assign match_base=1'b1;
`ifndef SYNTHESIS
   always @(posedge clk)if(!rst && (authorized || pinned))begin
     if(legal!==1'b1 || (pinned && base_addr!==pinned_base))
         $fatal(1,"locked V base violated");
   end
`endif
 end else if(REGISTER_ROUTE>=3)begin: grouped_compare
   // Preserve the full 32-bit check. A pinned base has already passed
   // the range check. Check the 24 high bits in eight 6-input LUTs;
   // the low eight must always be zero, even after admission.
   (* keep="true" *) wire [7:0] equal_chunk;
   for(genvar j=0;j<8;j=j+1)
     assign equal_chunk[j]=base_addr[8+3*j+:3]==pinned_base[8+3*j+:3];
   wire aligned=base_addr[7:0]==0;
   wire in_range=!(&base_addr[31:17]) || !(|base_addr[16:8]);
   assign match_base=aligned && (pinned ? (&equal_chunk) : in_range);
 end else begin: combined_compare
   assign match_base=legal && (!pinned || base_addr==pinned_base);
 end endgenerate
 wire guarded,heading,local_visible,cache_idle,cache_error,owner_error,owner_busy,release_ok;
 wire pending_failed,pending_done,arm_queue,denied,can_flush,space;
 wire [16:0] local_addr;
 wire safe=authorized && match_base && !rejected && !abort_window && !owner_error;
 wire allow_start=safe && local_visible && dirty && pinned && !active && !owner_busy &&
                  read_on && !serial_flush && credit>0 && credit<=8;
 wire launch=start_window && allow_start;
 // Route 6 is the forced-publication build. The owner cannot ask it to
 // carry a dirty row into the next step, even if fence_at_end is low.
 wire begin_batch=launch && (REGISTER_ROUTE==6 || boundary || fence_at_end);
 wire stop=(start_window && !allow_start) || (pinned && !match_base) ||
           ((active || owner_busy) && (!authorized || abort_window));
 wire acquire=iv && ir;
 wire consume=ov && ordy;
 wire malformed=acquire && (last!=(&received[3:0]) || read_resp!=0 || received[13]);
 assign fault=rejected || cache_error || owner_error || denied || pending_failed;
 assign admit=guarded && safe && !fault;
 assign head_idle=heading && !fault;
 assign visible=local_visible && !fault;
 // begin_batch implies start_window. When !start_window, publish is
 // cache_idle && !owner_busy && !dirty plus errors already in fault.
 // Avoid sending the whole admission cone back to the external fence.
 wire idle_candidate=REGISTER_ROUTE>=4 ? (cache_idle && !owner_busy && !dirty) : release_ok;
 assign public_idle=idle_candidate && !fault && !active && !start_window;
`ifndef SYNTHESIS
 if(REGISTER_ROUTE>=4)begin: check_release
   always @(posedge clk)if(!rst && (public_idle!==(release_ok && !fault && !active && !start_window)))
     $fatal(1,"release comparison changed at edge");
 end
`endif
 // Every admitted base is aligned to 256 bytes.
 assign aw_addr=REGISTER_ROUTE ? {pinned_base[31:8]+{15'd0,local_addr[16:8]},local_addr[7:0]} :
                 pinned_base+{15'd0,local_addr};
 assign ir=active && read_on && space;
 assign serial_ready=can_flush && !active && !start_window && !read_on &&
                     !owner_busy && !fault && safe;
 always @(posedge clk)begin
   if(rst)begin pinned<=0;pinned_base<=0;rejected<=0;received<=0;end
   else begin
     if(public_idle)pinned<=0;
     if(q_start && admit && !pinned)begin pinned<=1;pinned_base<=base_addr;end
     if(stop || malformed)rejected<=1;
     if(launch)received<=0;
     else if(acquire)received<=received+1'b1;
   end
 end
 window_issue issue(.clk(clk),.rst(rst),.arm(launch),.authorized(safe),.grouped(1'b0),
`ifdef WINDOW_POLICY
   .policy(policy),.other_transfer(other_transfer),.extra_ahead(extra_ahead),
   .have(ov),.can_take(ordy),.r_present(iv),
`endif
   .base_addr(pinned_base),.credit(credit),.row_req(row_req),.in_beat(acquire),
   .out_beat(consume),.ar_ready(ar_ready),.ar_valid(ar_valid),.ar_addr(ar_addr),
   .active(active),.denied(denied));
 scan_owner owner(.clk(clk),.rst(rst),.request(begin_batch),.allowed(authorized && match_base),
   .visible(local_visible),.dirty(dirty),.release_request(begin_batch),.read_on(read_on),
   .read_take(acquire),.word_index(received[12:0]),.consume(consume),.queue_done(pending_done),
   .queue_failed(pending_failed),.transport_error(cache_error || rejected),.abort_scan(abort_window),
   .external_idle(cache_idle),.arm(arm_queue),.scan(scan),.commit(commit),.publish(release_ok),
   .busy(owner_busy),.failed(owner_error));
 v_transport #(.GROUP(GROUP),.REGISTER_ROUTE(REGISTER_ROUTE)) path(
   .clk(clk),.rst(rst),.q_start(q_start),.authorized(safe),.other_idle(other_idle),
   .layer(layer),.head(head),.slot(slot),.scale_posted(scale_posted),.scale_reply(scale_reply),
   .scale_resp(scale_resp),.fill_valid(fill_valid),.fill_data(fill_data),.fill_ready(fill_ready),
   .admit(guarded),.head_idle(heading),.data_visible(local_visible),.external_idle(cache_idle),
   .boundary(boundary),.dirty(dirty),.fault(cache_error),
   .read_on(read_on),.launch(start_window),.policy(3'b0),.credit(4'b0),.requests(9'b0),
   .issued(8'b0),.limit(8'b0),.complete(8'b0),.ar_ready(ar_ready),.r_present(iv),
   .issue(),.lead(),.ri_valid(iv && active && read_on),.ri_ready(space),.r_word(received[12:0]),
   .ri_data(idata),.out_valid(ov),.out_ready(ordy),.out_data(odata),
   .flush(serial_flush && serial_ready),.flush_ready(can_flush),.scan(scan),.arm(arm_queue),
   .commit(commit),.scan_done(pending_done),.scan_failed(pending_failed),
   .aw_valid(aw_valid),.aw_ready(aw_ready),.aw_addr(local_addr),
   .w_valid(w_valid),.w_ready(w_ready),.w_data(w_data),.w_mask(w_mask),
   .b_valid(b_valid),.b_ready(b_ready),.b_resp(b_resp));
endmodule

// Control: same address lookahead, ordinary 1 KiB FIFO, no V writeback.
module fifo_reader(
 input wire clk,rst,arm,authorized,input wire [31:0] base_addr,input wire [3:0] credit,
 input wire row_req,ar_ready,output wire ar_valid,output wire [31:0] ar_addr,
 input wire iv,output wire ir,input wire [127:0] idata,
 output wire ov,input wire ordy,output wire [127:0] odata,
 output wire active,denied
);
 wire space;
 assign ir=active && space;
 window_issue issue(.clk(clk),.rst(rst),.arm(arm),.authorized(authorized),.grouped(1'b0),
`ifdef WINDOW_POLICY
   .policy(3'd4),.other_transfer(1'b0),.extra_ahead(),
   .have(ov),.can_take(ordy),.r_present(iv),
`endif
   .base_addr(base_addr),.credit(credit),.row_req(row_req),.in_beat(iv && ir),
   .out_beat(ov && ordy),.ar_ready(ar_ready),.ar_valid(ar_valid),.ar_addr(ar_addr),
   .active(active),.denied(denied));
 fifo4k data(clk,rst,iv && active,space,idata,ov,ordy,odata);
endmodule
