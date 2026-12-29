// Independent byte oracle. Exercise interleaved reads/writes, four address
// phases, long stalls and an isolated reset with a partially filled tile.
module tb_tile #(parameter integer ROLL=1,EARLY=1,INGRESS=0);
 reg clk=0,rst=1,iv=0,ordy=0;
 always #5 clk=~clk;
 wire irdy,ov;
 wire [127:0] odata;
 reg [127:0] idata;
 reg [31:0] rnd=32'hcc798b15;
 integer cycle=0,held=0;
 reg [127:0] kept;
 tile_transpose #(.ROLL(ROLL),.EARLY(EARLY),.INGRESS(INGRESS)) dut(.*);
 always @(posedge clk)begin
   rnd<={rnd[30:0],rnd[31]^rnd[21]^rnd[1]^rnd[0]};
   cycle<=cycle+1;
   if(cycle>500000)$fatal(1,"transpose timeout");
   if(!rst)begin
     if(held && (!ov || odata!==kept))$fatal(1,"unstable transpose");
     if(dut.level>(ROLL?256+INGRESS:512))$fatal(1,"overflow");
   end
   held<=!rst && ov && !ordy;kept<=odata;
 end
 for(genvar g=0;g<16;g=g+1)begin:verify
   always @(posedge clk) if(dut.push && dut.pull &&
           dut.banks[g].waddr===dut.banks[g].raddr)$fatal(1,"read-during-write collision");
 end
 // Deterministic bytes depend on tile, slot, dimension and session.
 function automatic [7:0] value(input integer seq,tile,slot,dim);
    integer k;
    begin
      k=(((seq*137+tile)*256+slot)*16+dim)*32'h6ac137ed;
      value=k[7:0]^k[20:13]^k[31:24];
    end
 endfunction
 task reset_path;begin
   iv=0;ordy=0;rst=1;repeat(4)@(negedge clk);rst=0;@(negedge clk);
   if(!irdy || ov || dut.level)$fatal(1,"reset");
 end endtask
 task run_sequence(input integer seq,tiles);
  integer start,wi,ri,stall,peak,both,first,ii;
  begin
   start=cycle;wi=0;ri=0;stall=0;peak=0;both=0;first=0;
   while(ri<tiles*256)begin
     if(!iv && wi<tiles*256)begin
       iv=seq==0 || rnd[5] || rnd[19];
       for(integer d=0;d<16;d=d+1)idata[d*8+:8]=value(seq,wi/256,wi%256,d);
     end
     ordy=seq==0 || (seq==1 && (rnd[7] || rnd[20])) ||
                    (seq==2 && (cycle-start)%1031>=414);
     @(posedge clk);
     if(wi-ri>peak)peak=wi-ri;
     if(wi-ri!==dut.level+ov)$fatal(1,"level mismatch");
     if(ov && !ordy)stall=stall+1;
     if(ov && ordy)begin
       if(ri==0)first=cycle-start;
       for(integer lane=0;lane<16;lane=lane+1)begin
          ii=(ri/256)*256+(ri%16)*16+lane;
          if(ii>=wi || odata[8*lane+:8]!==value(seq,ri/256,ii%256,(ri/16)%16))
             $fatal(1,"wrong byte gen=%d row=%d lane=%d wi=%d",seq,ri,lane,wi);
       end
       ri=ri+1;
       if(iv && irdy)both=both+1;
     end
     if(iv && irdy)begin wi=wi+1;@(negedge clk);iv=0;end
     else @(negedge clk);
   end
   if(ov || wi!=ri || dut.level || !both || (seq!=0 && !stall))$fatal(1,"incomplete");
   $display("TILE roll=%0d early=%0d seq=%0d tiles=%0d words=%0d cycles=%0d first=%0d peak=%0d simultaneous=%0d stalls=%0d",ROLL,EARLY,seq,tiles,ri,cycle-start,first,peak,both,stall);
  end
 endtask
 initial begin
   reset_path;
   run_sequence(0,32);
   // New session explicitly discards an isolated old partial tile.
   iv=1;idata='1;ordy=0;
   repeat(133)@(negedge clk);
   reset_path;
   run_sequence(1,96);
   reset_path;
   run_sequence(2,32);
   $display("ALL PASS");$finish;
 end
endmodule
