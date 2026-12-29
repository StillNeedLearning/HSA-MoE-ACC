// Testbench scheduler for four independent 256-position commands, QD=2.
// 0: wait for each done. 1: issue when ready, release after previous done.
// 2: both issue and release early. All operands have already been loaded,
// outputs are disjoint, and all four QSTs are privately visible beforehand.
// There is no lookahead into the next token, traffic trace or channel state.
integer sched;
initial if(!$value$plusargs("sched=%d",sched) || sched<0 || sched>2)$fatal(1,"choose schedule 0/1/2");
integer started_mm,released_mm,retired_mm;
integer start_mm[0:3],go_mm[0:3],end_mm[0:3],first_req[0:3],last_req[0:3],first_rx[0:3],last_rx[0:3];
integer first_result[0:3],last_result[0:3],start_mac[0:3],end_mac[0:3];
integer occ_peak,stored_peak,level_full,issue_wait;
wire [31:0] mm_elapsed=tick-t0_mm;
always @(posedge clk)if(!rst && active_mm)begin
 if(mx_start && (ready_mm!==1 || mx_go || mcmd.w1!==(started_mm-1)*32768 ||
    mcmd.w3!==(started_mm-1)*128 || mcmd.w5!=256))$fatal(1,"invalid lookahead command");
 if(mx_go && (released_mm>started_mm || go_mm[released_mm-1]<=start_mm[released_mm-1]))
    $fatal(1,"released before issue");
 if(mxcore.occ>MXD || mxcore.f_count>mxcore.occ || !$onehot0(wen))$fatal(1,"bad MXU occupancy");
 if(mxcore.occ>occ_peak)occ_peak<=mxcore.occ;
 if(mxcore.f_count>stored_peak)stored_peak<=mxcore.f_count;
 if(mxcore.occ==MXD)level_full<=level_full+1;
 if(mxcore.want_iss && !mxcore.go_iss)issue_wait<=issue_wait+1;
 if(mx_req)begin
   if(sent_mx<0 || sent_mx>=256*started_mm || sent_mx>=1024)$fatal(1,"read before command");
   if(sent_mx%256==0)first_req[sent_mx/256]<=mm_elapsed;
   if(sent_mx%256==255)last_req[sent_mx/256]<=mm_elapsed;
 end
 if(valid_mx)begin
   if(got_mx%256==0)first_rx[got_mx/256]<=mm_elapsed;
   if(got_mx%256==255)last_rx[got_mx/256]<=mm_elapsed;
 end
 if(comp)begin
   if(used_mx>=released_mm*512)$fatal(1,"consumption before go");
   if(used_mx%512==0)start_mac[used_mx/512]<=mm_elapsed;
   if(used_mx%512==511)end_mac[used_mx/512]<=mm_elapsed;
 end
 if(|wen)begin
   if(tw>=512*released_mm)$fatal(1,"result before release");
   if(tw%512==0)first_result[tw/512]<=mm_elapsed;
   if(tw%512==511)last_result[tw/512]<=mm_elapsed;
 end
end
task accept_four;
 integer g;
 begin
   started_mm=0;released_mm=0;retired_mm=0;
   occ_peak=0;stored_peak=0;level_full=0;issue_wait=0;
   for(g=0;g<4;g=g+1)begin
     first_req[g]=-1;last_req[g]=-1;first_rx[g]=-1;last_rx[g]=-1;
     start_mac[g]=-1;end_mac[g]=-1;first_result[g]=-1;last_result[g]=-1;
   end
   if(done_mm || ready_mm!==1)$fatal(1,"MM queue not clean");
   while(retired_mm<4 && tick-t0_mm<100000)begin
     if(done_mm)begin
       if(retired_mm>=released_mm || tw<512*(retired_mm+1))$fatal(1,"early command completion");
       end_mm[retired_mm]=tick-t0_mm;
       retired_mm=retired_mm+1;
     end
     if(retired_mm<4)begin
       if(started_mm==released_mm && started_mm<4 && ready_mm &&
          (sched!=0 || started_mm==retired_mm))begin
          g=started_mm;
          mcmd='0;mcmd.op=OP_MM;mcmd.flags=1;
          mcmd.w1=g*32768;mcmd.w3=g*128;
          mcmd.w4='h20080;mcmd.w5=256;mcmd.w6={g[6:0],1'b0,8'd4,16'd512};
          start_mm[g]=tick-t0_mm;mx_start=1;started_mm=started_mm+1;
       end else if(released_mm<started_mm && (sched==2 || released_mm==retired_mm))begin
          mx_go=1;go_mm[released_mm]=tick-t0_mm;released_mm=released_mm+1;
       end
       if(started_mm-retired_mm>2)$fatal(1,"command queue overflow");
       @(negedge clk);mx_start=0;mx_go=0;
     end
   end
   if(started_mm!=4 || retired_mm!=4 || released_mm!=4 || sent_mx!=1024 || got_mx!=1024 ||
      tw!=2048 || valid_mx || brvalid || used_mx!=2048 || mxcore.occ!=0)
      $fatal(1,"scheduled MM did not drain");
   for(g=0;g<4;g=g+1)
      $display("MMTIME t=%0d h=%0d accept=%0d go=%0d ar0=%0d ar1=%0d r0=%0d r1=%0d c0=%0d c1=%0d write0=%0d write1=%0d done=%0d",
       t,g,start_mm[g],go_mm[g],first_req[g],last_req[g],first_rx[g],last_rx[g],
       start_mac[g],end_mac[g],first_result[g],last_result[g],end_mm[g]);
   $display("OCCUPANCY t=%0d sched=%0d depth=%0d slots=%0d stored=%0d full=%0d denied=%0d",
       t,sched,MXD,occ_peak,stored_peak,level_full,issue_wait);
 end
endtask
