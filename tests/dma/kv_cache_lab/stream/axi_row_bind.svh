// Harness for a 128-bit QST egress. One synthetic address range is
// reserved for scale tags. The normal output has four disjoint scales.
reg [4127:0] q_rows[0:2051];
reg [31:0] q_published[0:1023],q_gold[0:1023];
integer qh,q_per,q_external,q_v_aw,q_freezes,q_issued,q_local,q_ord,q_seen,q_total,q_first,q_case;
integer nrow,flaw,q_lastb;
integer q_scale_time[0:3],q_code_time[0:3],q_tail_time[0:3],q_response[0:3];
reg q_start=0,q_active=0,expected_row_fault=0;
wire [7:0] q_ren,q_ren2;
wire [7:0][31:0] q_ra,q_ra2;
reg [7:0][31:0] q_rd,q_rd2;
cmd_t q_cmd;
wire q_ready,q_done,q_want,q_req,q_we,q_can_start,q_gnt,q_idle,q_fill;
wire q_av,q_wv,q_private,q_bad,q_fault;
wire [31:0] q_addr,q_wa;
wire [127:0] q_data;
wire [15:0] q_be;
wire [143:0] q_w;
wire is_tag=q_addr>=32'h8800 && q_addr<32'h8804;
wire q_accept=q_active && q_req;
wire q_ack=q_active && bvo && bok;
wire corrupt_tag=flaw==1 && q_accept && is_tag && q_ord==2;
wire corrupt_code=flaw==2 && q_accept && !is_tag && q_ord==1 && q_seen==3;
wire corrupt_mask=flaw==3 && q_accept && is_tag && q_ord==1;
// Drop the grant between rows, independently of the grant-gated request.
wire lost_range=flaw==4 && q_active && q_seen==-1 && q_ord==1;
wire failed_last=flaw==5 && q_ack && ack==q_external-1;
wire corrupt_slot=flaw==6 && q_accept && !is_tag && q_seen==4;
wire invalid_count=flaw==7 && q_start;
wire extra_reply=flaw==8 && q_active && q_start;
wire illegal_walk=flaw==9 && q_start;
wire hurt=corrupt_tag || corrupt_code || corrupt_mask || lost_range || failed_last ||
          corrupt_slot || invalid_count || extra_reply || illegal_walk;

