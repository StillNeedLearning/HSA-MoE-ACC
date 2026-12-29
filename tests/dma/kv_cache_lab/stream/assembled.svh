// Direct check of the routed module boundary. Compare physical addresses
// at a nonzero 256-byte base, not just the offsets produced by the fixture.
integer sabotage,observed_ar=0,observed_r=0,observed_out=0,observed_aw=0,observed_w=0,observed_b=0;
initial if(!$value$plusargs("sabotage=%d",sabotage))sabotage=0;
localparam [31:0] PHYSICAL_BASE=32'h23450100;
wire [31:0] test_base=sabotage==1 ? PHYSICAL_BASE+1 :
                     sabotage==8 ? 32'hffff0000 :
                     (sabotage==2 && qh==1) ? PHYSICAL_BASE+256 : PHYSICAL_BASE;
wire z_allowed=!(sabotage==3 && arm_chain);
wire z_abort=sabotage==5 && read_on && rg>=20;
wire z_admit,z_head,z_visible,z_public,z_dirty,z_boundary,z_fault,z_fill;
wire z_ar,z_in,z_out,z_active,z_aw,z_w,z_b,z_scan,z_commit,z_flush;
wire [31:0] z_addr,z_wa;
wire [127:0] z_data,z_wdata;
wire [15:0] z_keep;
wire observe_input=read_on && rvalid && permit;
wire [1:0] test_r=(sabotage==4 && rg==3) ? 2'b10 : rdata[130:129];
wire test_last=rdata[128]^(sabotage==7 && rg==3);
wire [1:0] test_b=(sabotage==6 && ack==511) ? 2'b10 : resp;
`ifdef REGISTERED_WINDOW
`ifdef GROUPED_COMPARE
localparam integer TEST_ROUTE=3;
`elsif SHORT_GATE
localparam integer TEST_ROUTE=2;
`else
localparam integer TEST_ROUTE=1;
`endif
initial $display("REGISTERED_WINDOW version=%0d",TEST_ROUTE);
wc_window #(.GROUP(GROUP),.REGISTER_ROUTE(TEST_ROUTE)) integrated(
`else
wc_window #(.GROUP(GROUP)) integrated(
`endif
 .clk(clk),.rst(rst || !wc),.authorized(z_allowed),.other_idle(other_writes_idle),
`ifdef WINDOW_POLICY
 .policy(window_policy[2:0]),.other_transfer(peer_transfer),.extra_ahead(assembled_lead),
