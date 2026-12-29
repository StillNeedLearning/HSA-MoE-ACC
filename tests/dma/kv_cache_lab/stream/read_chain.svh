// Keep AR/R and the two buffers live across MM boundaries. No read can
// start before all four QSTs complete or extend beyond the authorized window.
integer authorized,early,ready_at_next,first_sum,peak_ahead;
wire chain_active,chain_denied;
wire [31:0] chain_addr;
wire arm_chain=read_on && start && seg==0;
initial if(!$value$plusargs("authorized=%d",authorized))authorized=1;
`ifdef TILE_SLACK
 localparam integer EXTRA_TILE=`TILE_SLACK;
`else
 localparam integer EXTRA_TILE=0;
`endif
`ifdef CONTIGUOUS_GROUP
`ifdef SUB_DIMS
window_issue #(.TILE(TILE_MODE),.BURSTS(`SUB_DIMS),.LINEAR(1),.EXTRA_BURSTS(EXTRA_TILE)) issue_chain(
`else
window_issue #(.TILE(TILE_MODE),.LINEAR(1),.EXTRA_BURSTS(EXTRA_TILE)) issue_chain(
`endif
`else
window_issue #(.TILE(TILE_MODE),.EXTRA_BURSTS(EXTRA_TILE)) issue_chain(
`endif
 .clk(clk),.rst(rst),.arm(arm_chain),.authorized(authorized==1),.grouped(grp),
`ifdef WINDOW_POLICY
 .policy(window_policy[2:0]),.other_transfer(peer_transfer),.extra_ahead(issuer_lead),
 .have(ov),.can_take(ordy),.r_present(rvalid && permit && read_on),
`endif
 .base_addr(32'd0),.credit(credit[3:0]),.row_req(req),.in_beat(rvalid && rready),
 .out_beat(ov && ordy),.ar_ready(arr),.ar_valid(arv),.ar_addr(chain_addr),
 .active(chain_active),.denied(chain_denied));
assign ara=chain_addr;
wire [31:0] next_bound=(phys+rows*128)/256;
wire [31:0] ahead_beats=ar*16-shipped;
reg held_ar=0;
reg [31:0] held_addr;
always @(posedge clk)begin
  if(!rst && held_ar && (!arv || ara!==held_addr))$fatal(1,"chain unstable AR");
  held_ar<=!rst && arv && !arr;
  held_addr<=ara;
  if(!rst && chain_denied)begin
    if(arv || arvo || ar || ag || rg || chain_active)$fatal(1,"chain read without permission");
    $fatal(1,"EXPECTED_DENIED_NO_AR");
  end
  if(!rst && read_on && !arm_chain)begin
    if(issue_chain.issued!==ar || issue_chain.received!==rg || issue_chain.sent!==shipped ||
       issue_chain.requested!==phys/128+nreq || ahead_beats>RESERVATION+16*EXTRA_TILE)
      $fatal(1,"chain accounting seg=%d req=%d ar=%d rg=%d sent=%d ahead=%d",seg,nreq,ar,rg,shipped,ahead_beats);
    if(arv && arr && ar>=next_bound)early<=early+1;
    if(start && ov)ready_at_next<=ready_at_next+1;
    if(ahead_beats>peak_ahead)peak_ahead<=ahead_beats;
  end
end
task chain_reset;begin early=0;ready_at_next=0;first_sum=0;peak_ahead=0;end endtask
task chain_report;begin
`ifdef TILE_SLACK
  $display("HEADROOM t=%0d extra=%0d capacity=%0d",t,EXTRA_TILE,RESERVATION);
`endif
 if(chain_active || chain_denied ||
`ifndef WINDOW_POLICY
    !early ||
`endif
    issue_chain.requested!==1024 ||
     issue_chain.issued!==512 || issue_chain.received!==8192 || issue_chain.sent!==8192)
     $fatal(1,"chain exit early=%d",early);
  $display("CHAIN t=%0d early=%0d ready=%0d first_sum=%0d reserved=%0d reads=512",t,early,ready_at_next,first_sum,peak_ahead);
end endtask
