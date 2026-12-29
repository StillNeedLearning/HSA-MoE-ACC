// Isolate the upstream QST + native adapter. The two 64-byte memory
// channels are fixtures, not LiteDRAM. Paired command/data acceptance.
// Default: no computation in the read phase, verify the 128 KiB physical
// V stream. Optional NATIVE_COMPUTE attaches the MXU as the actual reader.
// 0 original, 1 WC16, 2 contiguous groups of 16, 3 contiguous row control.
module tb_native #(parameter integer SWW=1, FILL=1, HASH=1, WQD=32, DEPTH=64, MXD=16);
 import otpu_pkg::*;
 localparam integer SB=4*SWW, CHUNKS=16/SB, SZ=2112;
 reg clk=0,rst=1;
 always #5 clk=~clk;
 integer tick=0,mode,n,first,t,rdlat,wrlat,gate,damage;
 integer slot,h,op,nq,nscode,nscale,blocksw,start_tick,ustart,finish_tick;
 integer update_cycles,read_cycles,drain_cycles,flush,local_index,mask_now;
 integer fdi,reads,refill,write_v,write_s,partial,control_reads,write_0,write_1;
 integer sw_v,sw_s,stale,offered,returned,sent,taken,forwarded,part,low,high;
 reg [127:0] src[0:16415];
 reg [4127:0] q_rows[0:2051];
 reg [511:0] mem[0:SZ-1],published[0:SZ-1],wanted[0:SZ-1];
 wire wc=mode==1;
 wire direct=mode==0;
 wire [7:0] tok=slot[7:0];
 wire [1:0] nc,nwe,nwv,nrv,nrdy;
 wire [1:0][24:0] na;
 wire [1:0][511:0] nwd,nrd;
 wire [1:0][63:0] nm;
 wire [1:0][15:0] wdone;
 reg [1:0] rvq[0:127];
 reg [1:0][511:0] rdq[0:127];
 reg [1:0][15:0] cntq[0:127];
 integer master_writes[0:1];
 wire sw_ready,sw_req,wr_idle,rd_idle,brdy,brvalid;
 wire [31:0] sw_addr;
 wire [SB*8-1:0] sw_data;
 wire [SB-1:0] sw_be;
 wire [1023:0] brdata;
 wire reading=op==2,draining=op==3;
`ifdef NATIVE_COMPUTE
 integer join_reads,hidden=0;
 wire [31:0] traffic_time=tick-hidden;
 wire mx_req,read_available;
 wire [31:0] mx_addr;
 wire issue_req=reading && mx_req;
 wire [31:0] issue_addr=mx_addr;
`else
 wire [31:0] traffic_time=tick;
 wire join_reads=1'b1;
 wire issue_req=reading && offered<1024;
 wire [31:0] issue_addr=offered*32;
`endif
`ifdef WITH_REUSE
 reg start_merge=0;
 wire recycle=reading && flush && join_reads;
 wire recycle_req,recycle_write,lookup,merged,scan_active,scan_error;
 wire [12:0] wrd_index;
 wire [127:0] wrd_old;
 wire [31:0] recycle_addr,recycle_mask;
 wire [1023:0] recycle_data;
 wire b_req=recycle ? recycle_req : issue_req;
 wire [31:0] b_addr=recycle ? recycle_addr : issue_addr;
 wire b_we=recycle && recycle_write;
 wire [31:0] b_wmask=b_we ? recycle_mask : 0;
 wire [1023:0] b_wdata=b_we ? recycle_data : 0;
