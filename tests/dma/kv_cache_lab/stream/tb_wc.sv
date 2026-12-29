// Self-check the real write-combiner RTL independently of the MXU.
// Read the complete physical window after each accepted token, BEFORE flush.
// The byte oracle has no grouping, no forwarding, and no buffering.
module tb_wc #(parameter integer GROUP=16, BANKS=4);
 reg clk=0,rst=1;
 always #5 clk=~clk;
 integer cyc=0;
 reg [31:0] prng=32'h5782ef01;
 always @(posedge clk) begin
   cyc<=cyc+1;
   prng<={prng[30:0],prng[31]^prng[21]^prng[1]^prng[0]};
   if(cyc>=16000000) $fatal(1,"timeout");
 end
 reg fill_valid=0,flush=0,ri_valid=0;
 reg [7:0] slot;
 reg [127:0] fill_data;
 reg [12:0] r_word;
 reg [127:0] mem[0:8191],oracle[0:8191],src[0:16415];
 wire [127:0] ri_data=mem[r_word];
 wire fill_ready,filled,boundary,dirty,ri_ready,ro_valid,flush_ready,draining,wr_idle,fault;
 wire [127:0] ro_data,w_data;
 wire [15:0] ro_mask,w_mask,dirty_mask;
 wire ro_ready=prng[2] || prng[18];
 wire aw_valid,w_valid,b_ready;
 wire aw_ready=prng[1] || prng[15];
 wire w_ready=prng[6] || prng[22];
 wire [16:0] aw_addr;
 integer na=0,nw=0,nack=0,paired=0;
 integer err_at=-1;
 wire [1:0] b_resp=nack==err_at ? 2'b10 : 2'b00;
 integer due[0:511];
 wire b_valid=draining && nack<paired && cyc>=due[nack%512];
