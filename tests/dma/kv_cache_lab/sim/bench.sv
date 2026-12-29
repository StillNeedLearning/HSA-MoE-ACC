// OpenTPU KV experiment. Simulation top, with real MXU, ACT RAM, TMEM and five register slices.
// variant: 0=A128, 1=original split, 2=B16 lookahead, 3=original whole.
// 4=original whole + FIFO, 5=original whole + FIFO and lookahead.
// mode: 0=ideal, 1=periodic, 2=replay, 3=replay with longer B delay.
// 4/5: same two delays with no clock restart between heads or MM commands.
// sample: 5*position_index + lane (0=fixed test, 1..4=Q-derived). See reference.py.
module bench;
import otpu_pkg::*;
reg clk=0,rst=1,start=0,go=0;
always #5 clk=~clk;
cmd_t cmd;
integer cyc=0;
always @(posedge clk) cyc<=cyc+1;

wire req,ready,done,comp,arq,starve,grant;
wire [31:0] addr;
reg rv=0;
reg [1023:0] data;
wire [7:0] wen,ren;
wire [7:0][31:0] wa,wd,ra;
wire [1:0][7:0][31:0] tdata;
wire [15:0] actblk,actblk2;
wire [1:0] actren,acthi;
wire [7:0] actgrp;
wire [2047:0] actdata;
wire [127:0] actscale;
reg [1055:0] inputs[0:159];
reg [31:0] golden[0:30719];
reg [7:0] pauses[0:32767];
integer sample_id;
reg aload=0;
reg [31:0] aindex=0;
wire [1055:0] arow=inputs[sample_id*8+aindex/128];
wire [127:0] piece=arow[(aindex%128)*8+:128];
otpu_actram #(.D(128),.MCOLS(2),.BLOCKS(16),.LANES(16)) actmem (
 .clk(clk),.rst(rst),.we({16{aload}}),.w_row(8'b0),.w_idx(aindex),.w_data(piece),
 .w_dup(1'b0),.w_off(8'b0),.swe(aload && aindex%128==0),.s_row(8'b0),.s_blk(aindex[22:7]),
 .s_data({32'b0,arow[1055:1024]}),
 .d_we(16'b0),.d_row(8'b0),.d_idx(32'b0),.d_data(128'b0),.d_swe(1'b0),
 .d_srow(8'b0),.d_sblk(16'b0),.d_sdata(64'b0),
 .ren(actren),.r_use(comp),.r_blk(actblk),.r_blk2(actblk2),.r_hi(acthi),
 .r_grp(actgrp),.r_data(actdata),.r_scale(actscale));

// The first read port belongs exclusively to the MXU. Port 1 audits the final
// 512 words only after done. No external TMEM contention is injected here.
reg verify_on=0;
reg [31:0] audit_addr=0;
wire [7:0] audit_en={7'b0,verify_on};
otpu_tmem #(.WORDS(1024),.LANES(8),.NRP(2),.NWP(1),.IMPL(0)) tmem (
 .clk(clk),.clk_f(clk),.rst(rst),.r_en({audit_en,ren}),.r_req({audit_en,ren}),
 .r_addr({224'b0,audit_addr,ra}),.r_ben(16'b0),.r_bad(512'b0),.r_data(tdata),
 .w_en(wen),.w_req(wen),.w_gnt(1'b1),.w_addr(wa),.w_data(wd),.dump(1'b0));
otpu_mxu #(.D(128),.MCOLS(2),.DEPTH(16),.LANES(8),.WG(1)) dut(
 .clk(clk),.clk_f(clk),.rst(rst),.start(start),.go(go),.cmd(cmd),.rdy(ready),.done(done),
 .computing(comp),.pf_starve(starve),.act_data(actdata),.act_scale(actscale),
 .act_ren(actren),.act_blk(actblk),.act_blk2(actblk2),.act_grp(actgrp),.act_hi(acthi),
 .a_req(arq),.a_gnt(1'b0),.a_rvalid(1'b0),.a_rdata(256'b0),
 .b_req(req),.b_addr(addr),.b_gnt(grant),.b_rvalid(rv),.b_rdata(data),
 .w_gnt(1'b0),.w_bv(1'b0),.w_bd(1024'b0),
 .p_clk(clk),.p_we(1'b0),.p_q(2'b0),.p_slot(20'b0),.p_d(1024'b0),.p_cnt(6'b0),
 .t_rdata(tdata[0]),.t_ren(ren),.t_raddr(ra),.t_gnt(1'b1),.t_lost(1'b0),
 .t_wen(wen),.t_waddr(wa),.t_wdata(wd));

integer since,rt0;
integer mode,beats,bursts,rows,phys,step_words;
reg grp,stress,orig,whole,splitO,use_fifo;
integer cap,lim,delayB,t,h,seg,base,per,slot;
integer variant,credit,peakbuf,peakbus;
integer t0,t1,t2,totstall,totwait,totused,totpeak,head0;
integer valid_scales;
integer tmreads,tmwrites,acc_reads,audit_count,refbase;
reg [127:0] seen,read_seen;
wire accumulate=cmd.flags[1];
reg write_on=0,read_on=0;
// In modes 4 and 5 the two schemes see the same stall trace measured from T0.
wire [14:0] wi_pause=mode>=4 ? (cyc-t0)%32768 : (cyc-since)%8192;
wire [14:0] ri_pause=mode>=4 ? (cyc-t0)%32768 : (cyc-rt0)%8192;
wire [31:0] elapsed=(write_on || read_on) ? cyc-t0 : t2-t0;
// AW and W can be accepted on different cycles. Pair them in issue order.
// Each KV head drains all outstanding write responses before the next one.
integer aw,w,awgot,wgot,pairs,bout,ack,lastpair,peak,tail,split,bst;
integer ad[0:127],due[0:127];
reg [143:0] payload[0:127];
reg [127:0] mem[0:8191],src[0:16415],refv[0:8191];


wire [31:0] wa_in=16*(h*2048+(orig?aw*16+slot/16:slot/128*1024+(grp ? aw*128+slot%128 : aw*8+(slot%128)/16)));
wire [15:0] mask=grp ? 16'hffff : 16'd1<<(slot%16);
wire [127:0] bytes_in=grp ? src[t*32+h*8+w%8] : {16{src[t*32+h*8+(w%128)/16][(w%16)*8+:8]}};
wire av=write_on && aw<per && aw-ack<lim;
wire wv=write_on && w<per && w-ack<lim;
wire ardy,wrdy,avo,wvo;
wire [39:0] a_out;
wire [144:0] w_out;
wire aok=(mode>=2 ? pauses[wi_pause][0] : (!stress || (cyc-since)%5!=1));
wire wok=(mode>=2 ? pauses[wi_pause][1] : (!stress || (cyc-since)%7!=2));
otpu_rs #(.W(40)) awch(clk,rst,av,ardy,{8'd0,wa_in},avo,aok,a_out);
otpu_rs #(.W(145)) wch(clk,rst,wv,wrdy,{1'b1,mask,bytes_in},wvo,wok,w_out);
wire bv=write_on && bout<pairs && cyc>=due[bout%128];
wire bready,bvo;
wire [1:0] resp;
wire bok=(mode>=2 ? pauses[wi_pause][2] : (!stress || (cyc-since)%6!=3));
otpu_rs #(.W(2)) bch(clk,rst,bv,bready,2'd0,bvo,bok,resp);
always @(posedge clk) if(!rst && write_on) begin
 if(av && ardy) aw<=aw+1;
 if(wv && wrdy) w<=w+1;
 if(avo && aok) begin
  if(awgot>=per || a_out[31:4]!==h*2048+(orig?awgot*16+slot/16:slot/128*1024+(grp ? awgot*128+slot%128 : awgot*8+(slot%128)/16))) $fatal(1,"AW address");
  if(a_out[39:32]!==0 || a_out[3:0]!==0 || a_out[31:4]>=8192) $fatal(1,"AW");
  ad[awgot]<=a_out[31:4];awgot<=awgot+1;
 end
 if(wvo && wok) begin
  if(wgot>=per || w_out[144]!==1 || w_out[143:128]!==mask) $fatal(1,"W");
  payload[wgot]<=w_out[143:0];wgot<=wgot+1;
 end
 if((avo && aok)!=(wvo && wok)) split<=split+1;
 if(pairs<awgot && pairs<wgot) begin
  for(integer b=0;b<16;b=b+1) if(payload[pairs][128+b])
    mem[ad[pairs]][b*8+:8]<=payload[pairs][b*8+:8];
  due[pairs]<=cyc+delayB;pairs<=pairs+1;
 end
 if(bv && bready) bout<=bout+1;
 if(bvo && bok) begin
   if(resp!==0 || ack>=pairs) $fatal(1,"B");
   ack<=ack+1;
 end
 if(bvo && !bok) bst<=bst+1;
 if(aw-ack>peak) peak<=aw-ack;
 if((av && ardy)||(wv && wrdy)) lastpair<=cyc;
end

// The next group is addressable only inside the active half-window.
// Credit counts bursts issued until their last R beat is accepted.
integer nret,nreq,ar,ag,rs,rg,outp,tw,waits,used,maxp,stall,first;
wire [31:0] outstanding_w=aw-ack;
wire [31:0] buffered_beats=rg-outp;
wire [31:0] inflight_reads=ar-rg/beats;
wire [31:0] result_word=wd[0];
wire [31:0] result_addr=wa[0];
wire [31:0] old_word=tdata[0][0];
wire [31:0] checked_word=tdata[1][0];
assign grant=read_on && (nreq-nret < cap);

wire [31:0] permitted=(variant==2 || variant==5) ? (nreq==0 ? 0 : (outp/128+2)*16) : nreq;
wire arv=read_on && (ar+1)*(beats/8)<=permitted && ar<bursts && (ar-rg/beats<credit);
wire [31:0] ara=phys+ar*256;
wire arr,arvo;
wire [39:0] aro;
wire arok=(mode>=2 ? pauses[ri_pause][3] : (!stress || (cyc-rt0)%4!=2));
otpu_rs #(.W(40)) arch(clk,rst,arv,arr,{8'(beats-1),ara},arvo,arok,aro);
integer raddr[0:127],rdue[0:127];
wire rs_v=read_on && rs<ag*beats && cyc>=rdue[(rs/beats)%128];
wire rs_ready,rvalid,rready;
wire [130:0] rdata;
wire [127:0] sendword=mem[raddr[(rs/beats)%128]+rs%beats];
otpu_rs #(.W(131)) rch(clk,rst,rs_v,rs_ready,{2'b0,rs%beats==beats-1,sendword},rvalid,rready,rdata);
wire ir0,ir1,ov0,ov1,irf,ovf;
wire [127:0] od0,od1,odf;
wire permit=(mode>=2 ? pauses[ri_pause][4] : (!stress || (cyc-rt0)%7!=3));
wire ordy=read_on && nret<nreq && ((mode>=2 ? pauses[ri_pause][5] : (!stress || (cyc-rt0)%5!=2)));
wire ov=use_fifo?ovf:(grp?ov1:ov0);
wire [127:0] od=use_fifo?odf:(grp?od1:od0);
assign rready=(use_fifo?irf:(grp?ir1:ir0)) && permit && read_on;
vpath #(.GROUPED(0)) patha(clk,rst,rvalid && permit && read_on && !grp && !use_fifo,ir0,rdata[127:0],ov0,ordy && !grp && !use_fifo,od0);
fifo4k pathf(clk,rst,rvalid && permit && read_on && use_fifo,irf,rdata[127:0],ovf,ordy && use_fifo,odf);
vpath #(.GROUPED(1)) pathb(clk,rst,rvalid && permit && read_on && grp,ir1,rdata[127:0],ov1,ordy && grp,od1);

always @(posedge clk) begin
 rv<=0;
 if(!rst && read_on) begin
 if(ar-rg/beats>credit || rg<outp || rg-outp>256 || rg>rows*8 || ar>bursts || ar<ag || nret>nreq || nreq-nret>cap) $fatal(1,"bounds");
 if(use_fifo && pathf.level!==rg-outp) $fatal(1,"FIFO accounting");
 if(rg-outp>peakbuf)peakbuf<=rg-outp;
 if(ar-rg/beats>peakbus)peakbus<=ar-rg/beats;
 if(arvo && (ag>=bursts || aro[31:0]<phys || aro[31:0]+beats*16>(orig?(seg/2+1)*32768:phys+16384)))$fatal(1,"range");
 if(dut.m0.v) begin
   if(dut.wk!==5'd16 || (^actscale[31:0])===1'bx || actscale[31:0]!==inputs[sample_id*8+seg][1055:1024])
       $fatal(1,"invalid scale on used stage seg=%d wk=%d",seg,dut.wk);
   valid_scales<=valid_scales+1;
 end
 if(arq) $fatal(1,"scale request");
 if(req) begin
  if(addr!==phys/4+nreq*step_words || nreq>=rows || !grant) $fatal(1,"MXU address %h %d",addr,nreq);
  nreq<=nreq+1;
 end
 if(nreq-nret>maxp)maxp<=nreq-nret;
 if(arv && arr) ar<=ar+1;
 if(arvo && arok) begin
  if(aro[39:32]!==beats-1 || aro[11:0]+16*beats>4096 || aro[31:0]!==phys+256*ag) $fatal(1,"AR");
  raddr[ag]<=aro[31:4];rdue[ag]<=cyc+4;ag<=ag+1;
 end
 if(rs_v && rs_ready) rs<=rs+1;
 if(rvalid && rready) begin
  if(rdata[130:128]!=={2'b0,rg%beats==beats-1}) $fatal(1,"R");
  rg<=rg+1;
 end
 if(rvalid && !rready)stall<=stall+1;
 if(ov && ordy) begin

  if(od!==refv[base+(whole?(outp/16)*8+(outp%16)/8*1024+outp%8:outp)]) $fatal(1,"bad data seg=%d pos=%d",seg,outp);
  data[128*(outp%8)+:128]<=od;
  if(outp%8==7)begin
   rv<=1;nret<=nret+1;if(!nret)first<=cyc+1-rt0;
  end
  outp<=outp+1;
 end
 if(starve)waits<=waits+1;
 if(comp)used<=used+1;
 // The second split MM must actually request every original partial word.
 for(integer c=0;c<8;c=c+1) begin
  if(ren[c]) begin
   if(!accumulate || ra[c]/128!=seg/2 || read_seen[ra[c]%128]!==0)
    $fatal(1,"unexpected TMEM read seg=%d addr=%d",seg,ra[c]);
   read_seen[ra[c]%128]<=1;
   tmreads<=tmreads+1;
  end
  if(wen[c]) begin
   if(wa[c]/128!=seg/2 || seen[wa[c]%128]!==0 ||
      wd[c]!==golden[refbase+wa[c]%128] || (^wd[c])===1'bx)
    $fatal(1,"bad TMEM result variant=%d seg=%d addr=%d got=%h ref=%h",
     variant,seg,wa[c],wd[c],golden[refbase+wa[c]%128]);
   seen[wa[c]%128]<=1;
   if(accumulate && read_seen[wa[c]%128]!==1) $fatal(1,"ACC wrote before read");
   tw<=tw+1;
  end
 end
 end
end
reg [5:0] hold=0;
wire [5:0] vv={avo,wvo,bvo,arvo,rvalid,ov};
wire [5:0] rr={aok,wok,bok,arok,rready,ordy};
wire [144:0] bus[0:5];
reg [144:0] prev[0:5];
assign bus[5]=a_out; assign bus[4]=w_out;assign bus[3]=resp;assign bus[2]=aro;assign bus[1]=rdata;assign bus[0]=od;
always @(posedge clk)begin
 hold<=rst?0:vv & ~rr;
 for(integer k=0;k<6;k=k+1)begin
  if(!rst && hold[k] && (!vv[k] || bus[k]!==prev[k]))$fatal(1,"lost valid/data %d",k);
  prev[k]<=bus[k];
 end
end
integer i,j,s,d;
reg [127:0] word0;
task prepare_case;
begin
 rst=1;repeat(6)@(negedge clk);rst=0; @(negedge clk);
 // Preload the 8 activation blocks. All variants start with identical ACT RAM.
 aload=1;
 for(i=0;i<64;i=i+1)begin aindex=i*16; @(negedge clk);end
 aload=0;repeat(4)@(negedge clk);
 slot=t%256; per=grp?8:128;
 for(i=0;i<8192;i=i+1) begin mem[i]=0;refv[i]=0;end
 for(i=(t<256?0:t-256);i<=t;i=i+1)begin
  s=i%256;
  for(h=0;h<4;h=h+1)for(j=0;j<8;j=j+1)begin
   word0=src[i*32+h*8+j];
   if(grp && i<t)mem[h*2048+s/128*1024+j*128+s%128]=word0;
   for(d=0;d<16;d=d+1)begin
    if(!grp && i<t)mem[h*2048+(orig?(j*16+d)*16+s/16:s/128*1024+(j*16+d)*8+(s%128)/16)][8*(s%16)+:8]=word0[8*d+:8];
    refv[h*2048+s/128*1024+(j*16+d)*8+(s%128)/16][8*(s%16)+:8]=word0[8*d+:8];
   end
  end
 end
end endtask
task write_v;begin
 t0=cyc;tail=0;peak=0;split=0;bst=0;
 for(h=0;h<4;h=h+1) begin
   aw=0;w=0;ack=0;awgot=0;wgot=0;pairs=0;bout=0;since=cyc;write_on=1;
   while(ack<per && cyc-since<6000) @(negedge clk);
   if(ack!=per || awgot!=per || wgot!=per || bout!=per || bvo || avo || wvo)$fatal(1,"drain");
   tail=tail+cyc-1-lastpair;write_on=0;
 end
 t1=cyc;
end endtask

// Each command covers one head (whole), or a half of a head (split).
// UNIT selects INT8 with unit weight scale. ACC adds the old TMEM word.
task compute_v;
begin
 peakbuf=0;peakbus=0;totstall=0;totwait=0;totused=0;totpeak=0;
 valid_scales=0;tmwrites=0;acc_reads=0;
 for(seg=0;seg<8;seg=seg+(whole?2:1))begin
  nret=0;nreq=0;ar=0;ag=0;rs=0;rg=0;outp=0;tw=0;waits=0;used=0;
  maxp=0;stall=0;seen=0;read_seen=0;tmreads=0;
  base=1024*seg;
  phys=orig?(seg/2*32768+seg%2*128):base*16;
  refbase=(sample_id*4+seg/2)*384+(whole?256:seg%2*128);
  cmd='0;
  cmd.op=OP_MM;
  cmd.flags=(!whole && seg%2==1) ? 3:1;
  cmd.w1=phys;
  cmd.w3=(seg/2)*128;
  cmd.w4=whole?'h20080:'h10080;
  cmd.w5=orig?256:128;
  cmd.w6={seg[7:0],8'd1,16'd128};
  if(ready!==1)$fatal(1,"MXU not ready");
  rt0=cyc;read_on=1;start=1;@(negedge clk);start=0;go=1;@(negedge clk);go=0;
  while(!done && cyc-rt0<12000) @(negedge clk);
  if(done!==1 || seen!=={128{1'b1}} || nret!=rows || nreq!=rows || ar!=bursts ||
     ag!=bursts || rs!=rows*8 || rg!=rows*8 || outp!=rows*8 || tw!=128 ||
     used!=rows || ov || rvalid || rv || arvo ||
     read_seen!=={128{accumulate}} || tmreads!=(accumulate?128:0))
    $fatal(1,"incomplete seg=%d req=%d ret=%d ar=%d ag=%d rs=%d rg=%d out=%d tw=%d used=%d done=%d tmreads=%d",
     seg,nreq,nret,ar,ag,rs,rg,outp,tw,used,done,tmreads);
  if(!seg)head0=first;
  tmwrites=tmwrites+tw;acc_reads=acc_reads+tmreads;
  totstall=totstall+stall;totwait=totwait+waits;totused=totused+used;
  if(maxp>totpeak)totpeak=maxp;
  read_on=0;
 end
 t2=cyc;
end endtask

// This check uses a separate port after the measured interval. The MXU's own
// read/modify/write and final done are inside the measured interval.
task audit;
begin
 audit_count=0;verify_on=1;
 for(i=0;i<512;i=i+1) begin
  audit_addr=i;
  @(negedge clk);
  if(tdata[1][0]!==golden[(sample_id*4+i/128)*384+(whole?256:128)+i%128] ||
     (^tdata[1][0])===1'bx)
   $fatal(1,"audit address=%0d got=%h",i,tdata[1][0]);
  audit_count=audit_count+1;
 end
 verify_on=0;
 if(mode>=4 && t2-t0>=32768) $fatal(1,"pause record too short");
 if(valid_scales!=1024 || totused!=1024 || tmwrites!=(whole?512:1024) || acc_reads!=(whole?0:512))
   $fatal(1,"wrong count");
 $display("RESULT sample=%0d pos=%0d mode=%0d credit=%0d variant=%0d write=%0d read=%0d total=%0d final=%0d acc_reads=%0d tmwrites=%0d compute=%0d peakbuf=%0d peakbus=%0d stall=%0d starve=%0d first=%0d",sample_id,t,mode,credit,variant,t1-t0,t2-t1,t2-t0,audit_count,acc_reads,tmwrites,totused,peakbuf,peakbus,totstall,totwait,head0);
end endtask

integer firstmode,lastmode,firstvar,lastvar,firstsample,lastsample;
initial begin
 cmd='0;
 $readmemh("incoming.hex",src);
 $readmemh("act.hex",inputs);
 $readmemh("gold.hex",golden);
 $readmemh("pause.hex",pauses);
 if((^src[16415])===1'bx || (^inputs[159])===1'bx || (^golden[30719])===1'bx || (^pauses[32767])===1'bx)
  $fatal(1,"Missing or incomplete data files");
 // Defaults are the six schemes with B7 periodic stalls, for the GUI.
 if(!$value$plusargs("credit=%d",credit)) credit=8;
 if(!$value$plusargs("mode=%d",firstmode)) firstmode=1;
 if(!$value$plusargs("endmode=%d",lastmode)) lastmode=firstmode;
 if(!$value$plusargs("variant=%d",firstvar)) firstvar=0;
 if(!$value$plusargs("endvariant=%d",lastvar)) lastvar=5;
 if(!$value$plusargs("sample=%d",firstsample)) firstsample=0;
 if(!$value$plusargs("endsample=%d",lastsample)) lastsample=firstsample;
 if(credit<1 || credit>8 || firstmode<0 || lastmode>5 || firstmode>lastmode ||
    firstvar<0 || lastvar>5 || firstvar>lastvar ||
    firstsample<0 || lastsample>19 || firstsample>lastsample) $fatal(1,"invalid options");
 lim=8;cap=8;
 for(sample_id=firstsample;sample_id<=lastsample;sample_id=sample_id+1)begin
  case(sample_id/5) 0:t=256;1:t=255;2:t=257;3:t=512;endcase
  for(mode=firstmode;mode<=lastmode;mode=mode+1)begin
   stress=mode!=0;delayB=(mode==3 || mode==5)?24:8;
   for(variant=firstvar;variant<=lastvar;variant=variant+1)begin
    whole=variant>=3;use_fifo=variant>=4;splitO=variant==1;orig=whole || splitO;grp=variant==2;
    beats=splitO?8:16;bursts=orig?128:64;rows=whole?256:128;step_words=splitO?64:32;
    prepare_case;write_v;compute_v;audit;
   end
  end
 end
 $display("ALL PASS");$finish;
end
endmodule
