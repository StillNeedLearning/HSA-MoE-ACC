// Direct experiment only. Count edge indices relative to the start of QST.
// The checker also runs all independent functional and service monitors.
integer h0_ready=-1,h3_ready=-1,window_open=-1,first_ar=-1,first_output=-1;
integer last_input=-1,last_out=-1,last_ack=-1,commit_at=-1;
integer slot_old=-1,slot_new=-1,arrive=-1,delivered=-1,v_word=-1,v_mask=-1;
integer first_write=-1,last_write=-1,writes_v=0,first_scale=-1,scale_keep=-1;
wire [15:0] live_mask=endpoint.combine.window.path.dirty_mask;
wire edge_commit=endpoint.combine.window.commit;
wire done_pulse=endpoint.combine.window.path.completion.finish;
wire [31:0] at_edge=cyc-t0;
initial $display("DIRECT_LINK qst=1 bus=1 mxu=1");
always @(posedge clk)if(!rst)begin
 if(q_active && done_pulse)begin
   if(!e_done || e_idle)$fatal(1,"private completion");
   if(qh==0)h0_ready<=at_edge;
   if(qh==3)h3_ready<=at_edge;
 end
 if(q_active && e_aw && ardi && qh==0)first_scale<=e_wa;
 if(q_active && e_w && wrdi && qh==0)scale_keep<=e_mask;
 if(arm_chain)begin
   if(!e_visible || e_idle || !e_dirty || expected_mask!==live_mask)
     $fatal(1,"direct window early or missing update");
   window_open<=at_edge;v_mask<=live_mask;
 end
 if(e_ar && arr && !e_n)first_ar<=at_edge;
 if(e_ir && e_input)begin
   if(e_r==slot/16)begin
     slot_old<=rdata[8*(slot%16)+:8];arrive<=at_edge;
     v_word<=END_BASE+16*e_r;
   end
   if(e_r==8191)last_input<=at_edge;
 end
 if(e_ov && ordy)begin
   if(!e_o)first_output<=at_edge;
   if(e_o==slot/16)begin
     slot_new<=e_out[8*(slot%16)+:8];delivered<=at_edge;
   end
   if(e_o==8191)last_out<=at_edge;
 end
 if(!q_active && e_aw && ardi)begin
   if(writes_v==0)first_write<=e_wa;
   if(writes_v==511)last_write<=e_wa;
   if(e_wa!==END_BASE+writes_v*256+(slot/16)*16)$fatal(1,"physical stride");
   writes_v<=writes_v+1;
 end
 if(!q_active && e_w && wrdi && e_mask!==v_mask[15:0])$fatal(1,"physical WSTRB");
 if(!q_active && e_b && bok && bvo && e_c==515)last_ack<=at_edge;
 if(edge_commit)begin
   if(e_r!=8192 || e_o!=8192 || e_c!=516 || e_idle || !e_dirty || commit_at!=-1)
      $fatal(1,"direct commit");
   commit_at<=at_edge;
 end
 if(verify_on && !audit_addr)begin
   if(at_edge!==t3-t0 || slot_new!=={24'b0,src[t*32][7:0]} ||
      e_idle!==(commit_at!=-1) || e_idle===e_dirty)
      $fatal(1,"direct trace");
   $display("LINK t=%0d slot=%0d mask=%0d head0=%0d head3=%0d visible_at_arm=%0d first_ar=%0d first_out=%0d byte_in=%0d byte_out=%0d addr=%0d scale_aw=%0d scale_keep=%0d old=%0d new=%0d last_in=%0d last_out=%0d v_aw=%0d first_aw=%0d last_aw=%0d last_b=%0d commit=%0d checked_at=%0d public=%0d",t,slot,v_mask,h0_ready,h3_ready,window_open,first_ar,first_output,arrive,delivered,v_word,first_scale,scale_keep,slot_old,slot_new,last_input,last_out,writes_v,first_write,last_write,last_ack,commit_at,at_edge,e_idle);
   h0_ready<=-1;h3_ready<=-1;window_open<=-1;first_ar<=-1;first_output<=-1;
   last_input<=-1;last_out<=-1;last_ack<=-1;commit_at<=-1;
   slot_old<=-1;slot_new<=-1;arrive<=-1;delivered<=-1;v_word<=-1;v_mask<=-1;
   first_write<=-1;last_write<=-1;writes_v<=0;first_scale<=-1;scale_keep<=-1;
 end
end
