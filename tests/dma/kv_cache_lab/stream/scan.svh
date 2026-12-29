// A drain may share the V read pass. Each W follows the matching R.
// The optional single-port service model allows one R or W transfer per
// cycle. Changing direction pays a decision edge and a programmable gap.
integer shared_bus,turn_cost,batch_power,inject_b,scan_enabled;
integer toggles,concurrent,peak_queue,wait_dir,scan_start,scan_end;
reg write_dir=0;
reg [12:0] scan_word;
wire scan_ready,scan_done;
wire [5:0] queue_level;
wire scan_valid=scan_active && ro_valid && irf && read_on && (|ro_mask);
wire begin_scan=scan_active && start && seg==0;
assign scan_accept=!scan_active || !(|ro_mask) || scan_ready;
assign allow_w=!scan_active || !shared_bus || (write_dir && !wait_dir);
assign allow_r=!scan_active || !shared_bus || (!write_dir && !wait_dir);
assign sim_resp=scan_active && inject_b && bout==511 ? 2'b10 : 2'b00;
flush_queue queue(.clk(clk),.rst(rst),.arm(begin_scan),.column(slot[7:4]),.dirty(dirty_mask),
 .log_batch(batch_power[2:0]),.iv(scan_valid),.ir(scan_ready),.word_index(scan_word),.data(ro_data),
 .av(s_av),.ar(ardi),.addr(s_wa),.wv(s_wv),.wr(wrdi),.wd(s_wd),.mask(s_mask),
 .bv(bvo && bok && scan_active),.br(s_br),.resp(resp),.done(scan_done),.failed(scan_fail),.level(queue_level));
initial begin
 if(!$value$plusargs("shared=%d",shared_bus))shared_bus=1;
 if(!$value$plusargs("turn=%d",turn_cost))turn_cost=4;
 if(!$value$plusargs("batch=%d",batch_power))batch_power=3;
 if(!$value$plusargs("inject=%d",inject_b))inject_b=0;
 if(!$value$plusargs("scan=%d",scan_enabled))scan_enabled=1;
 if(batch_power<0 || batch_power>5 || turn_cost<0 || turn_cost>32)$fatal(1,"scan parameters");
end
always @(posedge clk)begin
 if(ri_valid && ri_ready)scan_word<=r_word;
 if(scan_active)begin
   if(wr_idle || !dirty || draining || queue_level>32)$fatal(1,"unsafe scan status");
   if(scan_valid && scan_ready && ro_data!==refv[scan_word])$fatal(1,"stale writeback");
   if(wvo && wok && rs_v && rs_ready)begin
     concurrent<=concurrent+1;if(shared_bus)$fatal(1,"overlapping bus use");
   end
   if(queue_level>peak_queue)peak_queue<=queue_level;
   if(shared_bus)begin
     if(wait_dir>0)wait_dir<=wait_dir-1;
     else if(!write_dir && wvo && (!rs_v || rs_ready))begin
       write_dir<=1;wait_dir<=turn_cost;toggles<=toggles+1;
     end else if(write_dir && !wvo)begin
       write_dir<=0;wait_dir<=turn_cost;toggles<=toggles+1;
     end
   end
 end
end
task scan_begin;
begin
 if(!wc || !dirty || !flush_ready || awgot || wgot || ack)$fatal(1,"scan start");
 toggles=0;concurrent=0;peak_queue=0;wait_dir=0;write_dir=0;
 scan_active=1;write_on=1;since=cyc;
end endtask
task scan_finish;
begin
 while(!scan_done && cyc-t2<8000)@(negedge clk);
 if(scan_done!==1 || scan_fail!==inject_b[0] || ack!=512 || awgot!=512 || wgot!=512 ||
    bout!=512 || bvo || avo || wvo || ro_valid || !dirty || wr_idle)
   $fatal(1,"scan incomplete");
 // One explicit commit edge. Memory may be inspected only after this point.
 write_on=0;scan_active=0;scan_commit=1;@(negedge clk);scan_commit=0;
 if(inject_b)begin
   if(!fault || wr_idle || !dirty)$fatal(1,"fault not held");
   $fatal(1,"EXPECTED_SCAN_B_FAILURE preserved=1 ack=512");
 end
 if(!wr_idle || fault || dirty || queue_level!=0)$fatal(1,"bad scan commit");
 for(integer k=0;k<8192;k=k+1)
    if(mem[k]!==refv[k])$fatal(1,"scan DDR mismatch index=%0d",k);
 expected_mask=0;
 $display("SCAN t=%0d shared=%0d turn=%0d logbatch=%0d changes=%0d simultaneous=%0d peak=%0d residual=%0d",t,shared_bus,turn_cost,batch_power,toggles,concurrent,peak_queue,cyc-t2);
end endtask
