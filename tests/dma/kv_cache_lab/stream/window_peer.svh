// A single ordered read fabric for the WHOLE window, including the three
// MXU command boundaries. A second reader has its own release times, never
// backpressures, and consumes the same data slots as real V return beats.
// The V scan also competes with both clients for the shared W/R data port.
integer traffic,notell,live_at,qput,qget,live_a,live_b,done_a,done_b;
integer beat_b,high_queue,served,held_back,max_spec,sum_spec,changed;
integer max_target,starving,excluded;
reg prefer_b,last_other;
reg owner_b[0:7];
integer qdue[0:7],qtime[0:7],qindex[0:7];
reg [2:0] prev_target;
initial begin
 if(!$value$plusargs("traffic=%d",traffic))traffic=0;
 if(!$value$plusargs("notell=%d",notell))notell=0;
 if(!$value$plusargs("wp_mode=%d",window_policy))window_policy=4;
 if(!$value$plusargs("pacing=%d",pacing))pacing=0;
 if(traffic<0 || traffic>2 || notell<0 || notell>1 || window_policy<0 ||
    window_policy>5 || !(pacing==0 || pacing==1 || pacing==3 || pacing==4 || pacing==8))
    $fatal(1,"whole-window controls");
`ifdef LIGHT_WINDOW
 $display("WINDOW_FEEDBACK budget=6 policy=%0d traffic=%0d pace=%0d silent=%0d",window_policy,traffic,pacing,notell);
`else
 $display("WINDOW_FEEDBACK budget=5 policy=%0d traffic=%0d pace=%0d silent=%0d",window_policy,traffic,pacing,notell);
`endif
end
function automatic integer available_at(input integer n);
 available_at=32+((traffic==1) ? 48*n : 384*(n/8));
endfunction
wire sharing_now=read_on && !arm_chain && traffic!=0;
wire have_slot=sharing_now && qput-qget<8;
wire waiting_b=live_b<128 && cyc-live_at>=available_at(live_b);
wire admit_b=waiting_b && (!arvo || prefer_b);
assign peer_accepts_ar=traffic==0 || (have_slot && !admit_b);
wire put_a=sharing_now && arvo && arok;
wire put_b=have_slot && admit_b && ar_slot;
wire readable=sharing_now && qget<qput;
assign peer_accepts_r=traffic==0 || (readable && !owner_b[qget%8]);
wire take_a=sharing_now && rs_v && rs_ready;
wire take_b=readable && owner_b[qget%8] && cyc>=qdue[qget%8] && allow_r;
assign peer_transfer=take_b && !notell;
wire [31:0] total_demands=phys/128+nreq;
wire [31:0] extra_beats=16*ar>8*total_demands ? 16*ar-8*total_demands : 0;
wire empty_observed=ordy && !ov && !(rvalid && permit && read_on) && ar>rg/16;
wire actual_dry=issue_chain.adaptive.control.dry;
`ifdef LIGHT_WINDOW
// Audit decisions using only the stream counters and the previous peer
// handshake. Do not use the implementation's internal state as the oracle.
integer dry_samples,high_samples,ref_lead,raised,lowered,at_four,light_total;
wire light_rv=rvalid && permit && read_on;
always @(posedge clk)begin
 if(rst || arm_chain)begin
   dry_samples<=0;high_samples<=0;ref_lead<=3;raised<=0;lowered<=0;at_four<=0;light_total<=0;
 end else if(read_on && chain_active && window_policy==5)begin
   if(issuer_lead!==ref_lead[2:0])$fatal(1,"light window mismatch");
   light_total<=light_total+1;
   if(ref_lead==4)at_four<=at_four+1;
   if(rg==0 || ov || light_rv || ref_lead==4)dry_samples<=0;
   else if(empty_observed && !last_other)begin
     if(dry_samples==2)begin ref_lead<=4;raised<=raised+1;dry_samples<=0;end
     else dry_samples<=dry_samples+1;
   end
   if(ref_lead==3 || rg-shipped<32 || !ov)high_samples<=0;
   else if(!ordy)begin
     if(high_samples==7)begin ref_lead<=3;lowered<=lowered+1;high_samples<=0;end
     else high_samples<=high_samples+1;
   end
 end
end
`endif
always @(posedge clk)begin
 if(rst || arm_chain)begin
   live_at<=cyc;qput<=0;qget<=0;live_a<=0;live_b<=0;done_a<=0;done_b<=0;
   beat_b<=0;prefer_b<=0;last_other<=0;high_queue<=0;served<=0;held_back<=0;
   max_spec<=0;sum_spec<=0;changed<=0;max_target<=0;starving<=0;excluded<=0;
`ifdef LIGHT_WINDOW
   prev_target<=window_policy==5 ? 3 : window_policy[2:0];
