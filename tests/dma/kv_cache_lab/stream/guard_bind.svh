// Bind a synthesizable guard to the actual QST handshakes. This fixture
// owns just one layer. The selected slot's idle equals the cache-wide idle.
integer guard_case;
initial if(!$value$plusargs("guardcase=%d",guard_case))guard_case=0;
wire guard_visible,guard_public,guard_fault;
wire [2:0] sel_layer=(guard_case==2 && qh==1) ? 3 : 1;
wire [7:0] sel_slot=(guard_case==3 && qh==2) ? slot[7:0]+1'b1 : slot[7:0];
wire [1:0] sel_head=(guard_case==4 && qh==1) ? 2 : qh[1:0];
wire other_writes_idle=!q_active && !write_on;
wire scale_return=q_active && bvo && accept_b;
wire packing_now=(combiner.phase!=0);
qst_guard guard(
 .clk(clk),.rst(rst),.start(q_start && wc),.authorized(guard_case!=1 && wc),
 .occupied(read_on || draining || flush || guard_case==6),.at_boundary(boundary),.dirty(dirty),
 .layer(sel_layer),.head(sel_head),.slot(sel_slot),
 .local_accept(q_fill && fill_ready),.packing(packing_now),.token_stored(filled),
 .scale_accept(wc && q_push && q_is_scale),.scale_reply(wc && scale_return),.scale_status(guard_case==5 ? 2'b10 : resp),
 .cache_idle(wr_idle),.other_idle(other_writes_idle),.cache_fault(fault),
 .admit(guard_admit),.head_idle(head_idle),.data_visible(guard_visible),
 .external_idle(guard_public),.fault(guard_fault));
integer guard_starts=0,guard_reads=0,private_heads=0;
always @(posedge clk)if(!rst && wc)begin
  if(guard_fault)begin
    if(guard_public || guard_visible || head_idle || guard_admit || guard_reads)
       $fatal(1,"guard failure was not contained");
    if(guard_case>0)$fatal(1,"EXPECTED_GUARD_REFUSAL reason=%0d public=0 reads=0",guard_case);
    $fatal(1,"guard fault");
  end
  if(q_start)begin
    if(!guard_admit && q_issue_start)$fatal(1,"rejected QST reached producer");
    if(!guard_case && !guard_admit)$fatal(1,"valid head rejected h=%0d t=%0d",qh,t);
    guard_starts<=guard_starts+1;
  end
  if(guard_public && (q_active || read_on || dirty || !wr_idle || write_on || fault))
     $fatal(1,"premature external idle");
  if(guard_visible && q_active && qh!=3)$fatal(1,"incomplete token released");
  if(guard.finish && !guard_fault)begin
    if(q_hold!=0 || !q_private_idle || packing_now || guard_public || !q_active || q_scales!=1 || q_codes!=8)
      $fatal(1,"incorrect private completion");
    private_heads<=private_heads+1;
  end
  if(read_on)begin
    if(!guard_visible || guard_public || !dirty || fault)$fatal(1,"invisible token");
`ifdef READ_PAGES
    // The guard protects 512 logical rows. page_memory independently
    // requires all 512 or 544 physical addresses and each matching RLAST.
    if(arvo && arok && !waiting_second)guard_reads<=guard_reads+1;
`else
    if(arvo && arok)guard_reads<=guard_reads+1;
`endif
  end
end
task guard_check;
 reg expected_public;
begin
 #1;
 // The combiner's boundary flag disappears when its dirty mask clears.
 // Use the absolute token number to check this edge independently.
 expected_public=(t+1)%GROUP==0 || t==first_t+count-1 ||
                 (fence_every>0 && (t-first_t+1)%fence_every==0);
 if(guard_case || guard_fault || guard_starts!=4 || private_heads!=4 || guard_reads!=512 ||
     !guard_visible || guard_public!==wr_idle || guard_public!==expected_public)
    $fatal(1,"guard tally starts=%d heads=%d reads=%d public=%b visible=%b need=%b",
           guard_starts,private_heads,guard_reads,guard_public,guard_visible,expected_public);
 $display("GUARD t=%0d starts=%0d private_done=%0d reads=%0d visible=%0d external=%0d",
              t,guard_starts,private_heads,guard_reads,guard_visible,guard_public);
 guard_starts=0;guard_reads=0;private_heads=0;
end endtask
