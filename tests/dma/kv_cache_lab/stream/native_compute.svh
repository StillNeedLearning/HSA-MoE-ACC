// Direct, on-demand reads from otpu_mxu. The 128 B response is checked
// before and after forwarding. No simulated producer for MXU weights.
// A separate ACT load and read-only TMEM audit do not advance traffic_time.
reg mx_start=0,mx_go=0,active_mm=0;
cmd_t mcmd;
wire mx_grant=reading && brdy && (!recycle || read_available);
wire ready_mm,done_mm,comp,arq,starve;
wire [7:0] wen,ren;
wire [7:0][31:0] wa,wd,ra;
wire [1:0][7:0][31:0] tdata;
wire [15:0] actblk,actblk2;
wire [1:0] actren,acthi;
wire [7:0] actgrp;
wire [2047:0] actdata;
wire [127:0] actscale;
reg [1055:0] inputs[0:32*33-1];
reg [31:0] golden[0:6144*33-1];
integer sample_id;
reg [7:0] loading_lane;
reg aload=0;
reg [31:0] aindex=0;
wire [1055:0] arow=inputs[(sample_id+loading_lane)*8+aindex/128];
wire [127:0] piece=arow[(aindex%128)*8+:128];
otpu_actram #(.D(128),.MCOLS(2),.ROWS(4),.BLOCKS(16),.LANES(16)) actmem (
 .clk(clk),.rst(rst),.we({16{aload}}),.w_row(loading_lane),.w_idx(aindex),.w_data(piece),
 .w_dup(1'b0),.w_off(8'b0),.swe(aload && aindex%128==0),.s_row(loading_lane),.s_blk(aindex[22:7]),
 .s_data({32'b0,arow[1055:1024]}),
 .d_we(16'b0),.d_row(8'b0),.d_idx(32'b0),.d_data(128'b0),.d_swe(1'b0),
 .d_srow(8'b0),.d_sblk(16'b0),.d_sdata(64'b0),
 .ren(actren),.r_use(comp),.r_blk(actblk),.r_blk2(actblk2),.r_hi(acthi),
 .r_grp(actgrp),.r_data(actdata),.r_scale(actscale));
reg verify_on=0;
reg [31:0] audit_addr=0;
wire [7:0] audit_en={7'b0,verify_on};
otpu_tmem #(.WORDS(4096),.LANES(8),.NRP(2),.NWP(1),.IMPL(0)) tmem (
 .clk(clk),.clk_f(clk),.rst(rst),.r_en({audit_en,ren}),.r_req({audit_en,ren}),
 .r_addr({224'b0,audit_addr,ra}),.r_ben(16'b0),.r_bad(512'b0),.r_data(tdata),
 .w_en(wen),.w_req(wen),.w_gnt(1'b1),.w_addr(wa),.w_data(wd),.dump(1'b0));

integer sent_mx,got_mx,used_mx,starved_mx,valid_scales,tw,peak_mx,first_mx;
// With overlapping commands the issuing, computing and retiring heads
// may differ. Check against the ordinal on each independent stream.
`ifdef ADVANCE_MM
wire [31:0] head_mx=valid_scales/512;
wire [31:0] output_head=tw/512;
// The explicit address comparison below checks head, row and half-row.
wire [31:0] issue_head=mx_addr>>13;
`else
wire [31:0] head_mx=mcmd.w1>>15;
wire [31:0] issue_head=head_mx,output_head=head_mx;
`endif
integer reads_wait,blocked_b,finished_at,paused_at,emitted,t0_mm;
reg [2047:0] seen;
wire merged_v,link_bad;
wire [1023:0] merged_data;
native_forward aligner(.clk(clk),.rst(rst),.valid(reading && wc && brvalid),
  .hit(relevant),.lane(tok[6:4]),.chunk(brdata),.merged_valid(reading && wc && ov),
  .merged_word(odata),.out_valid(merged_v),.out_chunk(merged_data),.fault(link_bad));
wire valid_mx=wc ? merged_v : brvalid;
wire [1023:0] good_chunk=wc ? merged_data : brdata;
// Reintroduce the old byte downstream of the correct forwarder in one
// deliberate failure. The normal input monitor still checks good_chunk.
// Only the output comparison can flag the downstream damage.
wire inject_old=damage==5 && valid_mx && got_mx==0;
wire [1023:0] delivered={good_chunk[1023:8],inject_old ? published[0][7:0] : good_chunk[7:0]};
otpu_mxu #(.D(128),.MCOLS(2),.ROWS(4),.DEPTH(MXD),.LANES(8),.WG(1)) mxcore(
 .clk(clk),.clk_f(clk),.rst(rst),.start(mx_start),.go(mx_go),.cmd(mcmd),.rdy(ready_mm),.done(done_mm),
 .computing(comp),.pf_starve(starve),.act_data(actdata),.act_scale(actscale),
 .act_ren(actren),.act_blk(actblk),.act_blk2(actblk2),.act_grp(actgrp),.act_hi(acthi),
 .a_req(arq),.a_gnt(1'b0),.a_rvalid(1'b0),.a_rdata(256'b0),
 .b_req(mx_req),.b_addr(mx_addr),.b_gnt(mx_grant),.b_rvalid(valid_mx),.b_rdata(delivered),
 .w_gnt(1'b0),.w_bv(1'b0),.w_bd(1024'b0),
 .p_clk(clk),.p_we(1'b0),.p_q(2'b0),.p_slot(20'b0),.p_d(1024'b0),.p_cnt(6'b0),
 .t_rdata(tdata[0]),.t_ren(ren),.t_raddr(ra),.t_gnt(1'b1),.t_lost(1'b0),
 .t_wen(wen),.t_waddr(wa),.t_wdata(wd));
function automatic integer expected_word(input integer loc);
  expected_word=(sample_id+loc/512)*1536+(loc%512)/128*384+256+loc%128;
endfunction
wire [31:0] primary_scale=inputs[sample_id*8+2*head_mx][1055:1024];
wire [31:0] second_scale=inputs[(sample_id+2)*8+2*head_mx][1055:1024];
always @(posedge clk)if(!rst)begin : observe_mxu
  if(link_bad)$fatal(1,"unaligned native WC response");
  if((mx_req || valid_mx || (|wen) || comp) && !active_mm)$fatal(1,"MXU outside MM");
  if(mx_req!==(b_req && brdy && !b_we))$fatal(1,"missing or extra physical read");
  if(active_mm)begin
    if(arq || (|ren) || sent_mx<got_mx || sent_mx-got_mx>MXD ||
       offered!=sent_mx || returned!=got_mx+(wc && valid_mx))$fatal(1,"native MXU accounting");
    if(sent_mx-got_mx>peak_mx)peak_mx<=sent_mx-got_mx;
    if(mx_req)begin
      if(!mx_grant || mx_addr!==sent_mx*32 || mx_addr!==b_addr || sent_mx/256!=issue_head)
        $fatal(1,"native MXU read address mismatch t=%0d h=%0d sent=%0d grant=%b MXU=%h native=%h expected=%h w1=%h",
              t,head_mx,sent_mx,mx_grant,mx_addr,b_addr,sent_mx*32,mcmd.w1);
      sent_mx<=sent_mx+1;
    end
    if(valid_mx)begin
      if(got_mx>=sent_mx || good_chunk!=={wanted[2*got_mx+1],wanted[2*got_mx]})
        $fatal(1,"bad logical 128B chunk t=%0d index=%0d",t,got_mx);
      if(inject_old)begin
        if(delivered[7:0]!==8 || good_chunk[7:0]!==74)$fatal(1,"negative control data");
        $display("OLD_BYTE t=%0d before=%0d received=%0d",t,good_chunk[7:0],delivered[7:0]);
      end
      if(!got_mx)first_mx<=tick-t0_mm;
      got_mx<=got_mx+1;
    end
    if(mxcore.m0.v)begin
      if(mxcore.wk!==5'd16 || (^actscale[31:0])===1'bx ||
         (actscale[31:0]!==primary_scale && actscale[31:0]!==second_scale))
        $fatal(1,"invalid ACT scale");
      valid_scales<=valid_scales+1;
    end
    if(starve)starved_mx<=starved_mx+1;
    if(comp)used_mx<=used_mx+1;
    if(!brdy)blocked_b<=blocked_b+1;
    if(recycle && !read_available)reads_wait<=reads_wait+1;
    for(integer l=0;l<8;l=l+1)if(wen[l])begin
      if(wa[l]>=2048 || (wa[l]%512)/128!=output_head || seen[wa[l]]!==0)
        $fatal(1,"wrong native result address");
      if(wd[l]!==golden[expected_word(wa[l])] || (^wd[l])===1'bx)begin
        if(damage==5 && t==256 && wa[l]==512)
          $fatal(1,"EXPECTED_MXU_MISMATCH addr=512 got=%h want=%h",wd[l],golden[expected_word(wa[l])]);
        $fatal(1,"native MXU result t=%0d address=%0d got=%h want=%h",t,wa[l],wd[l],golden[expected_word(wa[l])]);
      end
      seen[wa[l]]<=1;tw<=tw+1;
    end
  end
end
task load_operands;
 begin
   if(!$value$plusargs("join_reads=%d",join_reads) || (join_reads!=0 && join_reads!=1)
      || (join_reads && mode!=1) || mode>1 || n>33)$fatal(1,"invalid native inference");
   if(damage==5 && (mode!=1 || first!=256 || n!=1))$fatal(1,"old-byte setup");
   mcmd='0;sample_id=0;loading_lane=0;
   $readmemh("act.hex",inputs,0,n*32-1);
   $readmemh("gold.hex",golden,0,n*6144-1);
   if((^inputs[n*32-1])===1'bx || (^golden[n*6144-1])===1'bx)$fatal(1,"incomplete ACT or gold");
   $display("LINK mx_depth=%0d recycle=%0d reserve=%0d",MXD,join_reads,DEPTH);
 end
endtask
task preload_act;
 begin
   paused_at=tick;
   sample_id=4*(t-first);aload=1;
   for(integer l=0;l<4;l=l+1)begin
     loading_lane=l;
     for(integer j=0;j<64;j=j+1)begin aindex=j*16;@(negedge clk);end
   end
   aload=0;repeat(4)@(negedge clk);
   if(tick-paused_at!=260 || !wr_idle || !rd_idle)$fatal(1,"ACT load accounting");
   hidden=hidden+tick-paused_at;
 end
endtask
`ifdef ADVANCE_MM
`include "native_schedule.svh"
`endif
task compute_window;
 begin
   sent_mx=0;got_mx=0;used_mx=0;starved_mx=0;valid_scales=0;tw=0;peak_mx=0;seen=0;
   reads_wait=0;blocked_b=0;t0_mm=tick;first_mx=0;
   active_mm=1;
`ifdef ADVANCE_MM
   accept_four;
`else
   for(integer g=0;g<4;g=g+1)begin
     if(ready_mm!==1)$fatal(1,"native MXU not ready");
     mcmd='0;mcmd.op=OP_MM;mcmd.flags=1;
     mcmd.w1=g*32768;mcmd.w3=g*128;
     mcmd.w4='h20080;mcmd.w5=256;mcmd.w6={g[6:0],1'b0,8'd4,16'd512};
     mx_start=1;@(negedge clk);mx_start=0;mx_go=1;@(negedge clk);mx_go=0;
     while(!done_mm && tick-t0_mm<100000)@(negedge clk);
     if(done_mm!==1 || head_mx!==g || sent_mx!=(g+1)*256 || got_mx!=sent_mx ||
        tw!=(g+1)*512 || valid_mx || brvalid || used_mx!=(g+1)*512)
       $fatal(1,"incomplete native MXU h=%0d req=%0d got=%0d writes=%0d compute=%0d",head_mx,sent_mx,got_mx,tw,used_mx);
   end
`endif
   if(!(&seen) || valid_scales!=2048)$fatal(1,"missing result or scale");
   active_mm=0;finished_at=tick;
 end
endtask
task audit_mxu;
 begin
   paused_at=tick;verify_on=1;emitted=0;
   for(integer i=0;i<2048;i=i+1)begin
     audit_addr=i;@(negedge clk);
     if(tdata[1][0]!==golden[expected_word(i)] || (^tdata[1][0])===1'bx)
        $fatal(1,"native TMEM audit address=%0d",i);
     emitted=emitted+1;
   end
   verify_on=0;
   if(tick-paused_at!=2048)$fatal(1,"audit time");
   hidden=hidden+tick-paused_at;
   $display("COMPUTE t=%0d requested=%0d delivered=%0d active=%0d starve=%0d first=%0d peak=%0d scales=%0d results=%0d readback=%0d start=%0d done=%0d check=%0d raw_busy=%0d reuse_busy=%0d hidden=%0d phase=%0d",
     t,sent_mx,got_mx,used_mx,starved_mx,first_mx,peak_mx,valid_scales,tw,emitted,
     t0_mm-start_tick,finished_at-start_tick,paused_at-start_tick,blocked_b,reads_wait,hidden,tick-hidden);
 end
endtask
