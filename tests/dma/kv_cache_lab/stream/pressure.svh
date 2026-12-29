// Compare identical six-bit permission histograms arranged in two orders.
// Sample after the AXI register slices, where the memory model handshakes.
// Out is at the V output; it is an observation, not a sixth AXI channel.
reg watch_active=0;
wire first_clock=q_active && q_start && qh==0;
wire [5:0] bus_valid={e_ov,rs_v,arvo,bv,wvo,avo};
wire [5:0] bus_ready={ordy,rs_ready,arok,bready,wok,aok};
wire [5:0] bus_wait=bus_valid & ~bus_ready;
wire [5:0] bus_done=bus_valid & bus_ready;
integer trace_fd=0,log_bus,burst_order,vector_id;
integer wait_count[0:5],max_wait[0:5],wait_run[0:5],done_count[0:5];
integer sampled,pressure_tick;
reg [31:0] gate_sum;
initial begin
 if(!$value$plusargs("capture=%d",log_bus) ||
    !$value$plusargs("order=%d",burst_order) ||
    !$value$plusargs("vector_id=%d",vector_id))$fatal(1,"pressure descriptor");
 if(log_bus)begin
   trace_fd=$fopen("axi.csv","w");
   if(!trace_fd)$fatal(1,"trace file");
   $fdisplay(trace_fd,"cycle,token,awvalid,awready,awaddr,awlen,wvalid,wready,wstrb,wlast,bvalid,bready,bresp,arvalid,arready,araddr,arlen,rvalid,rready,rlast,rresp,outvalid,outready");
 end
 $display("PRESSURE order=%0d vector_id=%0d capture=%0d",burst_order,vector_id,log_bus);
end
always @(posedge clk)begin
 if(rst)begin
   sampled<=0;pressure_tick<=0;watch_active<=0;gate_sum<=0;
   for(integer j=0;j<6;j=j+1)begin
     wait_count[j]<=0;max_wait[j]<=0;wait_run[j]<=0;done_count[j]<=0;
   end
 end else if(verify_on && audit_addr==0)begin
   if(!watch_active || sampled!=t3-t0 || pressure_tick!=offset ||
      done_count[0]!=e_a || done_count[1]!=e_d || done_count[2]!=e_c ||
      done_count[3]!=e_n || done_count[4]!=e_r || done_count[5]!=e_o)
     $fatal(1,"pressure samples incomplete");
   $display("SAMPLES t=%0d ticks=%0d cumulative=%0d check=%0d",t,sampled,pressure_tick,gate_sum);
   for(integer j=0;j<6;j=j+1)begin
     $display("LANE t=%0d idx=%0d accepted=%0d waiting=%0d longest=%0d",t,j,done_count[j],wait_count[j],max_wait[j]);
     if(wait_run[j])$fatal(1,"stalled interface at session boundary");
     wait_count[j]<=0;max_wait[j]<=0;wait_run[j]<=0;done_count[j]<=0;
   end
   sampled<=0;watch_active<=0;
 end else if(watch_active || first_clock)begin
   if(first_clock && watch_active)$fatal(1,"double sampling");
   if(tick!==pressure_tick || (^bus_valid)===1'bx || (^bus_ready)===1'bx)
     $fatal(1,"bad pressure sampling point");
   watch_active<=1;sampled<=sampled+1;pressure_tick<=pressure_tick+1;
   gate_sum<=33*gate_sum+pauses[tick];
   for(integer j=0;j<6;j=j+1)begin
     if(bus_done[j])done_count[j]<=done_count[j]+1;
     if(bus_wait[j])begin
       wait_count[j]<=wait_count[j]+1;wait_run[j]<=wait_run[j]+1;
       if(wait_run[j]+1>max_wait[j])max_wait[j]<=wait_run[j]+1;
     end else wait_run[j]<=0;
   end
   if(log_bus && t==first_t+count-1)$fdisplay(trace_fd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d",
     tick,t,avo,aok,avo?END_BASE+a_out[31:0]:0,avo?a_out[39:32]:0,wvo,wok,wvo?w_out[143:128]:0,wvo?w_out[144]:0,
     bv,bready,bv?sim_resp:0,arvo,arok,arvo?END_BASE+aro[31:0]:0,arvo?aro[39:32]:0,rs_v,rs_ready,
     rs_v && rs%16==15,0,e_ov,ordy);
 end
end
final begin if(trace_fd)$fclose(trace_fd);end
