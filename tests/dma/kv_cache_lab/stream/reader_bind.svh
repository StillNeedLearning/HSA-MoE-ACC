// Compare the combined synthesizable reader against the separately connected
// issuer, transpose, bus model, byte oracle and the upstream result checks.
wire r_ar,r_ir,r_ov,r_active,r_denied;
wire [31:0] r_ar_addr;
wire [127:0] r_out;
wire r_iv=rvalid && permit && read_on && grp;
integer reader_ar,reader_in,reader_out,reader_holds;
`ifdef DIRECT_ENDPOINT
integer ingress_peak,core_peak,ingress_area;
always @(posedge clk)begin
 if(rst || arm_chain)begin ingress_peak<=0;core_peak<=0;ingress_area<=0;end
 else if(read_on)begin
   if(pathb.level+ov1!==rg-shipped || pathb.extra_words>SMALL_SLOTS ||
      pathb.core_words>RESERVATION || pathb.extra_words!==assembled.store.extra_words ||
      pathb.extra_words!==endpoint.direct.banked.reader.store.extra_words)
     $fatal(1,"elastic buffer accounting");
   if(pathb.extra_words>ingress_peak)ingress_peak<=pathb.extra_words;
   if(pathb.core_words>core_peak)core_peak<=pathb.core_words;
   ingress_area<=ingress_area+pathb.extra_words;
 end
end
`endif
`ifdef SUB_DIMS
small_reader #(.DIMS(`SUB_DIMS),.EXTRA_BURSTS(EXTRA_TILE)) assembled(
`else
tiled_reader #(.ROLL(`TILE_ROLL),.EARLY(`TILE_EARLY),.LINEAR(EXPECTED_JUMPS==0),
               .EXTRA_BURSTS(EXTRA_TILE),.INGRESS(SMALL_SLOTS)) assembled(
`endif
 .clk(clk),.rst(rst),.arm(arm_chain),.authorized(authorized==1),.base_addr(32'd0),
 .credit(credit[3:0]),.row_req(req),.ar_ready(arr),.ar_valid(r_ar),.ar_addr(r_ar_addr),
 .iv(r_iv),.ir(r_ir),.idata(rdata[127:0]),
 .ov(r_ov),.ordy(ordy && grp),.odata(r_out),
 .active(r_active),.denied(r_denied));
always @(posedge clk)begin
 if(rst || arm_chain)begin reader_ar<=0;reader_in<=0;reader_out<=0;reader_holds<=0;end
 else begin
   if(r_ar!==arv || r_active!==chain_active || r_denied!==chain_denied ||
      (arv && r_ar_addr!==ara) || (r_active && r_ir!==ir1) ||
      r_ov!==ov1 || (r_ov && r_out!==od1) || (r_iv && !r_active))
       $fatal(1,"reader mismatch t=%d cyc=%d",t,cyc);
   if(r_ar && arr)reader_ar<=reader_ar+1;
   if(r_iv && r_ir)reader_in<=reader_in+1;
   if(r_iv && !r_ir)reader_holds<=reader_holds+1;
   if(r_ov && ordy)reader_out<=reader_out+1;
 end
end
task reader_report;begin
`ifdef DIRECT_ENDPOINT
 if(ingress_peak>SMALL_SLOTS || pathb.extra_words || ingress_peak+core_peak+1<peakbuf)
   $fatal(1,"ingress end");
 $display("ELASTIC t=%0d core=%0d queue=%0d peak=%0d area=%0d",t,core_peak,SMALL_SLOTS,ingress_peak,ingress_area);
`endif
 if(reader_ar!=512 || reader_in!=8192 || reader_out!=8192 || r_active || r_ov)
   $fatal(1,"incomplete reader");
 $display("READER t=%0d requests=%0d inputs=%0d outputs=%0d holds=%0d linear=%0d extra=%0d",
           t,reader_ar,reader_in,reader_out,reader_holds,(EXPECTED_JUMPS==0),EXTRA_TILE);
end endtask
