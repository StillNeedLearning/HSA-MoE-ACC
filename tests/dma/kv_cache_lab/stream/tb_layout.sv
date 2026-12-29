// Layout migration cost including reads, writes, acknowledgements and publish.
// Read an entire 4 KiB tile, then write it. Simulation-only bus controller.
// One 128-bit data channel per direction, 256-byte bursts, 8 outstanding.
module tb_layout;
reg clk=0,rst=1,reading=0,writing=0,reverse=0;
always #5 clk=~clk;
integer cyc=0,begin_at,mode,delay_b,tile,read_ticks,write_ticks,phase_at;
integer ar,ag,rs,rg,aw,w,awgot,wgot,pairs,bout,ack,fail_index,errors,split;
integer radr[0:15],rdue[0:15],wadr[0:15],due[0:15];
reg [127:0] src[0:16415],mem[0:16383],oracle[0:16383],payload[0:255];
reg [7:0] tape[0:65535];
reg live=0;
always @(posedge clk)begin cyc<=cyc+1; if(cyc>1000000)$fatal(1,"timeout");end
function automatic integer loc(input integer i,input bit b);
`ifdef CONTIGUOUS_GROUP
  loc=(b ? 8192 : 0)+tile*256+i;
`else
  // 32 tiles. B stores the first and second 128-position halves separately.
  loc=b ? 8192+(tile/8)*2048+(i/128)*1024+(tile%8)*128+i%128 : tile*256+i;
