// Debug-only registered samples. They change on the actual handshakes.
wire [7:0] ddr0=mem[0][7:0];
wire [7:0] ddr1=mem[0][15:8];
reg merge_hit=0,deliver_hit=0,watch_word=0;
reg [7:0] merged0,merged1,to_mxu0,to_mxu1;
always @(posedge clk) begin
  if(rst)begin
    merge_hit<=0;deliver_hit<=0;watch_word<=0;
  end else begin
    if(ri_ready)watch_word<=ri_valid && r_word==0;
    merge_hit<=watch_word && ro_valid && ro_ready;
    if(watch_word && ro_valid && ro_ready) begin
      merged0<=ro_data[7:0];merged1<=ro_data[15:8];
    end
    deliver_hit<=read_on && ov && ordy && seg==0 && outp==0;
    if(read_on && ov && ordy && seg==0 && outp==0)begin
      to_mxu0<=od[7:0];to_mxu1<=od[15:8];
    end
  end
end
wire [31:0] pending_w=aw-ack;
wire [31:0] write_acks=ack;

// One ordered, single-ID AXI slave boundary. Rows outside the timed interval
// are intentionally excluded. No model payload is needed to profile timing.
integer axifd;
initial begin
 axifd=$fopen("axi.csv","w");
 if(!axifd)$fatal(1,"trace file");
 $fdisplay(axifd,"cycle,token,awvalid,awready,awaddr,awlen,wvalid,wready,wstrb,wlast,bvalid,bready,bresp,arvalid,arready,araddr,arlen,rvalid,rready,rlast,rresp,outvalid,outready");
end
always @(posedge clk)if(!rst && (write_on || read_on))begin
 $fdisplay(axifd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d",
   tick,t,avo,aok,avo?a_out[31:0]:0,avo?a_out[39:32]:0,wvo,wok,wvo?w_out[143:128]:0,wvo?w_out[144]:0,
   bv,bready,bv?sim_resp:0,arvo,arok,arvo?aro[31:0]:0,arvo?aro[39:32]:0,rs_v,rs_ready,
   rs_v && rs%16==15,0,ov,ordy);
end
final begin $fclose(axifd);end
