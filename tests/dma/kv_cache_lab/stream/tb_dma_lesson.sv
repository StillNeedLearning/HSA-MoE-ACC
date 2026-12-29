// Use the unmodified upstream DMA's chunk interface, not an AXI adapter.
// The memory model grants whole aligned 128-byte chunks. Completions are
// ordered. A write takes effect only at its simulated acknowledgement.
module tb_dma_lesson;
 import otpu_pkg::*;
 reg clk=0,rst=1,start=0,host=0,probe=0;
 always #5 clk=~clk;
 cmd_t cmd;
 wire rdy,done,err,held,req,we;
 wire [31:0] wmask,addr;
 wire [1023:0] wdata;
 reg [1023:0] reply;
 wire [7:0] ren,wen;
 wire [7:0][31:0] ra,wa,wd;
 wire [1:0][7:0][31:0] td;
 reg [31:0] peek=0;
 wire [31:0] unused_y[8];
 for(genvar k=0;k<8;k=k+1)assign unused_y[k]=0;
 reg [31:0] dram[0:8191];
 integer cyc=0,begin_op,seqno,op,mode,lag,extra,rdelay;
 integer rp,rg,wp,wg,release_at,held_count;
 integer rdq[0:255],rwhen[0:255],wrq[0:255],wwhen[0:255];
 reg [1023:0] wq[0:255];
 reg [31:0] mq[0:255];
 integer ss,dd,num,tm,want_poll;
 reg [31:0] first_flag,next_flag;
 wire [31:0] age=cyc-begin_op;
 wire grant=mode==0 || (age%7!=2 && age%7!=3 && age%5!=0);
 wire rv=(rg<rp) && cyc>=rwhen[rg];
 wire raw_idle=wg==wp;
 wire released=raw_idle && cyc>=release_at;
 // No QST is active during these ordinary transfers. Its real head-idle
 // output is high, even while DMA writes or an external tail are pending.
 // Mode 2 deliberately sends that local status to the DMA (negative test).
 wire q_private,public_fence,q_fault;
 qst_guard completion(.clk(clk),.rst(rst),.start(1'b0),.authorized(1'b1),.occupied(1'b0),
  .at_boundary(1'b0),.dirty(cyc<release_at),.layer(3'd1),.head(2'b0),.slot(8'b0),
  .local_accept(1'b0),.packing(1'b0),.token_stored(1'b0),.scale_accept(1'b0),.scale_reply(1'b0),
  .scale_status(2'b0),.cache_idle(cyc>=release_at),.other_idle(raw_idle),.cache_fault(1'b0),
  .head_idle(q_private),.external_idle(public_fence),.fault(q_fault));
 wire idle=(mode==2) ? q_private : public_fence;
 wire [31:0] lane0=wd[0],lane1=wd[1],lane7=wd[7];
 wire [7:0] audit={7'b0,probe};
 wire [7:0] mem_wen=host ? 8'd1 : wen;
 wire [7:0][31:0] mem_wa=host ? {224'b0,peek} : wa;
 wire [7:0][31:0] mem_wd=host ? {224'b0,32'd99} : wd;
 otpu_tmem #(.WORDS(4096),.LANES(8),.NRP(2),.NWP(1),.IMPL(0)) mem(
  .clk(clk),.clk_f(clk),.rst(rst),.r_en({audit,ren}),.r_req({audit,ren}),
  .r_addr({224'b0,peek,ra}),.r_ben(16'b0),.r_bad(512'b0),.r_data(td),
  .w_en(mem_wen),.w_req(mem_wen),.w_gnt(1'b1),.w_addr(mem_wa),.w_data(mem_wd),.dump(1'b0));
 otpu_dma #(.D(128),.LANES(8),.DEPTH(128),.LDQ(1),.HAS_DSTEP(0)) dma(
  .clk(clk),.rst(rst),.cmd(cmd),.start(start),.rdy(rdy),.done(done),.err(err),.ww_held(held),
  .b_req(req),.b_gnt(grant),.b_we(we),.b_addr(addr),.b_wmask(wmask),.b_wdata(wdata),
  .b_rvalid(rv),.b_rdata(reply),.wr_idle(idle),
  .t_ren(ren),.t_raddr(ra),.t_rdata(td[0]),.t_wen(wen),.t_waddr(wa),.t_wdata(wd),
  .ss_gnt(1'b0),.ss_y_v(1'b0),.ss_y_d(unused_y),.ss_o_v(1'b0),.ss_o_d(32'b0),.act_busy(1'b0));
 always @* begin
   reply=0;
   if(rv)begin
     for(integer j=0;j<32;j=j+1)reply[32*j+:32]=dram[rdq[rg]+j];
     // First N-1 polls miss. The Nth response sees the new DRAM value.
     if(op==3)reply[(ss%32)*32+:32]=rg+1>=want_poll ? next_flag : first_flag;
   end
 end
 function automatic integer chunks(input integer p,n);
   chunks=n==0 ? 0 : ((p%32)+n+31)/32;
 endfunction
 function automatic [31:0] mask_at(input integer p,n,at);
   for(integer j=0;j<32;j=j+1)mask_at[j]=at+j>=p && at+j<p+n;
 endfunction
 function automatic integer value(input integer k);
   value=10*(k+1);
 endfunction
 integer last_wr,last_ack,last_return,stall;
 reg on=0;
 reg [4095:0] seen_in,seen_out;
 always @(posedge clk)begin
   cyc<=cyc+1;
   if(cyc>2000000)$fatal(1,"lesson timeout");
   if(rst)begin
     rp<=0;rg<=0;wp<=0;wg<=0;release_at<=0;held_count<=0;
     last_wr<=-1;last_ack<=-1;last_return<=-1;stall<=0;
     seen_in<=0;seen_out<=0;
   end else begin
     if(q_fault || !q_private || public_fence!==released)$fatal(1,"guard disagreement");
     if(held)held_count<=held_count+1;
     if(req && !grant)stall<=stall+1;
     if(req && grant)begin
       if(addr[4:0]!==0 || addr>=8192 || (addr%1024)+32>1024 || !on)
         $fatal(1,"DMA alignment or unsolicited request");
       if(!we)begin
         if(op==2 || rp>=255 || addr!==(ss/32)*32+(op==1 ? 32*rp : 0))$fatal(1,"B read address");
         rdq[rp]<=addr;rwhen[rp]<=cyc+rdelay;rp<=rp+1;
         if(seqno<5 || op==3)$display("D_EVENT id=%0d op=%0d kind=1 at=%0d addr=%0d mask=0 data=0",seqno,op,cyc-begin_op,addr);
       end else begin
         if(op!=2 || wp>=255 || addr!==(dd/32)*32+32*wp || wmask!==mask_at(dd,num,addr))
           $fatal(1,"B write address or mask");
         for(integer j=0;j<32;j=j+1)
           if(wmask[j] && wdata[32*j+:32]!==value(addr+j-dd))$fatal(1,"ST payload");
         wrq[wp]<=addr;wwhen[wp]<=cyc+lag;wq[wp]<=wdata;mq[wp]<=wmask;wp<=wp+1;
         last_wr<=cyc;release_at<=cyc+lag+extra;
         if(seqno<5)$display("D_EVENT id=%0d op=%0d kind=4 at=%0d addr=%0d mask=%0d data=0",seqno,op,cyc-begin_op,addr,wmask);
       end
     end
     if(rv)begin
       rg<=rg+1;last_return<=cyc;
       if(seqno<5 || op==3)$display("D_EVENT id=%0d op=%0d kind=2 at=%0d addr=%0d mask=0 data=%0d",seqno,op,cyc-begin_op,rdq[rg],reply[32*((op==3 || rg==0)?ss%32:0)+:32]);
     end
     if(wg<wp && cyc>=wwhen[wg])begin
       for(integer k=0;k<32;k=k+1)if(mq[wg][k])dram[wrq[wg]+k]<=wq[wg][32*k+:32];
       if(seqno<5)$display("D_EVENT id=%0d op=2 kind=5 at=%0d addr=%0d mask=%0d data=0",seqno,cyc-begin_op,wrq[wg],mq[wg]);
       wg<=wg+1;last_ack<=cyc;
     end
     for(integer j=0;j<8;j=j+1)begin
       if(wen[j])begin
         if(host || !on || op==2 || wa[j]<tm || wa[j]>=tm+num || seen_in[wa[j]])
           $fatal(1,"TMEM write location");
         if(op==1 && wd[j]!==value(wa[j]-tm))$fatal(1,"LD payload");
         if(op==3 && (j!=0 || wd[j]!==next_flag))$fatal(1,"WAITW did not deliver full word");
         seen_in[wa[j]]<=1;
         if(seqno<5 || op==3)$display("D_EVENT id=%0d op=%0d kind=3 at=%0d addr=%0d mask=%0d data=%0d",seqno,op,cyc-begin_op,wa[j],j,wd[j]);
       end
       if(ren[j])begin
         if(op!=2 || ra[j]<tm || ra[j]>=tm+num || seen_out[ra[j]])$fatal(1,"TMEM read location");
         seen_out[ra[j]]<=1;
         if(seqno<5)$display("D_EVENT id=%0d op=2 kind=6 at=%0d addr=%0d mask=%0d data=0",seqno,cyc-begin_op,ra[j],j);
       end
     end
   end
 end

 task clear;
 begin
    on=0;rst=1;start=0;cmd='0;probe=0;host=0;op=0;
    repeat(4)@(negedge clk);rst=0;@(negedge clk);
    if(!rdy || done || err || held)$fatal(1,"DMA reset");
 end endtask
 task paint(input integer a);
 begin
    peek=a;host=1;@(negedge clk);host=0;
 end endtask
 task check_word(input integer a,input reg [31:0] expected);
 begin
    peek=a;probe=1;@(negedge clk);probe=0;
    if(td[1][0]!==expected)$fatal(1,"TMEM %0d got %08h expected %08h",a,td[1][0],expected);
 end endtask
 task issue(input integer action);
 begin
   if(!rdy || done || err)$fatal(1,"not ready");
   op=action;on=1;begin_op=cyc;start=1;
   @(negedge clk);start=0;
   while(!done && !err && cyc-begin_op<50000)@(negedge clk);
   if((done!==1 && err!==1) || (done && err))$fatal(1,"missing or conflicting completion");
 end endtask
 task transfer(input integer id,src,dst,amount,stall_pattern,write_delay,external_tail);
 integer t_ld,t_st,wait_ld,wait_st,post,seen,cut,received;
 begin
   clear;seqno=id;mode=stall_pattern;lag=write_delay;extra=external_tail;rdelay=4;
   ss=src;dd=dst;num=amount;tm=100;
   for(integer k=0;k<num;k=k+1)dram[ss+k]=value(k);
   for(integer k=dd-32;k<dd+num+32;k=k+1)dram[k]=99;
   paint(tm-1);paint(tm+num);
   cmd='0;cmd.op=OP_LD;cmd.w1=4*ss;cmd.w2=tm;cmd.w3=num;
   issue(1);t_ld=cyc-begin_op;wait_ld=stall;
   if(err || !rdy || rp!=chunks(ss,num) || rp!=rg || wp || wg)$fatal(1,"LD completion");
   for(integer k=0;k<num;k=k+1)if(!seen_in[tm+k])$fatal(1,"lost LD word");
   @(negedge clk);on=0;if(done || err)$fatal(1,"duplicate LD");
   check_word(tm-1,99);check_word(tm+num,99);
   for(integer k=0;k<num;k=k+1)check_word(tm+k,value(k));
   cmd='0;cmd.op=OP_ST;cmd.w1=4*dd;cmd.w2=tm;cmd.w3=num;
   issue(2);t_st=cyc-begin_op;wait_st=stall-wait_ld;
   cut=last_wr<0 ? 0 : last_wr-begin_op;
   post=wg;seen=released;
   if(err || !rdy || wp!=chunks(dd,num) || rp!=rg || rp!=chunks(ss,num))$fatal(1,"ST completion");
   if((mode==2 && (seen || post==wp)) || (mode!=2 && (!seen || post!=wp)))$fatal(1,"wrong fence result");
   for(integer k=0;k<num;k=k+1)if(!seen_out[tm+k])$fatal(1,"lost ST word");
   @(negedge clk);on=0;if(done || err)$fatal(1,"duplicate ST");
   while(!released)@(negedge clk);
   received=last_ack<0 ? 0 : last_ack-begin_op;
   if(wg!=wp || (num!=0 && received-cut!=lag))$fatal(1,"write acknowledgement");
   for(integer k=dd-32;k<dd+num+32;k=k+1)
     if(dram[k]!==((k<dd || k>=dd+num)?99:value(k-dd)))$fatal(1,"DRAM guard or payload");
   $display("DMA_LESSON id=%0d source=%0d target=%0d size=%0d pattern=%0d delay=%0d external=%0d loads=%0d stores=%0d ld=%0d st=%0d last_wr=%0d last_ack=%0d at_done=%0d safe=%0d ld_blocks=%0d st_blocks=%0d",id,ss,dd,num,mode,lag,extra,rp,wp,t_ld,t_st,cut,received,post,seen,wait_ld,wait_st);
 end endtask

 task wait_word(input integer id,input integer polls,spacing,deadline,latency,cmp,
                input reg [31:0] mask,reference,oldflag,newflag,input integer timeout_expected);
 integer time_done;
 begin
   clear;seqno=id;mode=0;lag=4;extra=0;rdelay=latency;
   ss=1023;tm=100;num=1;want_poll=polls;first_flag=oldflag;next_flag=newflag;
   paint(tm-1);paint(tm);paint(tm+1);
   cmd='0;cmd.op=OP_WAITW;cmd.w1=4*ss;cmd.w2=tm;cmd.w3=reference;cmd.w4=mask;
   cmd.w5=spacing;cmd.w6=deadline;cmd.flags=cmp;
   issue(3);time_done=cyc-begin_op;
   if(err!==timeout_expected[0] || done===timeout_expected[0] || rp==0 || rp!=rg ||
      wp || wg || (timeout_expected && rdy) || (!timeout_expected && !rdy))$fatal(1,"WAITW status");
   @(negedge clk);
   if(done || held || held_count!=1-timeout_expected || seen_in[tm]!==!timeout_expected)
     $fatal(1,"WAITW completion count");
   repeat(5)begin
     if(err!==timeout_expected[0] || req || (|wen) || done || held)$fatal(1,"WAITW not terminal");
     @(negedge clk);
   end
   on=0;
   check_word(tm-1,99);check_word(tm,timeout_expected?99:next_flag);check_word(tm+1,99);
   $display("WAIT_LESSON id=%0d trigger=%0d interval=%0d deadline=%0d latency=%0d cmp=%0d mask=%0d reference=%0d before=%0d after=%0d polls=%0d last_reply=%0d elapsed=%0d failed=%0d written=%0d held=%0d",id,polls,spacing,deadline,latency,cmp,mask,reference,oldflag,newflag,rg,last_return-begin_op,time_done,err,seen_in[tm],held_count);
 end endtask

 integer seq;
 initial begin
   cmd='0;mode=0;lag=4;rdelay=4;extra=0;tm=100;num=0;ss=0;dd=0;
   transfer(0,1023,2047,3,0,8,0);
   transfer(1,1023,2047,3,1,8,0);
   transfer(2,1023,2047,3,1,24,0);
   transfer(3,1023,2047,3,1,24,15);
   transfer(4,1023,2047,3,2,24,15);
   transfer(5,1023,2047,0,1,8,0);
   transfer(6,991,4095,1041,1,24,0);
   seq=7;
   for(integer off=0;off<32;off=off+1)begin
     for(integer j=0;j<7;j=j+1)begin
       transfer(seq,992+off,2016+((off+7*j)%32),
                j==0?1:j==1?3:j==2?8:j==3?31:j==4?32:j==5?33:65,1,1+j*4,j%3);
       seq=seq+1;
     end
   end
   // NE, EQ and signed-difference GE. A mask changes the condition only.
   wait_word(301,1,0,0,4,0,'1,7,0,7,0);
   wait_word(302,3,0,0,4,0,'1,7,0,7,0);
   wait_word(303,3,7,0,4,0,'1,7,0,7,0);
   wait_word(304,2,2,100,4,1,255,1,1,32'hABCD0002,0);
   wait_word(305,2,2,100,4,2,255,5,4,32'hAAAA0006,0);
   wait_word(306,99,2,21,4,0,'1,7,0,7,1);
   wait_word(307,1,0,2,15,0,'1,7,0,7,0);
   wait_word(308,2,0,2,15,0,'1,7,0,7,1);
   wait_word(309,2,1,100,4,0,255,90,0,32'hABCD005A,0);
   clear;$display("ALL PASS");$finish;
 end
endmodule