`endif
endfunction
wire [15:0] tick=cyc-begin_at;
wire [5:0] gate=mode>=4 ? tape[tick][5:0] : mode==0 ? 6'h3f :
 {1'b1,tick%7!=3,tick%4!=2,tick%6!=3,tick%7!=2,tick%5!=1};
wire arv=reading && ar<16 && ar-rg/16<8;
wire [31:0] ara=loc(16*ar,reverse)*16;
wire arr,arvo;
wire [39:0] aro;
otpu_rs #(.W(40)) arch(clk,rst,arv,arr,{8'd15,ara},arvo,gate[3],aro);
wire rv0=reading && rs<ag*16 && cyc>=rdue[(rs/16)%16];
wire rr0,rv,rr;
wire [128:0] rd;
otpu_rs #(.W(129)) rch(clk,rst,rv0,rr0,{rs%16==15,mem[radr[(rs/16)%16]+rs%16]},rv,rr,rd);
wire ready,ov,take,idle;
wire [127:0] result;
assign rr=reading && gate[4] && ready;
layout_tile path(clk,rst,reverse,rv && reading && gate[4],ready,rd[127:0],ov,take,result,idle);
wire av=writing && aw<16 && aw-ack<8;
wire [31:0] wa=loc(16*aw,!reverse)*16;
wire ardy,avo;
wire [39:0] ao;
otpu_rs #(.W(40)) awch(clk,rst,av,ardy,{8'd15,wa},avo,gate[0],ao);
wire wroom=writing && w<256 && w/16-ack<8;
wire wrdy,wvo;
wire [144:0] wo;
assign take=wroom && wrdy;
otpu_rs #(.W(145)) wch(clk,rst,ov && wroom,wrdy,{w%16==15,16'hffff,result},wvo,gate[1],wo);
wire bv=writing && bout<pairs && cyc>=due[bout%16];
wire br,bvo;
wire [1:0] resp;
wire [1:0] send_resp=(tile*16+bout==fail_index)?2'b10:2'b0;
otpu_rs #(.W(2)) bch(clk,rst,bv,br,send_resp,bvo,gate[2],resp);
reg held=0;
reg [127:0] previous;
always @(posedge clk) if(!rst)begin
  if(held && (!ov || result!==previous)) $fatal(1,"unstable tile output");
  held<=ov && !take;previous<=result;
  if((reading || writing) && (live!==reverse || cyc-begin_at>=65536))
      $fatal(1,"early publication or short tape");
  if(reading)begin
    if(writing || ar-rg/16>8)$fatal(1,"R ordering");
    if(arv && arr) ar<=ar+1;
    if(arvo && gate[3])begin
      if(ag>=16 || aro[39:32]!==15 || aro[31:0]!==loc(16*ag,reverse)*16 ||
         aro[11:0]+256>4096)$fatal(1,"AR");
      radr[ag]<=aro[31:4];rdue[ag]<=cyc+4;ag<=ag+1;
    end
    if(rv0 && rr0)rs<=rs+1;
    if(rv && rr)begin
      if(rd[128]!==(rg%16==15) || rd[127:0]!==oracle[loc(rg,reverse)]) $fatal(1,"R");
      rg<=rg+1;
    end
  end
  if(writing)begin
    if(aw-ack>8 || w/16-ack>8 || ack>pairs)$fatal(1,"W ordering");
    if(av && ardy)aw<=aw+1;
    if(ov && take)w<=w+1;
    if(avo && gate[0])begin
      if(awgot>=16 || ao[39:32]!==15 || ao[31:0]!==loc(16*awgot,!reverse)*16 ||
         ao[11:0]+256>4096)$fatal(1,"AW");
      wadr[awgot]<=ao[31:4];awgot<=awgot+1;
    end
    if(wvo && gate[1])begin
      if(wgot>=256 || wo[144]!==(wgot%16==15) || wo[143:128]!==16'hffff ||
         wo[127:0]!==oracle[loc(wgot,!reverse)])$fatal(1,"W permute tile=%d i=%d",tile,wgot);
      payload[wgot]<=wo[127:0];wgot<=wgot+1;
    end
    if((avo && gate[0])!=(wvo && gate[1]))split<=split+1;
    if(pairs<awgot && pairs<wgot/16)begin
      if(tile*16+pairs!=fail_index)
        for(integer j=0;j<16;j=j+1)mem[wadr[pairs]+j]<=payload[16*pairs+j];
      due[pairs]<=cyc+delay_b;pairs<=pairs+1;
    end
    if(bv && br)bout<=bout+1;
    if(bvo && gate[2])begin
      if(resp!==0)errors<=errors+1;
      ack<=ack+1;
    end
  end
end
task convert(input integer fail);
integer base_src,base_dest;
begin
 reverse=live;fail_index=fail;errors=0;split=0;
 base_src=reverse?8192:0;base_dest=reverse?0:8192;
 // Poison the separate destination so a pass cannot depend on old contents.
 for(integer i=0;i<8192;i=i+1)mem[base_dest+i]=~oracle[base_dest+i];
 begin_at=cyc;read_ticks=0;write_ticks=0;
 for(tile=0;tile<32;tile=tile+1)begin
   if(!idle)$fatal(1,"tile not empty");
   ar=0;ag=0;rs=0;rg=0;
   phase_at=cyc;reading=1;
   while(rg<256)@(negedge clk);
   if(ag!=16 || ar!=16 || rs!=256 || arvo || rv)$fatal(1,"read count");
   read_ticks=read_ticks+cyc-phase_at;
   reading=0;
   aw=0;w=0;awgot=0;wgot=0;pairs=0;bout=0;ack=0;
   phase_at=cyc;writing=1;
   while(ack<16)@(negedge clk);
   if(aw!=16 || awgot!=16 || w!=256 || wgot!=256 || pairs!=16 || bout!=16 ||
      bvo || avo || wvo || !idle)$fatal(1,"write count");
   write_ticks=write_ticks+cyc-phase_at;
   writing=0;
 end
 if((fail<0 && errors!=0) || (fail>=0 && errors!=1))$fatal(1,"incorrect error count");
 // In a real system, incoming readers must be fenced for the entire transfer.
 @(negedge clk);
 if(errors==0)live=!reverse;
 for(integer i=0;i<8192;i=i+1)begin
   if(mem[base_src+i]!==oracle[base_src+i])$fatal(1,"source corrupted");
   if(mem[(live?8192:0)+i]!==oracle[(live?8192:0)+i]) $fatal(1,"published wrong buffer");
 end
 if(fail>=0 && (live!=reverse || mem[failed_word(base_dest,fail)]===oracle[failed_word(base_dest,fail)]))
   $fatal(1,"negative control");
 $display("MOVE mode=%0d delay=%0d reverse=%0d read=%0d write=%0d total=%0d errors=%0d published=%0d bursts=512",mode,delay_b,reverse,read_ticks,write_ticks,cyc-begin_at,errors,live);
end endtask
function automatic integer failed_word(input integer base_idx,input integer index);
  integer g,m;
  begin
    g=index/16;m=(index%16)*16;
`ifdef CONTIGUOUS_GROUP
    failed_word=base_idx+256*g+m;