`endif
 .base_addr(test_base),.layer(sel_layer),.head(qh[1:0]),.slot(slot[7:0]),
 .q_start(q_start),.scale_posted(q_push && q_is_scale),.scale_reply(scale_return),
 .scale_resp(resp),.fill_valid(q_fill),.fill_data(q_data),.fill_ready(z_fill),
 .admit(z_admit),.head_idle(z_head),.visible(z_visible),.public_idle(z_public),
 .dirty(z_dirty),.boundary(z_boundary),.fault(z_fault),
 .start_window(arm_chain),.read_on(read_on),.fence_at_end(need_fence && !boundary && scan_enabled),
 .abort_window(z_abort),.credit(sabotage==9 ? 4'd9 : credit[3:0]),
 .row_req(req),.ar_ready(arr),.ar_valid(z_ar),.ar_addr(z_addr),.iv(observe_input),.ir(z_in),
 .idata(rdata[127:0]),.last(test_last),.read_resp(test_r),.ov(z_out),.ordy(ordy),.odata(z_data),
 .serial_flush(flush),.serial_ready(z_flush),.aw_valid(z_aw),.aw_ready(ardi),.aw_addr(z_wa),
 .w_valid(z_w),.w_ready(wrdi),.w_data(z_wdata),.w_mask(z_keep),
 .b_valid(!q_active && bvo && bok),.b_ready(z_b),.b_resp(test_b),
 .active(z_active),.scan(z_scan),.commit(z_commit));
wire f_ar,f_in,f_out,f_active,f_denied;
wire [31:0] f_addr;
wire [127:0] f_data;
fifo_reader reference_path(
 .clk(clk),.rst(rst || wc),.arm(arm_chain),.authorized(1'b1),.base_addr(PHYSICAL_BASE),
 .credit(credit[3:0]),.row_req(req),.ar_ready(arr),.ar_valid(f_ar),.ar_addr(f_addr),
 .iv(observe_input),.ir(f_in),.idata(rdata[127:0]),.ov(f_out),.ordy(ordy),.odata(f_data),
 .active(f_active),.denied(f_denied));
wire observed_active=wc?z_active:f_active;
wire observed_valid=wc?z_ar:f_ar;
wire [31:0] observed_addr=wc?z_addr:f_addr;
wire observed_take=(wc?z_in:f_in) && observe_input;
wire observed_valid_out=wc?z_out:f_out;
wire [127:0] observed_data=wc?z_data:f_data;
reg triggered=0;
always @(posedge clk)if(!rst)begin
 if(observed_valid && arr)observed_ar<=observed_ar+1;
 if(observed_take)observed_r<=observed_r+1;
 if(observed_valid_out && ordy)observed_out<=observed_out+1;
 if(wc && z_aw && ardi)observed_aw<=observed_aw+1;
 if(wc && z_w && wrdi)observed_w<=observed_w+1;
 if(wc && z_b && bvo && bok && !q_active)observed_b<=observed_b+1;
 if(sabotage)begin
    if(((sabotage==1 || sabotage==8) && q_start) ||
       (sabotage==2 && q_start && qh==1) || ((sabotage==3 || sabotage==9) && arm_chain) ||
       ((sabotage==4 || sabotage==7) && rg==3 && observed_take) ||
       (sabotage==5 && z_abort) || (sabotage==6 && ack==511 && z_b && bvo && bok && !q_active))
         triggered<=1;
    if(z_fault)begin
      if(!triggered || z_admit || z_public || z_visible || z_commit || z_head ||
         ((sabotage==1 || sabotage==2 || sabotage==3 || sabotage==8 || sabotage==9) && observed_ar!=0) ||
         (sabotage>=3 && sabotage!=8 && !z_dirty) || (sabotage==6 && observed_b!=512))
         $fatal(1,"uncontained injected failure %d",sabotage);
      $fatal(1,"EXPECTED_WINDOW_ERROR kind=%0d ar=%0d received=%0d replies=%0d dirty=%0d publish=0",
                   sabotage,observed_ar,observed_r,observed_b,z_dirty);
    end
    if(triggered || verify_on)$fatal(1,"undetected injected failure");
 end else begin
    if(observed_active!==chain_active || observed_valid!==arv ||
       (observed_valid && (observed_addr!==PHYSICAL_BASE+ara || observed_addr[7:0]!==0)) ||
       observed_take!==(rvalid && rready) || observed_valid_out!==ov ||
       (observed_valid_out && observed_data!==od) || (!wc && f_denied))
       $fatal(1,"assembled read t=%d cycle=%d",t,cyc);
    if(wc)begin
       if(z_fault || (q_start && !z_admit) || z_fill!==m_ready || z_head!==head_idle ||
          z_visible!==guard_visible || z_public!==guard_public || z_dirty!==dirty ||
          z_boundary!==boundary || z_scan!==scan_active || z_commit!==scan_commit)
          $fatal(1,"assembled state t=%d cycle=%d",t,cyc);
       if(!q_active && (z_aw!==av || z_w!==wv || z_b!==m_b ||
           (z_aw && z_wa!==PHYSICAL_BASE+wa_in) ||
           (z_w && {z_keep,z_wdata}!=={mask,bytes_in})))
          $fatal(1,"assembled write t=%d cycle=%d",t,cyc);
    end
    if(verify_on && audit_addr==0)begin
       if(observed_ar!=512 || observed_r!=8192 || observed_out!=8192 || observed_active ||
          observed_aw!=(wc?ack:0) || observed_aw!=observed_b || observed_aw!=observed_w)
          $fatal(1,"incomplete physical path");
       $display("ASSEMBLED t=%0d base=%0d ar=%0d received=%0d sent=%0d aw=%0d b=%0d",t,PHYSICAL_BASE,
                observed_ar,observed_r,observed_out,observed_aw,observed_b);
       observed_ar<=0;observed_r<=0;observed_out<=0;observed_aw<=0;observed_w<=0;observed_b<=0;
    end
 end
end