`else
 wire recycle=0;
 wire b_req=issue_req;
 wire [31:0] b_addr=issue_addr;
 wire b_we=0;
 wire [31:0] b_wmask=0;
 wire [1023:0] b_wdata=0;
`endif
 assign nrv=rvq[tick&127];
 assign nrd=rdq[tick&127];
 assign wdone=cntq[tick&127];
 assign nrdy[0]=!gate || (traffic_time%5!=1 && traffic_time%11!=7);
 assign nrdy[1]=!gate || (traffic_time%5!=3 && traffic_time%11!=9);
 otpu_native_dram #(.D(128),.NCH(2),.CB(64),.CHASH(HASH),.SW_FILL(FILL),.WQD(WQD),.SWW(SWW)) dut(
  .clk(clk),.rst(rst),.a_flush(1'b0),.a_req_x(1'b0),.a_we_x(1'b0),.a_addr_x(32'b0),
  .a_wdata_x(32'b0),.a_be_x(4'b0),.sw_rdy(sw_ready),.sw_req(sw_req),.sw_addr(sw_addr),
  .sw_wdata(sw_data),.sw_be(sw_be),.b_rdy(brdy),.b_req(b_req),.b_tag(1'b0),.b_we(b_we),
  .b_wmask(b_wmask),.b_wdata(b_wdata),.b_addr(b_addr),.b_par(^b_addr[31:5]),
  .b_rvalid(brvalid),.b_rdata(brdata),.w_req(1'b0),.w_addr(32'b0),.w_slot(9'b0),.w_one(1'b0),
  .wr_idle(wr_idle),.rd_idle(rd_idle),.n_cvalid(nc),.n_cready(nrdy),.n_cwe(nwe),
  .n_caddr(na),.n_wvalid(nwv),.n_wready(nrdy),.n_wdata(nwd),.n_wmask(nm),
  .n_rvalid(nrv),.n_rdata(nrd),.n_wdone(wdone),.n_wfree(12'b0),.p_cntg(22'b0));
`ifdef TRACE_SW
 `include "native_gather.svh"
`endif
 // Command order is memory order. Visibility to the other master is
 // delayed through n_wdone. Reads sample the data on command acceptance.
 always @(posedge clk) if(!rst) begin : fixture
   integer beat,rd,rf,wv,ws,pr,rc;
   tick<=tick+1;
   if(tick>3000000)$fatal(1,"native timeout t=%0d op=%0d h=%0d nq=%0d sent=%0d taken=%0d",t,op,h,nq,sent,taken);
   if(sw_req && sw_ready)begin
     if(sw_be=='0 || sw_addr>=33792)$fatal(1,"SW range");
     if(sw_addr<32768)sw_v<=sw_v+1;else sw_s<=sw_s+1;
   end
   rd=0;rf=0;wv=0;ws=0;pr=0;rc=0;
   for(integer c=0;c<2;c=c+1)begin
     if((nc[c] && nwe[c])!==nwv[c])$fatal(1,"paired native command and data");
     if(wr_idle && wdone[c]!==master_writes[c][15:0])$fatal(1,"wr_idle before write visibility");
     rvq[(tick+rdlat)&127][c]<=0;
     cntq[(tick+wrlat)&127][c]<=master_writes[c]+(nc[c] && nwe[c] && nrdy[c]);
     if(nc[c] && nrdy[c])begin
       beat=2*na[c]+(c ^ (HASH ? (^na[c]) : 1'b0));
       if(beat>=SZ || $isunknown(na[c]))$fatal(1,"channel range");
       if(nwe[c])begin
         if(!nm[c] || (reading && !recycle) || (FILL && !(&nm[c])))$fatal(1,"native mask or phase");
         if((mode==1 && !draining && !recycle && beat<2048) || ((draining || recycle) && beat>=2048))
            $fatal(1,"wrong visibility phase");
         if(recycle && (beat%4!=slot/64 || nm[c]!==64'hffffffffffffffff ||
            nwd[c]!==wanted[beat]))$fatal(1,"full beat mismatch addr=%0d",beat*64);
         for(integer b=0;b<64;b=b+1)
            if(nm[c][b])mem[beat][b*8+:8]<=nwd[c][b*8+:8];
         if(beat>=2048)ws++;else wv++;
         if(!(&nm[c]))pr++;
         master_writes[c]<=master_writes[c]+1;
         if(c==0)write_0<=write_0+1;else write_1<=write_1+1;
       end else begin
         if(reading)begin
           if(beat>=2048)$fatal(1,"non-V stream");
           rc++;
         end else begin
           if(!FILL)$fatal(1,"fill without SW_FILL");
           if(beat>=2048)rf++;else rd++;
         end
         rvq[(tick+rdlat)&127][c]<=1;
         rdq[(tick+rdlat)&127][c]<=mem[beat];
       end
     end
   end
   reads<=reads+rd;refill<=refill+rf;write_v<=write_v+wv;write_s<=write_s+ws;
   partial<=partial+pr;control_reads<=control_reads+rc;
 end
 // Real QST reads from a granted synchronous source. Its scale remains
 // external. SWW=1 delivers four contiguous bytes or one scatter byte.
 reg q_start=0,q_on=0,finish=0;
 cmd_t cmd;
 wire q_ready,q_done,q_want,q_req,q_we;
 wire [31:0] q_addr;
 wire [SB*8-1:0] q_data;
 wire [SB-1:0] q_be;
 wire [7:0] ren1,ren2;
 wire [7:0][31:0] ra1,ra2;
 reg [7:0][31:0] rd1,rd2;
 wire [4127:0] qsrc=q_rows[4*t+h];
 wire [31:0] base=direct ? 32768*h+slot : 262144+128*h;
 wire [31:0] scale=131072+1024*h+4*slot;
 wire is_scale=q_addr>=32768 && q_addr<33792;
 wire scratch=q_addr>=65536;
 wire [31:0] translated=mode==2 ? (h*32768+q_addr[4:2]*4096+slot*16)/4+q_addr[1:0]
                                          : 32*h+128*slot+q_addr[4:0];
 wire space,packed_busy,filled,boundary,dirty,wc_idle,wc_error;
 wire [15:0] local_mask,omask;
 wire [127:0] odata;
 wire ov,ir;
 wire packed_last=SWW==4 || q_addr[1:0]==3;
 reg [127:0] packing;
 wire [127:0] assembled;
 generate if(SWW==4)begin
    assign assembled=q_data;
 end else begin
    assign assembled={q_data,packing[95:0]};
 end endgenerate
 wire grant=!q_want || ((wc && scratch) ? (!packed_last || space) : sw_ready);
 wire head_done=wr_idle && (!wc || !packed_busy);
`ifdef ROW_BATCH
 `include "rows_bind.svh"
`else
 wire local_write=q_on && q_req && scratch && wc;
 wire send_direct=q_on && q_req && !(scratch && wc);