`else
    failed_word=base_idx+(base_idx==0 ? 256*g+m : (g/8)*2048+(m/128)*1024+(g%8)*128+m%128);
`endif
  end
endfunction
integer h,j,k,t,s;
`ifdef WITH_HANDOFF
integer next_position,back,fd,phase;
reg [127:0] actual[0:8191];
`endif
initial begin
 $readmemh("incoming.hex",src);$readmemh("pause.hex",tape);
 if((^src[16415])===1'bx || (^tape[65535])===1'bx)$fatal(1,"missing input");
 if(!$value$plusargs("mode=%d",mode))mode=1;
 if(!$value$plusargs("delay=%d",delay_b))delay_b=8;
`ifdef WITH_HANDOFF
 if(!$value$plusargs("next=%d",next_position) || next_position<256 || next_position>513 ||
    !$value$plusargs("back=%d",back) || back<0 || back>1 ||
    !$value$plusargs("phase=%d",phase) || phase<0)$fatal(1,"bad migration descriptor");
 live=back;
`endif
 // Independent byte oracle for both layouts.
 for(s=0;s<256;s=s+1)begin
`ifdef WITH_HANDOFF
   t=next_position-1-(next_position-1-s)%256;
`else
   t=s==0 ? 256 : s;
`endif
   for(h=0;h<4;h=h+1)for(j=0;j<8;j=j+1)begin
`ifdef CONTIGUOUS_GROUP
     oracle[8192+{h[1:0],j[2:0],s[7:0]}]=src[t*32+h*8+j];
`else
     oracle[8192+h*2048+(s/128)*1024+j*128+s%128]=src[t*32+h*8+j];
`endif
     for(k=0;k<16;k=k+1)
       oracle[h*2048+(j*16+k)*16+s/16][8*(s%16)+:8]=src[t*32+h*8+j][8*k+:8];
   end
 end
`ifdef WITH_HANDOFF
 $readmemh("before.hex",actual);
 for(integer i=0;i<8192;i=i+1)begin
   if((^actual[i])===1'bx || actual[i]!==oracle[back*8192+i])$fatal(1,"bad source snapshot");
   mem[back*8192+i]=actual[i];
 end
`else
 for(integer i=0;i<8192;i=i+1)mem[i]=oracle[i];
`endif
 repeat(6) @(negedge clk);rst=0;@(negedge clk);
`ifdef CONTIGUOUS_GROUP
 $display("CONTIGUOUS tiles=32 bytes=131072");
`endif
`ifdef WITH_HANDOFF
 convert(-1);
 fd=$fopen("after.hex","w");
 if(!fd)$fatal(1,"cannot save migration target");
 for(integer i=0;i<8192;i=i+1)$fdisplay(fd,"%h",mem[live*8192+i]);
 $fclose(fd);
 $display("REMAP next=%0d phase=%0d reverse=%0d source=8192 target=8192",next_position,phase,back);
`else
 convert(-1);convert(-1);convert(511);
`endif
 $display("ALL PASS");$finish;
end
endmodule
