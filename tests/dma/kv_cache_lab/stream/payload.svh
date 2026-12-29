// Record the actual DDR-model handshakes and the 128-bit stream delivered
// to the MXU input packer. No probes feed back into the measured design.
// The cycle count excludes the software fixture and TMEM reference check.
integer pf,pticks=0,pstep=0;
`ifdef PER_HEAD_LAYOUT
wire [31:0] capture_wa=phys_aw[31:0],capture_ra=phys_ar[31:0];
`else
wire [31:0] capture_wa=END_BASE+a_out[31:0],capture_ra=END_BASE+aro[31:0];
`endif
reg in_step=0;
initial begin
 pf=$fopen("payload.csv","w");
 if(!pf)$fatal(1,"payload file");
 $fdisplay(pf,"cycle,token,awvalid,awready,awaddr,awlen,wvalid,wready,wstrb,wlast,bvalid,bready,bresp,arvalid,arready,araddr,arlen,rvalid,rready,rlast,rresp,outvalid,outready,wdata,rdata,outdata");
end
always @(posedge clk)if(!rst)begin
 if(verify_on && audit_addr==0)begin
   if(!in_step || pstep!=t3-t0 || pticks!=offset)$fatal(1,"payload length");
   $display("PAYLOAD t=%0d ticks=%0d end_tick=%0d",t,pstep,pticks);
   in_step<=0;pstep<=0;
 end else if(in_step || (q_active && q_start && qh==0))begin
   if(pticks!=tick)$fatal(1,"payload phase");
   in_step<=1;pstep<=pstep+1;pticks<=pticks+1;
   $fdisplay(pf,"%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,0x%0h,0x%0h,0x%0h",
     tick,t,avo,aok,avo?capture_wa:0,avo?a_out[39:32]:0,
     wvo,wok,wvo?w_out[143:128]:0,wvo?w_out[144]:0,bv,bready,bv?sim_resp:0,
     arvo,arok,arvo?capture_ra:0,arvo?aro[39:32]:0,
     rs_v,rs_ready,rs_v && end_physical,0,e_ov,ordy,
     wvo?w_out[127:0]:128'b0,rs_v?sendword:128'b0,e_ov?e_out:128'b0);
 end
end
final begin if(pf)$fclose(pf);end
