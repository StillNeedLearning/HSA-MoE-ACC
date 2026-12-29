// Clock-by-clock mirror of the synthesizable single-layer wrapper. The
// independent byte oracle, TMEM checks and bus stability monitors stay live.
// Count only handshakes, and compare data only when VALID is asserted.
wire m_ready,m_admit,m_head,m_visible,m_external,m_boundary,m_dirty,m_error;
wire m_issue,m_in,m_out,m_can_flush,m_done,m_failed;
wire m_aw,m_w,m_b;
wire [2:0] m_lead;
wire [16:0] m_addr;
wire [15:0] m_mask;
wire [127:0] m_data,m_wdata;
integer m_inputs=0,m_outputs=0,m_writes=0,m_replies=0;
`ifdef WITH_OWNER
// Even if release is requested on the launch edge, the actual wrapper
// must keep its dirty mask through the last R, output and B transfer.
wire gate_scan,gate_arm,gate_commit,gate_publish,gate_busy,gate_failure;
integer n_arm=0,n_commit=0;
scan_owner handoff(
 .clk(clk),.rst(rst || !wc),.request(begin_scan),.allowed(1'b1),.visible(m_visible),
 .dirty(m_dirty),.release_request(begin_scan),.read_on(read_on),
 .read_take(ri_valid && m_in),.word_index(r_word),.consume(m_out && ordy),
 .queue_done(m_done),.queue_failed(m_failed),.transport_error(m_error),.abort_scan(1'b0),
 .external_idle(m_external),.arm(gate_arm),.scan(gate_scan),.commit(gate_commit),
 .publish(gate_publish),.busy(gate_busy),.failed(gate_failure));
always @(posedge clk)if(!rst && wc)begin
 if(gate_failure || gate_scan!==scan_active || gate_arm!==begin_scan ||
    gate_commit!==scan_commit || gate_publish!==guard_public)
    $fatal(1,"owner timing t=%d cycle=%d",t,cyc);
 if(gate_arm)n_arm<=n_arm+1;
 if(gate_commit)begin
    if(m_inputs!=8192 || m_outputs!=8192 || m_replies!=512 || m_writes!=512 || !m_dirty)
      $fatal(1,"premature handoff");
    n_commit<=n_commit+1;
 end
end
`else
wire gate_scan=scan_active,gate_arm=begin_scan,gate_commit=scan_commit;
`endif
`ifdef REFILL
 v_transport #(.GROUP(GROUP),.READ_POLICY(5)) packed_path(
`elsif RATE_MEMORY
 v_transport #(.GROUP(GROUP),.READ_POLICY(4)) packed_path(
`else
 v_transport #(.GROUP(GROUP)) packed_path(
`endif
 .clk(clk),.rst(rst || !wc),.q_start(q_start),.authorized(1'b1),.other_idle(other_writes_idle),
 .layer(sel_layer),.head(qh[1:0]),.slot(slot[7:0]),.scale_posted(q_push && q_is_scale),
 .scale_reply(scale_return),.scale_resp(resp),.fill_valid(q_fill),.fill_data(q_data),.fill_ready(m_ready),
 .admit(m_admit),.head_idle(m_head),.data_visible(m_visible),.external_idle(m_external),
 .boundary(m_boundary),.dirty(m_dirty),.fault(m_error),
 .read_on(read_on),.launch(start),
`ifdef WITH_CHAIN
 // Window-level scheduling uses the separately checked window_issue.
 // Disable this wrapper's command-local issuer. Keep the same data path.
 .policy(3'b0),.credit(4'd0),.requests(9'b0),.issued(8'b0),.limit(8'b0),.complete(8'b0),
`else
 .policy(policy[2:0]),.credit(credit[3:0]),.requests(nreq[8:0]),
 .issued(ar[7:0]),.limit(bursts[7:0]),.complete(8'(rg/16)),
`endif
 .ar_ready(arr),.r_present(rvalid),
 .issue(m_issue),.lead(m_lead),.ri_valid(ri_valid),.ri_ready(m_in),.r_word(r_word),.ri_data(ri_data),
 .out_valid(m_out),.out_ready(ordy),.out_data(m_data),
 .flush(flush),.flush_ready(m_can_flush),.scan(gate_scan),.arm(gate_arm),.commit(gate_commit),
 .scan_done(m_done),.scan_failed(m_failed),
 .aw_valid(m_aw),.aw_ready(ardi),.aw_addr(m_addr),.w_valid(m_w),.w_ready(wrdi),.w_data(m_wdata),.w_mask(m_mask),
 .b_valid(!q_active && bvo && bok),.b_ready(m_b),.b_resp(resp));
always @(posedge clk)if(!rst && wc)begin
 if(m_error || m_failed || m_head!==head_idle || m_visible!==guard_visible ||
    m_external!==guard_public || m_dirty!==dirty || m_boundary!==boundary ||
    (q_start && m_admit!==guard_admit) || m_ready!==fill_ready)
   $fatal(1,"integrated token state t=%d cycle=%d",t,cyc);
`ifdef WITH_CHAIN
 if(m_issue!==0 || m_lead!==0 || m_in!==ri_ready || m_out!==ov ||
`else
 if(m_issue!==arv || m_lead!==lead || m_in!==ri_ready || m_out!==ov ||
`endif
    (m_out && m_data!==od) || (read_on && packed_path.level!==rg-shipped))
   $fatal(1,"integrated read data/policy t=%d cycle=%d",t,cyc);
 if(!q_active && (m_aw!==av || m_w!==wv || m_b!==(scan_active?s_br:wcbr) ||
    (m_aw && m_addr!==wa_in[16:0]) || (m_w && {m_mask,m_wdata}!=={mask,bytes_in})))
   $fatal(1,"integrated write data t=%d cycle=%d",t,cyc);
 if((flush && !m_can_flush) || (scan_commit && !m_done))
   $fatal(1,"integrated early commit");
 if(ri_valid && m_in)m_inputs<=m_inputs+1;
 if(m_out && ordy)m_outputs<=m_outputs+1;
 if(m_w && wrdi)m_writes<=m_writes+1;
 if(!q_active && bvo && bok && m_b)m_replies<=m_replies+1;
end
task stack_check;begin
`ifdef WITH_OWNER
 if(gate_busy || gate_failure || n_arm!=n_commit || n_commit!=(scan_enabled && ack!=0) || gate_publish!==(ack!=0))
    $fatal(1,"owner count");
 $display("OWNER t=%0d starts=%0d commits=%0d publish=%0d",t,n_arm,n_commit,gate_publish);
 n_arm=0;n_commit=0;
`endif
 if(m_inputs!=8192 || m_outputs!=8192 || m_writes!=ack || m_replies!=ack || m_error || m_done)
    $fatal(1,"integrated count");
 $display("STACK t=%0d inputs=%0d outputs=%0d writes=%0d replies=%0d",t,m_inputs,m_outputs,m_writes,m_replies);
 m_inputs=0;m_outputs=0;m_writes=0;m_replies=0;
end endtask
