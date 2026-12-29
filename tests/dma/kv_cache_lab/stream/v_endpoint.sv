// Matched measurement boundary for one authorized L4 V region and four
// scales per step. MODE=4 FIFO, MODE=6 combined V, MODE=2 contiguous B.
// The caller binds one 256-byte aligned region (128 KiB plus 4 KiB) once,
// keeps the layer/slot/head stable for each QST, and owns recovery.
// q_req means the upstream quantizer actually fired, after q_grant.
// q_active spans that QST through all replies. No speculative slots.
// Single response ID, ordered reads, 16 beats per read, 1 beat per write.
// An error blocks release. The supervisor must isolate and drain the bus.
module v_endpoint #(parameter integer MODE=6,GROUP=16,ROLL=1,WINDOW_ROUTE=3,INGRESS=0,B_EXTRA=4)(
 input wire clk,rst,cfg_valid,input wire [31:0] cfg_base,output wire cfg_ready,
`ifdef WINDOW_POLICY
 input wire [2:0] read_policy,input wire other_transfer,output wire [2:0] extra_ahead,
`endif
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
 localparam integer CODES=(MODE==4)?128:8;
 reg [31:0] base;
 reg bound,poisoned,scale_seen;
 reg [7:0] codes;
 reg [3:0] pending;
 reg [2:0] own_layer;
 reg [7:0] own_slot;
 reg [1:0] own_head;
 wire local_space,can_start,done_head,available,released,internal_error;
 wire ca,cw,cb;
 wire [31:0] cwaddr;
 wire [127:0] cwdata;
 wire [15:0] cmask;
 wire qa,qw,wa_space,wd_space;
 wire [31:0] qwa;
 wire [143:0] qwd;
 wire safe=bound && authorized && !poisoned && !abort_window;
 assign cfg_ready=!rst && !bound && !poisoned;
 // QST produces the scale first, then eight 16-byte or 128 scalar values.
 // q_addr is in 32-bit words. cfg_base and the external bus use bytes.
 wire [31:0] scale_address={22'h20,own_head,own_slot};
 wire [31:0] code_address=MODE==4 ? {17'b0,own_head,codes[6:0],own_slot[7:2]} :
         {(MODE==6 ? 25'h200 : 25'h300),own_head,codes[2:0],2'b0};
 wire [15:0] scale_mask=16'h000f<<{own_slot[1:0],2'b0};
 wire [15:0] code_mask=MODE==4 ? 16'b1<<own_slot[3:0] : 16'hffff;
 wire request=q_active && q_req;
 wire matches_beat=scale_seen ? (codes<CODES && q_addr==code_address && q_be==code_mask) :
                                 (q_addr==scale_address && q_be==scale_mask);
 wire to_local=MODE==6 && scale_seen;
 wire room=wa_space && wd_space && pending<8;
 assign q_grant=!q_want || (safe && (to_local ? local_space : room));
 wire accepted=request && q_we && q_want && q_grant && matches_beat;
 wire posted=accepted && !to_local;
 wire replied=q_active && pending!=0 && b_valid;
 wire [16:0] data_offset=MODE==4 ? {own_head,codes[6:0],own_slot[7:4],4'b0} :
                                    {own_head,codes[2:0],own_slot,4'b0};
 wire [17:0] offset=scale_seen ? {1'b0,data_offset} :
                   {6'b100000,own_head,own_slot[7:2],4'b0};
 wire [31:0] mapped={base[31:8]+{14'b0,offset[17:8]},offset[7:0]};
 otpu_rs #(.W(32)) addrs(clk,rst,posted,wa_space,mapped,qa,q_active && aw_ready,qwa);
 otpu_rs #(.W(144)) payload(clk,rst,posted,wd_space,{q_be,q_data},qw,q_active && w_ready,qwd);
 assign aw_valid=q_active ? qa : ca;
 assign aw_addr=q_active ? qwa : cwaddr;
 assign w_valid=q_active ? qw : cw;
 assign w_data=q_active ? qwd[127:0] : cwdata;
 assign w_mask=q_active ? qwd[143:128] : cmask;
 assign b_ready=q_active ? pending!=0 : cb;
 assign fault=poisoned || internal_error;
 assign admit=can_start && !fault;
 assign head_idle=done_head && !fault;
 assign public_idle=bound && released && !fault && !q_active && !start_window;
 assign visible=available && !fault;
 always @(posedge clk)begin
   if(rst)begin
     base<=0;bound<=0;poisoned<=0;scale_seen<=0;codes<=0;pending<=0;
     own_layer<=0;own_head<=0;own_slot<=0;
   end else begin
     if(cfg_valid && cfg_ready)begin
       if(cfg_base[7:0]!=0 || cfg_base>32'hfffdf000)poisoned<=1;
       else begin base<=cfg_base;bound<=1;end
     end
     if(q_start)begin
       if(!admit || pending!=0)poisoned<=1;
       own_layer<=layer;own_head<=head;own_slot<=slot;scale_seen<=0;codes<=0;
     end
     if(request && (!accepted || !safe || own_head!=head || own_layer!=layer || own_slot!=slot))
       poisoned<=1;
     if(accepted)begin
       if(!scale_seen)scale_seen<=1;
       else codes<=codes+1'b1;
     end
     if((q_active && b_valid && (!pending || b_resp!=0)) ||
        (bound && (q_active || active) && (!authorized || abort_window)))poisoned<=1;
     case({posted,replied})
       2'b10:pending<=pending+1'b1;
       2'b01:pending<=pending-1'b1;
       default:pending<=pending;
     endcase
   end
 end
 generate if(MODE==6)begin: combine
   // Route 5 may rely only on the internal 'base': bound disables cfg_ready
   // until reset, so the address checked at configuration cannot be replaced.
   wc_window #(.GROUP(GROUP),.REGISTER_ROUTE(WINDOW_ROUTE),.LOCKED_INPUT(WINDOW_ROUTE==5 || WINDOW_ROUTE==6)) window(
`ifdef WINDOW_POLICY
     .policy(read_policy),.other_transfer(other_transfer),.extra_ahead(extra_ahead),
`endif
     .clk(clk),.rst(rst),.authorized(safe),.other_idle(other_idle),.base_addr(base),
     .layer(layer),.head(head),.slot(slot),.q_start(q_start),
     .scale_posted(posted),.scale_reply(replied),.scale_resp(b_resp),
     .fill_valid(accepted && to_local),.fill_data(q_data),.fill_ready(local_space),
     .admit(can_start),.head_idle(done_head),.visible(available),.public_idle(released),
     .dirty(dirty),.boundary(),.fault(internal_error),
     .start_window(start_window),.read_on(read_on),.fence_at_end(fence_at_end),
     .abort_window(abort_window),.credit(credit),.row_req(row_req),.ar_ready(ar_ready),
     .ar_valid(ar_valid),.ar_addr(ar_addr),.iv(iv),.ir(ir),.idata(idata),
     .last(last),.read_resp(read_resp),.ov(ov),.ordy(ordy),.odata(odata),
     .serial_flush(serial_flush),.serial_ready(serial_ready),
     .aw_valid(ca),.aw_ready(aw_ready && !q_active),.aw_addr(cwaddr),
     .w_valid(cw),.w_ready(w_ready && !q_active),.w_data(cwdata),.w_mask(cmask),
     .b_valid(b_valid && !q_active),.b_ready(cb),.b_resp(b_resp),.active(active),.scan(),.commit());
 end else begin: direct
`ifdef WINDOW_POLICY
   assign extra_ahead=0;
`endif
   reg [1:0] expected;
   reg in_head,complete,error_flag;
   reg [13:0] accepted_words;
   wire denied;
   wire same=layer==own_layer && slot==own_slot;
   wire good=safe && !in_head && !pending && !error_flag && !denied;
   assign can_start=good && !active && !read_on && !start_window && layer<5 && head==expected &&
                    (expected==0 || same);
   assign available=good && complete && !q_start && same;
   assign released=other_idle && expected==0 && !pending && !in_head && !active && !read_on && !q_start;
   assign done_head=pending==0;
   assign internal_error=error_flag || denied;
   assign dirty=0;
   assign local_space=0;
   assign serial_ready=0;
   assign ca=0;assign cw=0;assign cb=0;assign cwaddr=0;assign cwdata=0;assign cmask=0;
   wire read_allowed=available && read_on && !q_active && !active;
   always @(posedge clk)begin
     if(rst)begin
       expected<=0;in_head<=0;complete<=0;error_flag<=0;accepted_words<=0;
     end else begin
       if(q_start && can_start)begin in_head<=1;complete<=0;end
       if(request && !in_head)error_flag<=1;
       if(replied && pending==1 && scale_seen && codes==CODES && !posted)begin
         expected<=expected+1'b1;complete<=expected==3;in_head<=0;
       end
       if(start_window)begin
         if(!read_allowed)error_flag<=1;
         accepted_words<=0;
       end
       if(iv && ir)begin
         if(last!=(&accepted_words[3:0]) || read_resp!=0 || accepted_words[13])error_flag<=1;
         accepted_words<=accepted_words+1'b1;
       end
     end
   end
   if(MODE==4)begin: plain
     fifo_reader reader(.clk(clk),.rst(rst),.arm(start_window),.authorized(read_allowed),
       .base_addr(base),.credit(credit),.row_req(row_req),.ar_ready(ar_ready),.ar_valid(ar_valid),
       .ar_addr(ar_addr),.iv(iv),.ir(ir),.idata(idata),.ov(ov),.ordy(ordy),.odata(odata),
       .active(active),.denied(denied));
   end else begin: banked
     tiled_reader #(.ROLL(ROLL),.EARLY(1),.LINEAR(1),.EXTRA_BURSTS(B_EXTRA),.INGRESS(INGRESS)) reader(
       .clk(clk),.rst(rst),.arm(start_window),.authorized(read_allowed),.base_addr(base),.credit(credit),
       .row_req(row_req),.ar_ready(ar_ready),.ar_valid(ar_valid),.ar_addr(ar_addr),
       .iv(iv),.ir(ir),.idata(idata),.ov(ov),.ordy(ordy),.odata(odata),
       .active(active),.denied(denied));
   end
 end endgenerate
endmodule