`ifdef MULTI_CONTEXT
 reg select_valid=0;
 reg [2:0] select_id=0;
 wire [2:0] active_id;
 wire select_ready,all_idle;
`endif
 vcombine #(.GROUP(GROUP),.BANKS(BANKS)) dut(.*);
 reg [12:0] addr[0:511];
 reg [127:0] values[0:511];
 reg [15:0] strobes[0:511];
 reg [15:0] expected_mask=0;
 reg [7:0] expected_slot;
 reg [2:0] held=0;
 reg [16:0] old_a;
 reg [143:0] old_w,old_r;
 integer split=0,held_r=0,drains=0,total=0,tail=0,stale=0,reads=0,forwarded=0;
 integer expected_reads=0,expected_fwd=0,checks=0;
 integer neg_control=0;
 always @(posedge clk) begin
  if(!rst) begin
   if(held[2] && (!aw_valid || aw_addr!==old_a)) $fatal(1,"AW stability");
   if(held[1] && (!w_valid || {w_mask,w_data}!==old_w)) $fatal(1,"W stability");
   if(held[0] && (!ro_valid || {ro_mask,ro_data}!==old_r)) $fatal(1,"R stability");
   if(ro_valid && !ro_ready) held_r<=held_r+1;
   if((dirty || draining || fault || dut.capturing) && wr_idle) $fatal(1,"false idle");
   if((aw_valid && aw_ready)!=(w_valid && w_ready)) split<=split+1;
   if(aw_valid && aw_ready) begin
     if(na>=512 || aw_addr!=={na[8:0],expected_slot[7:4],4'b0}) $fatal(1,"bad AW");
     addr[na]<=aw_addr[16:4];na<=na+1;
   end
   if(w_valid && w_ready) begin
     if(nw>=512 || w_mask!==expected_mask || (^w_data)===1'bx) $fatal(1,"bad W");
     values[nw]<=w_data;strobes[nw]<=w_mask;nw<=nw+1;
   end
   if(na-nack>8 || nw-nack>8 || nack>paired) $fatal(1,"bad credits");
   if(paired<na && paired<nw) begin
     for(integer j=0;j<16;j=j+1) if(strobes[paired][j]) begin
       if(values[paired][8*j+:8]!==oracle[addr[paired]][8*j+:8]) $fatal(1,"bad W payload");
       mem[addr[paired]][8*j+:8]<=values[paired][8*j+:8];
     end
     due[paired]<=cyc+2+prng[9:5]+(paired==511 ? 45 : 0);
     paired<=paired+1;
   end
   if(b_valid && b_ready) begin
     if(!dirty || !draining || dirty_mask!==expected_mask) $fatal(1,"cleared before B");
     nack<=nack+1;
   end
  end
  held<=rst ? 0 : {aw_valid && !aw_ready,w_valid && !w_ready,ro_valid && !ro_ready};
  old_a<=aw_addr;old_w<={w_mask,w_data};old_r<={ro_mask,ro_data};
 end
 task initialize;
  begin
    rst=1;repeat(4) @(negedge clk);
    na=0;nw=0;nack=0;paired=0;expected_mask=0;err_at=-1;
    for(integer r=0;r<8192;r=r+1) begin
      mem[r]={4{32'hacb75310 ^ (r*32771)}};
      oracle[r]=mem[r];
    end
    rst=0;@(negedge clk);
    if(!wr_idle || dirty || fault || draining || flush_ready) $fatal(1,"reset");
  end
 endtask
 task capture(input integer t);
  integer sent;
  begin
   // Negative address test. A hole or a different block must not be appended.
   if(dirty) begin
      slot=t+1;fill_valid=1;fill_data='1;
      @(negedge clk);
      if(fill_ready || dut.capturing || dirty_mask!==expected_mask) $fatal(1,"accepted a gap");
      fill_valid=0;
   end
   slot=t; sent=0;
   while(!filled) begin
     if(!fill_valid) fill_valid=(prng[10] || prng[7]) && sent<32;
     if(sent<32) fill_data=src[32*t+sent];
     @(posedge clk);
     if(fill_valid && fill_ready) sent=sent+1;
     else if(fill_valid) begin @(negedge clk);continue;end
     @(negedge clk);fill_valid=0;
   end
   fill_valid=0;
   if(sent!=32) $fatal(1,"capture size");
   expected_mask=expected_mask | (16'b1<<(t%16));expected_slot=slot;
   if(wr_idle || !dirty || dirty_mask!==expected_mask || boundary!==((t%GROUP)==GROUP-1))
     $fatal(1,"capture flags");
   for(integer d=0;d<512;d=d+1)
     oracle[d*16+(t%256)/16][8*(t%16)+:8]=src[t*32+d/16][8*(d%16)+:8];
   total=total+1;
  end
 endtask
 task scan;
  integer sent,got;
  reg [15:0] m;
  reg [127:0] checked;
  begin
   sent=0;got=0;
   while(got<8192) begin
    if(!ri_valid && sent<8192) ri_valid=prng[3] || prng[14];
    r_word=sent;
    @(posedge clk);
    if(ro_valid && ro_ready) begin
      m=(got%16==expected_slot/16) ? expected_mask : 0;
      if(ro_mask!==m || sent<=got) $fatal(1,"read order/mask");
      checked=neg_control ? mem[got] : ro_data;
      if(checked!==oracle[got]) begin
        if(neg_control) $fatal(1,"EXPECTED_NO_FORWARD_FAIL word=%0d",got);
        $fatal(1,"forward word=%0d got=%h ref=%h mask=%h",got,ro_data,oracle[got],m);
      end
      if(m!=0) begin
        forwarded=forwarded+1;
        if(mem[got]!==ro_data) stale=stale+1;
      end
      got=got+1;
    end
    if(ri_valid && ri_ready) begin sent=sent+1;@(negedge clk);ri_valid=0;end
    else @(negedge clk);
   end
   if(sent!=8192 || ro_valid || ri_valid) $fatal(1,"read count");
   reads=reads+got;expected_fwd=expected_fwd+(dirty ? 512 : 0);
   expected_reads=expected_reads+8192;
  end
 endtask
 task drain(input integer error_index);
  integer begin_flush;
  begin
    if(!flush_ready || !dirty || draining) $fatal(1,"unready fence");
    begin_flush=cyc;
    na=0;nw=0;nack=0;paired=0;err_at=error_index;
    flush=1;@(negedge clk);flush=0;
    if(!draining || wr_idle) $fatal(1,"missed fence");
    while(draining) begin
      if(ri_ready || fill_ready || wr_idle || !dirty || dirty_mask!==expected_mask)
         $fatal(1,"unsafe during drain");
      @(negedge clk);
    end
    if(na!=512 || nw!=512 || nack!=512 || paired!=512 || aw_valid || w_valid) $fatal(1,"drain count");
    if(error_index>=0) begin
      if(!fault || wr_idle || !dirty || ri_ready || fill_ready || flush_ready) $fatal(1,"unsafe fault");
    end else begin
      if(!wr_idle || fault || dirty || dirty_mask!==0) $fatal(1,"dirty after fence");
      if($countones(expected_mask)<GROUP) tail=tail+1;
      expected_mask=0; drains=drains+1;
      for(integer r=0;r<8192;r=r+1) if(mem[r]!==oracle[r]) $fatal(1,"DDR audit %d",r);
      checks=checks+8192;
    end
  end
 endtask
`ifdef MULTI_CONTEXT
 `include "tb_layers.svh"
`else
 integer n;
 initial begin
   $readmemh("incoming.hex",src);
   if((^src[16415])===1'bx) $fatal(1,"input missing");
   if(!$value$plusargs("count=%d",n)) n=513;
   if(!$value$plusargs("negative=%d",neg_control)) neg_control=0;
   initialize;
   for(integer t=0;t<n;t=t+1) begin
      capture(t); scan;
      if(boundary || t==n-1) drain(-1);
   end
   scan;
   if(drains!=(n+GROUP-1)/GROUP) $fatal(1,"full sweep count");
   $display("SWEEP group=%0d banks=%0d tokens=%0d drains=%0d tail=%0d reads=%0d forwarded=%0d stale=%0d audited=%0d",GROUP,BANKS,total,drains,tail,reads,forwarded,stale,checks);
   // Reset on an empty interface, unaligned start, explicit mid-block fences,
   // continuation with the next committed token, then isolate upon errors.
   initialize;
   for(integer t=253;t<=274;t=t+1) begin
      capture(t);scan;
      if(boundary || t==257 || t==262 || t==274) begin drain(-1);scan;end
   end
   for(integer z=0;z<3;z=z+1) begin
     initialize;capture(481+z);scan;drain(z==0?0:(z==1?187:511));
     repeat(10) @(negedge clk);
     if(!fault || wr_idle) $fatal(1,"fault not sticky");
   end
   initialize;capture(0);scan;drain(-1);scan;
   if(neg_control || !stale || reads!=expected_reads || forwarded!=expected_fwd || !split || !held_r)
      $fatal(1,"missing coverage");
   $display("EXTRA tokens=%0d drains=%0d tails=%0d errors=3 split=%0d blocked=%0d checked=%0d",total-n,drains-(n+GROUP-1)/GROUP,tail,split,held_r,reads);
   $display("ALL PASS");$finish;
 end
`endif
endmodule