`endif
 wire [31:0] out_byte=256*taken+16*(slot/16)+part*SB;
 assign sw_req=draining ? ov : send_direct;
`ifdef ROW_BATCH
 assign sw_addr=draining ? out_byte/4 : tagged_addr;
`else
 assign sw_addr=draining ? out_byte/4 : (scratch ? translated : q_addr);
`endif
 assign sw_data=draining ? odata[8*part*SB+:8*SB] : q_data;
 assign sw_be=draining ? omask[part*SB+:SB] : q_be;
 otpu_quant #(.D(128),.LANES(8),.TLANES(8),.GR(16),.XD(32),.SWW(SWW),.PW(SWW==4?2:1)) quant(
  .clk(clk),.rst(rst),.cmd(cmd),.start(q_start),.rdy(q_ready),.done(q_done),.gnt(grant),
  .t_ren(ren1),.t_raddr(ra1),.t_rdata(rd1),.t_ren2(ren2),.t_raddr2(ra2),.t_rdata2(rd2),
  .t_rdata3(32'd0),.a_want(q_want),.a_rdy(1'b1),.wr_idle(head_done),
  .a_req(q_req),.a_we(q_we),.a_addr(q_addr),.a_wdata(q_data),.a_be(q_be));
`ifndef ROW_BATCH
 always @(posedge clk)if(!rst && q_on)begin
   for(integer j=0;j<8;j=j+1)begin
     if(grant && ren1[j])begin
       if(ra1[j]>=128)$fatal(1,"TMEM A");
       rd1[j]<=qsrc[32*ra1[j]+:32];
     end
     if(grant && ren2[j])begin
       if(ra2[j]>=128)$fatal(1,"TMEM B");
       rd2[j]<=qsrc[32*ra2[j]+:32];
     end
   end
   if(q_want && !grant)blocksw<=blocksw+1;
   if(q_req)begin
     if(!grant || !q_want || !q_we)$fatal(1,"QST grant");
     if(is_scale)begin
       if(nscale || nq || q_addr!==scale/4 || q_be!==(SB'(15)<<(scale%SB)) ||
          q_data[8*(scale%SB)+:32]!==qsrc[4127:4096])$fatal(1,"scale");
       nscale<=1;
     end else if(direct)begin
       if(!nscale || nq>=128 || q_addr!==(base+256*nq)/4 || q_be!==(SB'(1)<<(slot%SB)) ||
          q_data[8*(slot%SB)+:8]!==src[t*32+h*8+nq/16][8*(nq%16)+:8])$fatal(1,"scatter data");
       nq<=nq+1;
     end else begin
       if(!nscale || nq>=128 || q_addr!==(base+nq)/4 || q_be!=={SB{1'b1}} ||
          q_data!==src[t*32+h*8+nq/16][8*(nq%16)+:8*SB])
          $fatal(1,"packed data m=%0d h=%0d nq=%0d addr=%h mask=%h",mode,h,nq,q_addr,q_be);
       nq<=nq+SB;
       if(wc && SWW==1)packing[32*q_addr[1:0]+:32]<=q_data;
     end
   end
   if(q_done && !head_done)$fatal(1,"premature head");
 end
`endif
 // Read only the affected 16-byte word of each row through the real
 // forwarder. The other 15 words are already identical in published and
 // wanted. A later serial scan sends only valid bytes to port SW.
 wire relevant=wc && reading && brvalid && returned[0]==tok[7];
 wire plain_ri=relevant || (draining && sent<512);
 wire [12:0] plain_word=draining ? {sent[8:0],tok[7:4]} : {returned[9:1],tok[7:4]};
 wire [127:0] plain_old=reading ? brdata[tok[6:4]*128+:128] : 128'b0;