`ifdef SUB_DIMS
initial $display("GEOMETRY dimensions=%0d words=%0d segments=%0d",`SUB_DIMS,32*`SUB_DIMS,16/`SUB_DIMS);
axi_rows #(.MODE(`ROW_MODE),.DIMS(`SUB_DIMS)) protected_rows(
`else
axi_rows #(.MODE(`ROW_MODE)) protected_rows(
`endif
 .clk(clk),.rst(rst),
`ifdef ROW_HOST
 .authorized(host_owned && !lost_range),
`else
 .authorized(!lost_range),
`endif
 .start(q_start),.done(q_done),
 .num(invalid_count ? 3'd3:nrow[2:0]),.first(illegal_walk ? 2'd1 : qh[1:0]),
 .slot(corrupt_slot ? slot[7:0]+8'd1 : slot[7:0]),
 .want(q_want),.req(q_accept),.we(q_we),
 .word_addr(corrupt_tag || corrupt_code ? q_addr^1:q_addr),
 .data(q_data),.be(corrupt_mask ? 16'd0 : q_be),.grant(q_gnt),.cmd_idle(q_idle),
 .local_ready(fill_ready),.stored(filled),.dirty(dirty),.boundary(boundary),.cache_error(fault),.put(q_fill),
 .av(q_av),.ar(ardi && q_active),.addr(q_wa),.wv(q_wv),.wr(wrdi && q_active),.payload(q_w),
 .reply(q_ack || extra_reply),.status(failed_last ? 2'b10 : resp),
 .admissible(q_can_start),.private_ready(q_private),.invalid(q_bad),.fault(q_fault));
`ifdef PIPE_LINK
 `include "quant_watch.svh"
`else
wire source_grant=q_gnt;
otpu_quant #(.D(128),.LANES(8),.TLANES(8),.GR(16),.XD(32),.SWW(4),.PW(2),.QSTB(`ROW_BUF)) quant(
 .clk(clk),.rst(rst),.cmd(q_cmd),.start(q_start && q_can_start),.rdy(q_ready),.done(q_done),.gnt(q_gnt),
 .t_ren(q_ren),.t_raddr(q_ra),.t_rdata(q_rd),
 .t_ren2(q_ren2),.t_raddr2(q_ra2),.t_rdata2(q_rd2),.t_rdata3(32'd0),
 .a_want(q_want),.a_rdy(1'b1),.wr_idle(q_idle),.a_req(q_req),.a_we(q_we),
 .a_addr(q_addr),.a_wdata(q_data),.a_be(q_be));
`endif
function automatic [31:0] q_target(input integer i);
 integer h,j;
 begin
   h=qh+i/q_per;j=i%q_per-1;
   if(j<0)q_target=131072+1024*h+16*(slot/4);
`ifdef SUB_DIMS
   else if(grp)q_target=32768*h+256*`SUB_DIMS*j+16*(slot*`SUB_DIMS/16);
`else
   else if(grp)q_target=4096*(h*8+j)+slot*16;
`endif
   else q_target=32768*h+256*j+16*(slot/16);
 end
endfunction
function automatic [15:0] q_strobe(input integer i);
 if(i%q_per==0)q_strobe=16'hf<<(4*(slot%4));
`ifdef SUB_DIMS
 else q_strobe=((1<<`SUB_DIMS)-1)<<((slot*`SUB_DIMS)%16);
`else
 else q_strobe=grp?16'hffff:16'd1<<(slot%16);
`endif
endfunction
initial begin
 q_cmd='0;q_per=1;
 if(!$value$plusargs("bundle=%d",nrow) || (nrow!=1 && nrow!=2 && nrow!=4) ||
    !$value$plusargs("flaw=%d",flaw) || flaw<0 || flaw>9)$fatal(1,"bad row controls");
 $readmemh("qst.hex",q_rows);
 if((^q_rows[2051])===1'bx)$fatal(1,"missing input rows");
 $display("AXI_ROWS mode=%0d rows=%0d buffered=%0d flaw=%0d",`ROW_MODE,nrow,`ROW_BUF,flaw);
end
always @(posedge clk)if(!rst)begin : row_watch
 integer a,b;
 if(expected_row_fault)begin
    if(q_fault!==1 || q_private || q_fill || read_on)$fatal(1,"invalid row escaped quarantine");
    $fatal(1,"EXPECTED_AXI_ROW_FAULT reason=%0d released=0",flaw);
 end
 if(hurt || q_bad)begin
    if(!hurt || !q_bad || q_private || q_fill || read_on)
      $fatal(1,"row fault mismatch t=%d h=%d idx=%d req=%d want=%d addr=%h be=%h done=%b q_start=%b ack=%b idle=%b",
       t,q_ord,q_seen,q_req,q_want,q_addr,q_be,q_done,q_start,q_ack,q_idle);
    expected_row_fault<=1;
 end else if(q_active)begin
   for(integer k=0;k<8;k=k+1)begin
     if(source_grant && q_ren[k])begin
       a=q_ra[k];
       if((^q_ra[k])===1'bx || a<128*qh || a>=128*(qh+nrow))$fatal(1,"TMEM primary");
       q_rd[k]<=q_rows[4*t+a/128][32*(a%128)+:32];
     end
     if(source_grant && q_ren2[k])begin
       b=q_ra2[k];
       if((^q_ra2[k])===1'bx || b<128*qh || b>=128*(qh+nrow))$fatal(1,"TMEM secondary");
       q_rd2[k]<=q_rows[4*t+b/128][32*(b%128)+:32];
     end
   end
   if(q_want && !q_gnt)q_freezes<=q_freezes+1;
   if(q_accept)begin
     if(!q_we || !q_want || !q_gnt || q_ord>=qh+nrow || q_ord>=4)$fatal(1,"QST output");
     if(is_tag)begin
       if(q_seen!=-1 || q_addr!==32'h8800+q_ord || q_be!==(16'hf<<(4*q_ord)) ||
          q_data[32*q_ord+:32]!==q_rows[4*t+q_ord][4127:4096] || q_fill)$fatal(1,"scale source");
       q_seen<=0;q_total<=q_total+1;q_scale_time[q_ord]<=cyc-t0;
     end else begin
       if(q_seen<0 || q_seen>=per && !wc || (wc && q_seen>=8))$fatal(1,"wrong count");
       if(grp || wc)begin
         if(q_addr!==(wc?65536:98304)+32*q_ord+4*q_seen || q_be!==16'hffff ||
            q_data!==src[32*t+8*q_ord+q_seen] || q_fill!==wc)$fatal(1,"local V data");
       end else begin
         if(q_addr!==(32768*q_ord+256*q_seen+slot)/4 || q_be!==(16'd1<<(slot%16)) ||
            q_data[8*(slot%16)+:8]!==src[t*32+q_ord*8+q_seen/16][8*(q_seen%16)+:8])
           $fatal(1,"column V data");
       end
       if(q_seen==0)q_code_time[q_ord]<=cyc-t0;
       if(q_seen==((grp || wc)?7:127))begin
          q_tail_time[q_ord]<=cyc-t0;q_seen<=-1;q_ord<=q_ord+1;
       end else q_seen<=q_seen+1;
     end
     if(q_fill)begin
        if(!fill_ready)$fatal(1,"cache refused fill");
        q_local<=q_local+1;
     end else q_issued<=q_issued+1;
   end
`ifdef SUB_DIMS
   if(protected_rows.part_pending && protected_rows.push)q_issued<=q_issued+1;
`endif
   if(q_ack)begin
      if(ack%q_per==0)q_response[qh+ack/q_per]<=cyc-t0;
      q_lastb<=cyc-t0;
   end
   if(q_issued-ack>8 || q_issued<ack || protected_rows.pending!==q_issued-ack)
      $fatal(1,"pending responses");
 end
end

task qst_updates;
 integer h,i;
 begin
`ifdef SUB_DIMS
   q_per=1+128/`SUB_DIMS;
`else
   q_per=wc ? 1:(grp ? 9:129);
`endif
   q_external=nrow*q_per;q_v_aw=0;q_freezes=0;q_local=0;q_total=0;q_ord=0;q_seen=-1;
   if(variant!=`ROW_MODE || BANKS!=4)$fatal(1,"wrong reader");
   if(t==first_t)begin
      for(i=0;i<1024;i=i+1)q_gold[i]=0;
      for(i=(t<256?0:t-256);i<t;i=i+1)
         for(h=0;h<4;h=h+1)q_gold[256*h+i%256]=q_rows[4*i+h][4127:4096];
      for(i=0;i<1024;i=i+1)q_published[i]=q_gold[i];
   end
   for(qh=0;qh<4;qh=qh+nrow)begin
     #1;
     if(!q_ready || q_av || q_wv || (!flaw && !q_can_start))$fatal(1,"before batch");
     aw=0;w=0;ack=0;awgot=0;wgot=0;pairs=0;bout=0;q_issued=0;q_lastb=-1;
     q_cmd='0;q_cmd.op=OP_QST;q_cmd.flags=1;q_cmd.w1=128*qh;
     q_cmd.w2=wc?262144+128*qh:(grp?393216+128*qh:32768*qh+slot);
     q_cmd.w3=139264+4*qh;q_cmd.w4=32'h10000+nrow;q_cmd.w5=128;
     q_cmd.w6=(grp || wc)?128:32768;q_cmd.w7=(grp || wc)?1:256;
     since=cyc;write_on=1;q_active=1;q_start=1;
     @(negedge clk);q_start=0;
     while(!q_done && cyc-since<10000)@(negedge clk);
     if(q_done!==1 || !q_idle || q_private!==(q_ord==4) || q_ord!=qh+nrow ||
        q_seen!=-1 || ack!=q_external || q_issued!=ack || awgot!=ack || wgot!=ack ||
        pairs!=ack || q_av || q_wv || bvo || avo || wvo || q_fault || q_lastb<0)
        $fatal(1,"incomplete batch qh=%d nrow=%d ord=%d ack=%d issued=%d private=%d",qh,nrow,q_ord,ack,q_issued,q_private);
`ifdef PIPE_LINK
     cut_report;
`endif
     if(!qh)q_first=cyc-since;
     q_v_aw=q_v_aw+ack-nrow;
     for(h=qh;h<qh+nrow;h=h+1)begin
        q_gold[256*h+slot]=q_rows[t*4+h][4127:4096];
        $display("AXROW t=%0d h=%0d launch=%0d tag=%0d scale=%0d scale_b=%0d code=%0d tail=%0d last_b=%0d end_tick=%0d",
           t,h,since-t0,139264+4*h,q_scale_time[h],q_response[h],q_code_time[h],q_tail_time[h],q_lastb,cyc-t0);
     end
     for(i=0;i<1024;i=i+1)if(q_published[i]!==q_gold[i])$fatal(1,"scale changed out of range");
     write_on=0;q_active=0;
   end
   if(!q_private || q_total!=4 || (wc && (!dirty || wr_idle || dirty_mask!==expected_mask || q_local!=32)))
      $fatal(1,"token not visible");
   if(!wc)expected_mask=0;
   aw=0;w=0;ack=0;awgot=0;wgot=0;pairs=0;bout=0;
   $display("QTRACE t=%0d scales=%0d direct=%0d local=%0d head0=%0d freezes=%0d elapsed=%0d",t,q_total,q_v_aw,q_local,q_first,q_freezes,cyc-t0);
 end
endtask
