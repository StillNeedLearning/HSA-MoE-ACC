// Optional upstream QST source for tb_stream. Explicit private scratch region
// and separate layout aperture. Both are *experimental* address translations.
// A QST to the DDR region uses the normal memory completion signal.
// A QST to scratch requires the beat copied to scratch AND all scale B acks.
// The external completion signal still waits for an explicit DDR fence.
localparam integer SBASE=32'h20000, LOCAL_V=32'h40000, GROUP_V=32'h60000;
reg [4127:0] q_rows[0:2051];
reg q_active=0,q_start=0;
cmd_t q_cmd;
integer qh=0,q_issued,q_codes,q_scales,q_hold,q_blocked,q_scale_aw,q_v_aw,q_local_beats,q_freezes;
integer q_probe,q_head0,q_external;
wire [4127:0] q_source=q_rows[t*4+qh];
wire [7:0] q_ren,q_ren2;
wire [7:0][31:0] q_ra,q_ra2;
reg [7:0][31:0] q_rd,q_rd2;
wire q_ready,q_done,q_want,q_req,q_we;
wire [31:0] q_addr;
wire [127:0] q_data;
wire [15:0] q_be;
wire [31:0] q_dst=wc ? LOCAL_V+qh*128 : (grp ? GROUP_V+qh*128 : qh*32768+slot);
wire [31:0] q_scale_addr=SBASE+qh*1024+slot*4;
wire [31:0] q_aligned={q_addr[29:2],4'b0};
wire q_is_local=wc && q_aligned>=LOCAL_V && q_aligned<LOCAL_V+512;
wire q_is_group=grp && q_aligned>=GROUP_V && q_aligned<GROUP_V+512;
wire q_is_scale=q_aligned>=SBASE && q_aligned<SBASE+4096;
wire q_ai_ready,q_wi_ready,q_av,q_wv;
wire [31:0] q_wa;
wire [143:0] q_w;
wire q_push=q_active && q_req && q_we && !q_is_local;
wire q_fill=q_active && q_req && q_we && q_is_local;
wire q_can_send=q_ai_ready && q_wi_ready && (q_issued-ack<8);
wire q_gnt=!q_want || (q_is_local ? fill_ready : q_can_send);
wire q_private_idle=(q_issued==ack) && q_hold==0;
`ifdef WITH_GUARD
wire head_idle,guard_admit;
wire q_issue_start=q_start && (!wc || guard_admit);
wire q_idle=wc ? head_idle : q_private_idle;
`else
wire q_issue_start=q_start;
wire q_idle=q_private_idle && (!q_probe || wr_idle);
`endif
wire [31:0] q_mapped=q_is_group ?
`ifdef CONTIGUOUS_GROUP
  {15'b0,qh[1:0],q_addr[4:2],slot[7:0],4'b0} : q_aligned;
`else
  (qh*32768+slot/128*16384+q_addr[4:2]*2048+(slot%128)*16) : q_aligned;
`endif
// Two independent elastic queues. The upstream grant reserves both entries.
otpu_rs #(.W(32)) qaw(clk,rst,q_push,q_ai_ready,q_mapped,q_av,ardi && q_active,q_wa);
otpu_rs #(.W(144)) qw(clk,rst,q_push,q_wi_ready,{q_be,q_data},q_wv,wrdi && q_active,q_w);
otpu_quant #(.D(128),.LANES(8),.TLANES(8),.GR(16),.XD(32),.SWW(4),.PW(2)) quant(
`ifdef DIRECT_ENDPOINT
 .clk(clk),.rst(rst),.cmd(q_cmd),.start(q_start && e_admit),.rdy(q_ready),.done(q_done),.gnt(e_grant),
`else
 .clk(clk),.rst(rst),.cmd(q_cmd),.start(q_issue_start),.rdy(q_ready),.done(q_done),.gnt(q_gnt),
`endif
 .t_ren(q_ren),.t_raddr(q_ra),.t_rdata(q_rd),
 .t_ren2(q_ren2),.t_raddr2(q_ra2),.t_rdata2(q_rd2),.t_rdata3(32'd0),
`ifdef DIRECT_ENDPOINT
 .a_want(q_want),.a_rdy(1'b1),.wr_idle(e_done),.a_req(q_req),.a_we(q_we),
`else
 .a_want(q_want),.a_rdy(1'b1),.wr_idle(q_idle),.a_req(q_req),.a_we(q_we),
`endif
 .a_addr(q_addr),.a_wdata(q_data),.a_be(q_be));
initial begin
 q_cmd='0;
 $readmemh("qst.hex",q_rows);
 if((^q_rows[2051])===1'bx)$fatal(1,"missing FP32 inputs");
 if(!$value$plusargs("probe=%d",q_probe)) q_probe=0;
end
always @(posedge clk) if(!rst && q_active) begin
 for(integer k=0;k<8;k=k+1)begin
   // TMEM accepts a request only on a grant. The old read data must
   // remain in place while the quantizer is frozen by a stalled write.
   if(q_gnt && q_ren[k])begin
     if(q_ra[k]>=128)$fatal(1,"QST TMEM primary address");
     q_rd[k]<=q_source[32*q_ra[k]+:32];
   end
   if(q_gnt && q_ren2[k])begin
     if(q_ra2[k]>=128)$fatal(1,"QST TMEM secondary address");
     q_rd2[k]<=q_source[32*q_ra2[k]+:32];
   end
 end
 if(q_hold!=0) q_hold<=q_hold-1;
 if(q_push) q_issued<=q_issued+1;
 if(q_want && !q_gnt) q_freezes<=q_freezes+1;
 if(q_fill)begin
   if(!fill_ready || q_hold!=0)$fatal(1,"local capture overlap");
   q_hold<=16/BANKS-1;
   q_local_beats<=q_local_beats+1;
 end
 if(q_req)begin
   if(!q_we || !q_gnt || !q_want)$fatal(1,"invalid QST transaction");
   if(q_is_scale)begin
     if(q_scales || q_addr!==q_scale_addr/4 || q_be!==(16'hf<<(q_scale_addr%16)) ||
        q_data[32*(slot%4)+:32]!==q_source[4127:4096]) $fatal(1,"QST scale");
     q_scales<=q_scales+1;
   end else begin
     if(grp || wc)begin
       if(q_codes>=8 || q_addr!==(q_dst+16*q_codes)/4 || q_be!==16'hffff ||
          q_data!==src[t*32+qh*8+q_codes])$fatal(1,"QST packed data h=%d i=%d addr=%h be=%h got=%h ref=%h",qh,q_codes,q_addr,q_be,q_data,src[t*32+qh*8+q_codes]);
     end else begin
       if(q_codes>=128 || q_addr!==(q_dst+256*q_codes)/4 || q_be!==(16'd1<<(slot%16)) ||
         q_data[8*(slot%16)+:8]!==src[t*32+qh*8+q_codes/16][8*(q_codes%16)+:8])
          $fatal(1,"QST scalar h=%d i=%d got=%h ref=%h",qh,q_codes,q_data,src[t*32+qh*8+q_codes/16]);
     end
     q_codes<=q_codes+1;
   end
 end
 if(q_probe && quant.ackw && q_private_idle && !wr_idle) begin
    if(q_done || qh!=0 || flush_ready || q_codes!=8 || q_scales!=1 || !combiner.capturing)
      $fatal(1,"probe unexpected state");
    if(q_blocked==63)$fatal(1,"EXPECTED_SHARED_IDLE_WAIT head=0 blocked=64 partial=8/32");
    q_blocked<=q_blocked+1;
 end
 if(q_done && !q_idle)$fatal(1,"premature QST done");
end

task qst_updates;
begin
 q_scale_aw=0;q_v_aw=0;q_local_beats=0;q_freezes=0;q_blocked=0;
 q_external=wc ? 1 : (grp ? 9 : 129);
 for(qh=0;qh<4;qh=qh+1)begin
   // A combinational address may change at a head boundary. Let it settle.
   #1;
   if(!q_ready || q_av || q_wv)$fatal(1,"quantizer not ready");
   aw=0;w=0;ack=0;awgot=0;wgot=0;pairs=0;bout=0;
   q_hold=0;q_issued=0;q_scales=0;q_codes=0;
   q_cmd='0;q_cmd.op=OP_QST;q_cmd.flags=1;
   q_cmd.w1=0;q_cmd.w2=q_dst;q_cmd.w3=q_scale_addr;
   q_cmd.w4=32'h10001;q_cmd.w5=128;q_cmd.w6=128;q_cmd.w7=(grp || wc)?1:256;
   since=cyc;write_on=1;q_active=1;q_start=1;
   @(negedge clk);q_start=0;
   while(!q_done && cyc-since<6000) @(negedge clk);
   if(q_done!==1 || q_codes!=((grp || wc)?8:128) || q_scales!=1 ||
      ack!=q_external || q_issued!=ack || awgot!=ack || wgot!=ack ||
      pairs!=ack || q_av || q_wv || bvo || avo || wvo || q_hold!=0)
       $fatal(1,"QST incomplete q=%d ack=%d issued=%d scales=%d codes=%d",qh,ack,q_issued,q_scales,q_codes);
   if(!qh)q_head0=cyc-since;
   q_scale_aw=q_scale_aw+1;q_v_aw=q_v_aw+ack-1;
   write_on=0;q_active=0;
 end
 if(wc && (!dirty || wr_idle || dirty_mask!==expected_mask || q_local_beats!=32))
   $fatal(1,"scratch token incomplete");
 if(!wc)expected_mask=0;
 aw=0;w=0;ack=0;awgot=0;wgot=0;pairs=0;bout=0;
 $display("QTRACE t=%0d scales=%0d direct=%0d local=%0d head0=%0d freezes=%0d elapsed=%0d",t,q_scale_aw,q_v_aw,q_local_beats,q_head0,q_freezes,cyc-t0);
end endtask
