// Optional read-policy experiment with variable consumer speed. The issuer
// receives current handshake signals only; it never sees the scenario index.
integer policy,pace,latency_profile;
integer ahead_area,extra_peak,reserve_peak,frontier,lead_peak,raises,cuts,issued_early;
integer cold_lead,warm_lead,raw_dry,active_cycles,changes,slow_cycles;
reg [2:0] old_lead;
wire [2:0] lead;
wire [31:0] speculative=(ar*16>nreq*8) ? ar*16-nreq*8 : 0;
wire [31:0] reserved=ar*16-outp;
wire slow_half=(pace==1) || (pace==2 && outp>=1024) || (pace==3 && outp<1024);
// Additional out-of-sample speeds for the four-epoch controller.
assign consumer_ok=(pace==10) ? (cyc-rt0)%3==0 :
                   (pace==9) ? (outp%1024<512 || (cyc-rt0)%2==0) :
                   (pace==8) ? (cyc-rt0)%5<3 :
                   (pace==7) ? (cyc-rt0)%320<200 :
                   (pace==6) ? (cyc-rt0)%192<48 :
                   (pace==5) ? (cyc-rt0)%112<72 :
                   (pace==4) ? ((cyc-rt0)%160<104) : (!slow_half || (cyc-rt0)%2==0);
wire [31:0] ret_delay=latency_profile==1 ? (ag<64 ? 4 : delay_r) :
                     latency_profile==2 ? (ag<64 ? delay_r : 4) : delay_r;
wire policy_ar;
`ifdef REFILL
initial $display("REFILL budget=5");
lookahead #(.BUDGET(5)) control(
 `ifdef SHARING_HINT
 .peer_transfer(peer_transfer),
 `endif
`elsif RATE_MEMORY
lookahead #(.BUDGET(4)) control(
 `ifdef SHARING_HINT
 .peer_transfer(peer_transfer),
 `endif
`elsif SHARING_HINT
lookahead #(.BUDGET(3)) control(
 .peer_transfer(peer_transfer),
`elsif FILTER_SLOW
lookahead #(.BUDGET(2)) control(
`elsif BUDGET
lookahead #(.BUDGET(1)) control(
`else
lookahead control(
`endif
 .clk(clk),.rst(rst),.launch(start),.active(read_on),
 .mode(policy[2:0]),.credit(credit[3:0]),.requests(nreq[8:0]),
 .issued(ar[7:0]),.limit(bursts[7:0]),.complete(8'(rg/16)),.level(7'(rg-outp)),
 .have(ov),.consumer_ready(ordy),.r_valid(rvalid),.ar_ready(arr),
 .issue(policy_ar),.ahead(lead));
assign arv=policy_ar;
initial begin
 if(!$value$plusargs("policy=%d",policy)) policy=0;
 if(!$value$plusargs("pace=%d",pace)) pace=0;
 if(!$value$plusargs("latprof=%d",latency_profile))latency_profile=0;
 if(policy<0 || policy>5 || pace<0 || pace>10 || latency_profile<0 || latency_profile>2)
     $fatal(1,"bad policy");
end
task reset_policy_counts;begin
 ahead_area=0;extra_peak=0;reserve_peak=0;lead_peak=0;raises=0;cuts=0;issued_early=0;
 cold_lead=0;warm_lead=0;raw_dry=0;active_cycles=0;changes=0;slow_cycles=0;
end endtask
reg a_held=0;reg [31:0] a_prev;
always @(posedge clk) begin
 a_held<=!rst && arv && !arr;
 a_prev<=ara;
 if(!rst && a_held && (!arv || ara!==a_prev))$fatal(1,"prefetch changed on stall");
 if(!rst && read_on)begin
   if(grp || lead>4 || speculative>64 || reserved>128 || ar*16<outp ||
      (arv && (nreq==0 || ar>=bursts)))$fatal(1,"prefetch bounds");
   if(policy==0 && (arv!==demand_ar))$fatal(1,"demand parity");
   if(arv && arr && (ar+1)*2>nreq)issued_early<=issued_early+1;
   if(speculative>extra_peak) extra_peak<=speculative;
   if(reserved>reserve_peak) reserve_peak<=reserved;
   if(!consumer_ok)slow_cycles<=slow_cycles+1;
   if(lead>lead_peak)lead_peak<=lead;
   if(ordy && !ov && !rvalid) raw_dry<=raw_dry+1;
   ahead_area<=ahead_area+speculative;
   active_cycles<=active_cycles+1;
   if(!start)begin
     if(outp<1024)cold_lead<=cold_lead+lead;
     else warm_lead<=warm_lead+lead;
   end
   if(!start && lead!=old_lead)begin
      changes<=changes+1;
      if(lead>old_lead)raises<=raises+1;
      else cuts<=cuts+1;
   end
 end
 old_lead<=(start && policy==5) ? 0 : lead;
end
task show_policy;begin
 $display("LOOK t=%0d policy=%0d pace=%0d profile=%0d posted=%0d extra=%0d reserve=%0d area=%0d maxlead=%0d up=%0d down=%0d cold=%0d warm=%0d dry=%0d cycles=%0d slow=%0d",t,policy,pace,latency_profile,issued_early,extra_peak,reserve_peak,ahead_area,lead_peak,raises,cuts,cold_lead,warm_lead,raw_dry,active_cycles,slow_cycles);
end endtask