`ifdef WITH_REUSE
 wire ri=recycle ? lookup : plain_ri;
 wire [12:0] row_word=recycle ? wrd_index : plain_word;
 wire [127:0] old=recycle ? wrd_old : plain_old;
 `include "native_reuse_bind.svh"
`else
 wire ri=plain_ri;
 wire [12:0] row_word=plain_word;
 wire [127:0] old=plain_old;
`endif
 wire accept=reading || (draining && sw_ready && part==high);
 vcombine #(.GROUP(16),.BANKS(4)) unit_wc(.clk(clk),.rst(rst),.packing_busy(packed_busy),
   .scan_complete(finish),.scan_failure(1'b0),
   .fill_valid(local_write && packed_last),.fill_ready(space),.slot(tok),.fill_data(assembled),
   .filled(filled),.boundary(boundary),.dirty(dirty),.ri_valid(ri),.ri_ready(ir),.r_word(row_word),
   .ri_data(old),.ro_valid(ov),.ro_ready(accept),.ro_data(odata),.ro_mask(omask),
   .flush(1'b0),.wr_idle(wc_idle),.fault(wc_error),.dirty_mask(local_mask),
   .aw_ready(1'b0),.w_ready(1'b0),.b_valid(1'b0),.b_resp(2'b00));
 always @(posedge clk)if(!rst)begin : data_proof
   integer q;
   if(wc_error)$fatal(1,"WC protocol");
   if(b_req && brdy && !b_we)offered<=offered+1;
   if(brvalid)begin
     if(!reading || returned>=1024 || brdata!=={published[2*returned+1],published[2*returned]})
        $fatal(1,"B read order or bytes t=%0d index=%0d",t,returned);
     returned<=returned+1;
   end
   if(relevant)begin
     if(!ir)$fatal(1,"cannot stall a native read");
     if(old!==wanted[4*(returned/2)+slot/64][(slot/16%4)*128+:128])stale<=stale+1;
   end
   if(ov && reading)begin
     q=4*forwarded+slot/64;
     if(forwarded>=512 || omask!==mask_now[15:0] ||
        (damage==1 ? published[q][(slot/16%4)*128+:128] : odata)!==wanted[q][(slot/16%4)*128+:128])
       $fatal(1,"forward mismatch t=%0d row=%0d",t,forwarded);
     forwarded<=forwarded+1;
   end
   if(draining)begin
     if(ri && ir)sent<=sent+1;
     if(ov && sw_ready)begin
       if(taken>=512 || omask!==mask_now[15:0])$fatal(1,"drain mask");
       if(part==high)begin part<=low;taken<=taken+1;end
       else part<=part+1;
     end
   end
 end
 task compare_all;
   for(integer k=0;k<SZ;k=k+1)begin
     if(mem[k]!==published[k])$fatal(1,"published memory differs t=%0d block=%0d",t,k);
     if((!wc || !dirty || k>=2048) && published[k]!==wanted[k])$fatal(1,"logical memory differs");
     if(wc && dirty && k<2048)begin
       for(integer b=0;b<4;b=b+1)
         if((4*k+b)%16!=slot/16 && published[k][128*b+:128]!==wanted[k][128*b+:128])
           $fatal(1,"change outside dirty word");
     end
   end
 endtask
`ifdef ROW_BATCH
 `include "rows_update.svh"
`else
 task update;
   integer a;
   begin
     for(h=0;h<4;h=h+1)begin
       #1;
       if(!q_ready || !wr_idle)$fatal(1,"head not ready t=%0d h=%0d",t,h);
       nq=0;nscale=0;cmd='0;
       cmd.op=OP_QST;cmd.flags=1;cmd.w2=base;cmd.w3=scale;
       cmd.w4=32'h10001;cmd.w5=128;cmd.w6=128;cmd.w7=direct ? 256 : 1;
       ustart=tick;q_on=1;q_start=1;
       @(negedge clk);q_start=0;
       while(!q_done && tick-ustart<100000)@(negedge clk);
       if(q_done!==1 || nq!=128 || nscale!=1 || !head_done || !wr_idle)
         $fatal(1,"incomplete QST h=%0d nq=%0d nscale=%0d",h,nq,nscale);
       q_on=0;
       wanted[scale/64][(scale%64)*8+:32]=qsrc[4127:4096];
       published[scale/64]=wanted[scale/64];
       for(integer i=0;i<128;i=i+1)begin
         if(mode==2)a=h*32768+(i/16)*4096+slot*16+(i%16);
         else if(mode==3)a=slot*512+h*128+i;
         else a=h*32768+i*256+slot;
         wanted[a/64][(a%64)*8+:8]=src[32*t+8*h+i/16][(i%16)*8+:8];
         if(!wc)published[a/64]=wanted[a/64];
       end
     end
     if(wc)begin
        mask_now=mask_now | (1<<(slot%16));
        if(!dirty || wc_idle || local_mask!==mask_now[15:0] || boundary!==((slot%16)==15))
           $fatal(1,"not all four heads stored");
     end
     compare_all();
   end
 endtask
`endif
`ifdef NATIVE_COMPUTE
 `include "native_compute.svh"
`endif
 task stream_b;
   begin
     op=2;offered=0;returned=0;forwarded=0;stale=0;
`ifdef WITH_REUSE
     start_merge=flush && join_reads;
`endif
     @(negedge clk);
`ifdef WITH_REUSE
     start_merge=0;
`endif
`ifdef NATIVE_COMPUTE
     compute_window();
`endif
     while(returned<1024 || !rd_idle || ov)@(negedge clk);
     if(returned!=1024 || offered!=1024 || control_reads!=2048 || forwarded!=(wc?512:0))
       $fatal(1,"native read coverage");
`ifdef WITH_REUSE
     if(!flush || !join_reads)op=0;
`else
     op=0;
`endif
   end
 endtask
 task drain_all;
   begin
     op=3;sent=0;taken=0;low=0;high=(slot%16)/SB;
     while(((mask_now>>(low*SB))&((1<<SB)-1))==0 && low<CHUNKS)low++;
     part=low;
     if(low>high || !dirty || !wr_idle)$fatal(1,"drain range");
     @(negedge clk);
     while(taken<512 || !wr_idle)@(negedge clk);
     if(ov || sent!=512 || taken!=512 || !dirty || wc_idle)$fatal(1,"drain incomplete");
     finish=1;@(negedge clk);finish=0;
     op=0;
     if(!wc_idle || dirty || !wr_idle)$fatal(1,"fence incomplete");
     for(integer i=0;i<2048;i=i+1)published[i]=wanted[i];
     compare_all();
   end
 endtask
 initial begin
   if(!$value$plusargs("mode=%d",mode) || !$value$plusargs("first=%d",first) ||
      !$value$plusargs("steps=%d",n) || !$value$plusargs("read=%d",rdlat) ||
      !$value$plusargs("write=%d",wrlat) || !$value$plusargs("gate=%d",gate) ||
      !$value$plusargs("damage=%d",damage))$fatal(1,"missing options");
   if(mode<0 || mode>3 || first<256 || n<1 || first+n>513 || rdlat<1 || rdlat>=128 ||
      wrlat<1 || wrlat>=128 || (SWW!=1 && SWW!=4))$fatal(1,"config");
   $readmemh("qst.hex",q_rows);$readmemh("incoming.hex",src);$readmemh("initial.hex",mem);
`ifdef NATIVE_COMPUTE
   load_operands();
`endif
   if($isunknown(mem[SZ-1]) || $isunknown(src[16415]) || $isunknown(q_rows[2051]))
     $fatal(1,"missing input");
   for(integer i=0;i<SZ;i=i+1)begin wanted[i]=mem[i];published[i]=mem[i];end
   cmd='0;op=0;h=0;t=first;slot=first%256;mask_now=0;offered=0;returned=0;
   part=0;high=0;low=0;taken=0;sent=0;master_writes[0]=0;master_writes[1]=0;
   for(integer p=0;p<128;p=p+1)begin rvq[p]='0;rdq[p]='0;cntq[p]='0;end
   $display("NCONFIG mode=%0d first=%0d n=%0d rd=%0d wr=%0d gate=%0d width=%0d hash=%0d fill=%0d depth=%0d",
             mode,first,n,rdlat,wrlat,gate,SWW,HASH,FILL,WQD);
   repeat(6)@(negedge clk);rst=0;
   repeat(3)@(negedge clk);
   for(t=first;t<first+n;t=t+1)begin
`ifdef NATIVE_COMPUTE
     preload_act();
`endif
     slot=t%256;op=1;
     start_tick=tick;reads=0;refill=0;write_v=0;write_s=0;partial=0;control_reads=0;
     write_0=0;write_1=0;blocksw=0;sw_v=0;sw_s=0;
     update();
     update_cycles=tick-start_tick;
     flush=wc && (boundary || t==first+n-1);
     stream_b();
     read_cycles=tick-start_tick-update_cycles;
`ifdef WITH_REUSE
     if(flush && join_reads)begin
       while(!merge_complete)@(negedge clk);
       if(issued_merge!=512 || !wr_idle || !rd_idle || !dirty || wc_idle ||
          write_v!=512 || reads || sw_v || scan_error)$fatal(1,"reuse did not retire safely");
       finish=1;@(negedge clk);finish=0;
       if(!wc_idle || dirty || scan_active || scan_error)$fatal(1,"failed publish");
       op=0;
       for(integer i=0;i<2048;i=i+1)published[i]=wanted[i];
       compare_all();
       $display("RECYCLE t=%0d depth=%0d writes=%0d peak=%0d issued=%0d blocked=%0d busy=%0d last=%0d release=%0d",
           t,DEPTH,issued_merge,depth_peak,reserve_peak,shortage,b_stall,final_write-start_tick,tick-start_tick);
     end else if(flush)drain_all();
`else
     if(flush)drain_all();
`endif
     drain_cycles=tick-start_tick-update_cycles-read_cycles;
     if(!wr_idle || !rd_idle || (wc && flush && !wc_idle))$fatal(1,"idle");
     $display("NSTEP t=%0d update=%0d read=%0d drain=%0d total=%0d reqs=%0d codes=%0d scales=%0d r_v=%0d r_s=%0d w_v=%0d w_s=%0d partial=%0d c0=%0d c1=%0d scan=%0d stalls=%0d mask=%0d forwarded=%0d stale=%0d flush=%0d released=%0d",
       t,update_cycles,read_cycles,drain_cycles,tick-start_tick,sw_v+sw_s,sw_v,sw_s,reads,refill,write_v,write_s,
       partial,write_0,write_1,control_reads,blocksw,mask_now,forwarded,stale,flush,wr_idle && wc_idle);
     if(flush)mask_now=0;
`ifdef NATIVE_COMPUTE
     audit_mxu();
`endif
   end
   if(!wr_idle || !rd_idle || !wc_idle)$fatal(1,"unpaid final write");
   fdi=$fopen("final.hex","w");if(!fdi)$fatal(1,"snapshot");
   for(integer j=0;j<SZ;j=j+1)$fdisplay(fdi,"%0128h",mem[j]);
   $fclose(fdi);
`ifdef TRACE_SW
   $fclose(gather_fd);
`endif
   $display("ALL PASS");$finish;
 end
endmodule
