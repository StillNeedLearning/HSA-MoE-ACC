// Synthetic competing read client. One ordered queue for both clients,
// 8 combined address slots, round-robin AR, 16 beats per burst, at most
// one returned data beat per cycle. The second receiver never backpressures.
// Only timing of the second client is modeled; the MXU data remains checked.
integer arrival,posted_a,posted_b,done_a,done_b,published,retired;
integer peer_beat,peak_flight,shared_stalls;
reg other_first;
reg kind[0:7];
integer earliest[0:7],issued_at[0:7],qid[0:7];
initial begin
 if(!$value$plusargs("arrival=%d",arrival))arrival=0;
 if(arrival<0 || arrival>1)$fatal(1,"invalid competing workload");
end
function automatic integer released(input integer n);
  // Same 32 bursts: spread out by 48 clocks or in trains of eight.
  released=32+(arrival==0 ? 48*n : 384*(n/8));
endfunction
wire peer_enabled=read_on && !start;
wire peer_room=peer_enabled && published-retired<8;
wire peer_wants=posted_b<32 && cyc-rt0>=released(posted_b);
wire peer_wins=peer_wants && (!arvo || other_first);
assign peer_accepts_ar=peer_room && !peer_wins;
wire post_a=arvo && arok;
wire post_b=peer_room && peer_wins && ar_slot;
wire has_head=peer_enabled && retired<published;
assign peer_accepts_r=has_head && !kind[retired%8];
wire serve_b=has_head && kind[retired%8] && cyc>=earliest[retired%8];
wire serve_a=rs_v && rs_ready;
`ifdef SHARING_HINT
integer hint_off,actual_beats,ignored_gaps,empty_cycles;
reg prev_b;
initial begin
 if(!$value$plusargs("hint_off=%d",hint_off))hint_off=0;
 if(hint_off<0 || hint_off>1)$fatal(1,"invalid feedback");
end
assign peer_transfer=serve_b && !hint_off;
always @(posedge clk)begin
 if(rst || (read_on && start))begin
   prev_b<=0;actual_beats<=0;ignored_gaps<=0;empty_cycles<=0;
 end else if(peer_enabled)begin
   if(control.peer_q!==(prev_b && !hint_off) ||
      control.dry!==(control.empty_slot && !(prev_b && !hint_off)))
      $fatal(1,"peer indication alignment");
   prev_b<=serve_b;
   if(serve_b) actual_beats<=actual_beats+1;
   if(control.empty_slot) empty_cycles<=empty_cycles+1;
   if(control.empty_slot && !control.dry)ignored_gaps<=ignored_gaps+1;
 end
end
`endif
always @(posedge clk)begin
 if(rst || (read_on && start))begin
    published<=0;retired<=0;other_first<=0;peer_beat<=0;
    posted_a<=0;posted_b<=0;done_a<=0;done_b<=0;peak_flight<=0;shared_stalls<=0;
 end else if(peer_enabled)begin
    if((post_a && post_b) || (serve_a && serve_b) || posted_a!=ag || done_a!=rs/16 ||
       published!=posted_a+posted_b || retired!=done_a+done_b ||
       published-retired>8 || retired>published || done_b>posted_b)
        $fatal(1,"shared port accounting");
    if(published-retired>peak_flight)peak_flight<=published-retired;
    if(arvo && !arok && ar_slot)shared_stalls<=shared_stalls+1;
    if(post_a || post_b)begin
       kind[published%8]<=post_b;
       earliest[published%8]<=cyc+ret_delay;
       issued_at[published%8]<=cyc;
       qid[published%8]<=post_a ? posted_a : posted_b;
       published<=published+1;other_first<=post_a;
       if(post_a)posted_a<=posted_a+1;
       if(post_b)posted_b<=posted_b+1;
    end
    if(serve_a || serve_b)begin
      if(!has_head || cyc<earliest[retired%8] || kind[retired%8]!==serve_b ||
         qid[retired%8]!=(serve_a?done_a:done_b))$fatal(1,"shared order");
    end
    if(serve_a && rs%16==15)begin
       retired<=retired+1;done_a<=done_a+1;
    end
    if(serve_b)begin
       if(peer_beat==15)begin
          $display("OTHER seg=%0d n=%0d release=%0d ar=%0d last=%0d",seg,done_b,
                   released(done_b),issued_at[retired%8]-rt0,cyc-rt0);
          retired<=retired+1;done_b<=done_b+1;peer_beat<=0;
       end else peer_beat<=peer_beat+1;
    end
 end
end
task peer_report;begin
`ifdef SHARING_HINT
 if(actual_beats!=512 || ignored_gaps>actual_beats || ignored_gaps>empty_cycles ||
    (hint_off && ignored_gaps))$fatal(1,"feedback accounting");
 $display("FEEDBACK seg=%0d off=%0d other=%0d empty=%0d ignored=%0d",seg,hint_off,
          actual_beats,empty_cycles,ignored_gaps);
`endif
 if(published!=160 || retired!=160 || done_a!=128 || done_b!=32 || peer_beat!=0 ||
    posted_a!=128 || posted_b!=32 || peak_flight>8 || !peak_flight)
    $fatal(1,"peer incomplete");
 $display("SHARED seg=%0d arrival=%0d primary=%0d secondary=%0d peak=%0d waits=%0d",
            seg,arrival,done_a,done_b,peak_flight,shared_stalls);
end endtask
