// Private writer, private MXU and two independent observer fixtures.
// One observer deliberately bypasses the interlock. Never wire it in a
// real system. The other one is held through the public retirement edge.
wire [31:0] ext_v=END_BASE+67584*ext_head+33792;
wire [31:0] ext_s=END_BASE+67584*ext_head+66560;
wire [1023:0] ext_vb,ext_sb;
for(genvar k=0;k<8;k=k+1)assign ext_vb[k*128+:128]=mem[2048*ext_head+k];
for(genvar j=0;j<32;j=j+1)assign ext_sb[32*j+:32]=q_published[ext_head*256+j];
wire host_close=verify_on && audit_addr==0;
wire too_soon=misuse==1 && t==256 && verify_on && audit_addr==1;
wire revoke_host=misuse==2 && t==256 && verify_on && audit_addr==1;
wire release_host=(t==257 && verify_on && audit_addr==1) || too_soon;
wire idle_host=!read_on && !write_on && !scan_active && !q_active &&
     !avo && !wvo && !bvo && !arvo && !rvalid && !q_av && !q_wv && wr_idle;
wire ext_start=t==256 && start && read_on && seg==0;
head_map host_map(.clk(clk),.rst(rst),.bind_region(host_hold),.base(END_BASE),.bad_base(host_bad_base),
   .offset_r(ara),.offset_w(wa_in),.phys_r(host_ra),.phys_w(host_wa));
v_region #(.SPLIT(1)) ownership(
 .clk(clk),.rst(rst),.restore(host_init),.acquire(host_hold),.quiescent(1'b1),
 .authorized(!revoke_host),.failure(fault || q_fault || scan_fail || host_bad_base),
 .base(END_BASE),.begin_step(q_start && qh==0),.end_step(host_close),.retire(release_host),
 .dirty(dirty),.idle(idle_host),
 // Check a conservative bounding interval for both 128-byte LD chunks.
 .first(ext_v),.last(ext_s+32'd127),.overflow(1'b0),
 .safe(host_safe),.owned(host_owned),.public_ready(host_free),.fault(host_fail));
wire [1:0] ext_done;
wire [31:0] ext_code[0:1],ext_scale[0:1];
for(genvar v=0;v<2;v=v+1)begin:observers
 row_observer #(.CHECKED(v)) other(
   .clk(clk),.rst(rst),.arm(ext_start),.permit(v==0 || host_safe),.cyc(cyc),
   .v_address(ext_v),.s_address(ext_s),.v_bytes(ext_vb),.s_bytes(ext_sb),
   .complete(ext_done[v]),.code(ext_code[v]),.scale(ext_scale[v]));
end
integer release_cycle=-1;
reg expected_stop=0;
always @(posedge clk)if(!rst)begin
   if(too_soon || revoke_host)begin
     if(host_owned!==0 || host_safe!==0 || host_free!==0 || dirty!==1 || !ext_done[0] ||
        ext_done[1])$fatal(1,"unlocked after invalid operation");
     expected_stop<=1;
   end else if(expected_stop)begin
     if(host_fail!==1 || host_safe!==0 || host_free!==0 || ext_done[1])
         $fatal(1,"early public read");
     $fatal(1,"EXPECTED_HOST_BLOCK mode=%0d public=0 dirty=1",misuse);
   end else if(!misuse && host_fail)$fatal(1,"unexpected ownership failure");
   if(avo && (a_out[31:0]>=135168 || phys_aw[3:0]!=0))$fatal(1,"host AW");
   if(arvo && (aro[31:0]>=131072 || phys_ar[7:0]!=0 || phys_ar[11:0]+256>4096))$fatal(1,"host AR");
   if(host_close)begin
      if(host_safe!==0 || host_owned!==1 || host_free!==0 || ext_done[1] ||
         (t==256 && ext_done[0]!==1))$fatal(1,"premature public read");
      $display("OWN t=%0d raw_end=%0d dirty=%0d idle=%0d safe=%0d bypass=%0d",
                t,cyc,dirty,idle_host,host_safe,ext_done[0]);
   end
   if(release_host && !too_soon)begin
      if(!idle_host || dirty || host_fail || host_safe || ext_done[1])$fatal(1,"bad final release");
      release_cycle<=cyc;
   end
   // scan_done remains high while the reader finishes. Check the single
   // commit edge, including the registered external veto.
   if(misuse==3 && t==257 && scan_commit)begin
      if(!scan_fail || host_fail!==1 || host_safe!==0 || host_free!==0 || ext_done[1])
         $fatal(1,"reader escaped failed writeback");
      $display("DENIED ack=%0d failed=%0d dirty=%0d safe=%0d public=%0d",ack,scan_fail,dirty,host_safe,host_free);
   end
end
task host_final;
  begin
    if(misuse || host_fail || host_free!==1 || host_owned!==0 || host_safe!==1 ||
       release_cycle<0 || ext_done!==3 || ext_code[1]!==ext_vb[31:0] ||
       ext_scale[1]!==ext_sb[31:0] || ext_scale[0]!==ext_scale[1])$fatal(1,"external read check");
    $display("HOST_RELEASE raw_retire=%0d bind_cost=1 end_cost=3 retire_cost=1 charged=%0d",
             release_cycle,offset+5);
  end
endtask

task host_open;
  begin
    if(host_bad_base || grp || first_t!=255 || count!=3 || nrow!=4)$fatal(1,"host binding");
    host_init=1;@(negedge clk);host_init=0;#1;
    if(host_free!==1 || host_fail!==0)$fatal(1,"initial restore");
    host_hold=1;@(negedge clk);host_hold=0;#1;
    if(host_owned!==1 || host_safe!==0 || host_fail!==0)$fatal(1,"host interlock");
    $display("ROW_HOST base=%0d stride=67584 vt=33792 vs=66560 head=%0d fault=%0d",END_BASE,ext_head,misuse);
  end
endtask