`else
   prev_target<=window_policy==5 ? 0 : window_policy[2:0];
`endif
 end else if(read_on)begin
   if(issuer_lead!==endpoint_lead || issuer_lead!==assembled_lead || issuer_lead>4 ||
      extra_beats>64 || (window_policy<5 && issuer_lead!==window_policy[2:0]))
     $fatal(1,"lookahead disagreement");
   if(chain_active && (issue_chain.adaptive.control.peer_q!==last_other ||
       actual_dry!==(empty_observed && !last_other)))$fatal(1,"feedback alignment");
   if(window_policy==4 && arv!==(chain_active && total_demands!=0 && ar<512 &&
      ar<total_demands/2+4 && ar-rg/16<credit))$fatal(1,"fixed window policy parity");
   if(window_policy==0 && (extra_beats || (arv && (ar+1)*2>total_demands)))
     $fatal(1,"early access in demand mode");
`ifdef LIGHT_WINDOW
   // Ignore the return to 3 after the last output. The matrix tail
   // continues for another 42 clocks after issue_chain becomes idle.
   if(chain_active && issuer_lead!=prev_target)changed<=changed+1;
`else
   if(issuer_lead!=prev_target)changed<=changed+1;
`endif
   prev_target<=issuer_lead;
   if(issuer_lead>max_target)max_target<=issuer_lead;
   if(extra_beats>max_spec)max_spec<=extra_beats;
   sum_spec<=sum_spec+extra_beats;
   if(empty_observed)starving<=starving+1;
   if(empty_observed && last_other)excluded<=excluded+1;
   if((take_a && take_b) || (put_a && put_b) ||
      ((take_b || (rs_v && rs_ready)) && wvo && wok))
      $fatal(1,"two transfers on one data or address port");
   last_other<=peer_transfer;
   if(sharing_now)begin
     if(live_a!=ag || done_a!=rs/16 || done_b>live_b || qput!=live_a+live_b ||
        qget!=done_a+done_b || qget>qput || qput-qget>8)$fatal(1,"fabric accounting");
     if(qput-qget>high_queue)high_queue<=qput-qget;
     if(arvo && !arok && ar_slot)held_back<=held_back+1;
     if(put_a || put_b)begin
       owner_b[qput%8]<=put_b;qdue[qput%8]<=cyc+ret_delay;qtime[qput%8]<=cyc;
       qindex[qput%8]<=put_b ? live_b : live_a;
       qput<=qput+1;prefer_b<=put_a;
       if(put_a)live_a<=live_a+1;
       if(put_b)live_b<=live_b+1;
     end
     if(take_a || take_b)begin
       if(!readable || owner_b[qget%8]!==take_b || cyc<qdue[qget%8] ||
          qindex[qget%8]!=(take_a ? done_a : done_b))$fatal(1,"fabric order");
     end
     if(take_a && rs%16==15)begin qget<=qget+1;done_a<=done_a+1;end
     if(take_b)begin
       served<=served+1;
       if(beat_b==15)begin
         $display("GUEST t=%0d n=%0d release=%0d ar=%0d last=%0d",t,done_b,available_at(done_b),
                      qtime[qget%8]-live_at,cyc-live_at);
         beat_b<=0;done_b<=done_b+1;qget<=qget+1;
       end else beat_b<=beat_b+1;
     end
   end
 end
end
task report_window_clients;
begin
`ifdef LIGHT_WINDOW
 if(window_policy==5 && (raised+lowered!=changed || light_total==0))
   $fatal(1,"light event counts raised=%d lowered=%d changed=%d seen=%d",raised,lowered,changed,light_total);
 $display("LIGHT t=%0d seen=%0d at_four=%0d raised=%0d lowered=%0d",t,light_total,at_four,raised,lowered);
`endif
 if((traffic!=0 && (live_a!=512 || live_b!=128 || done_a!=512 || done_b!=128 ||
     qget!=640 || qput!=640 || beat_b || served!=2048 || high_queue>8 || high_queue==0)) ||
    (traffic==0 && (qget || served)) || (notell && excluded))$fatal(1,"window tail");
 $display("PORT_LOAD t=%0d guest_beats=%0d peak=%0d a_waits=%0d extra_max=%0d area=%0d changes=%0d max_lead=%0d hungry=%0d excluded=%0d ticks=%0d",t,served,high_queue,held_back,max_spec,sum_spec,changed,max_target,starving,excluded,t2-t1);
end endtask
