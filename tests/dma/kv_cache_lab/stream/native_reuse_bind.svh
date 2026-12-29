// Test only. Observe both native B requests and the per-channel writes.
// Reject the published state even if a transaction fails after every packed
// row has already reached the adapter.
integer issued_merge,depth_peak,reserve_peak,shortage,b_stall,final_write;
reg hold_cmd;
reg [31:0] last_addr,last_mask;
reg [1023:0] last_payload;
reg last_we;
wire revoke=(damage==2 && recycle && issued_merge==512) || (damage==4 && recycle);
wire bad_keep=damage==3 && recycle && forwarded==37;
`ifdef NATIVE_COMPUTE
// Native writes may be confirmed before the MXU finishes its epilogue.
// The owner keeps the WC image private until BOTH operations finish.
reg captured_commit=0;
always @(posedge clk)begin
  if(rst || start_merge)captured_commit<=0;
  else if(merged)captured_commit<=1;
end
wire merge_complete=merged || captured_commit;
`else
wire captured_commit=0;
wire merge_complete=merged;
`endif
native_reuse #(.DEPTH(DEPTH)) controller(
`ifdef NATIVE_COMPUTE
 .read_offer(mx_req),.read_available(read_available),
`endif
 .clk(clk),.rst(rst),.arm(start_merge),.exclusive(!revoke),.error(wc_error),
 .base_word(32'b0),.slot(tok),.active(scan_active),.commit(merged),.failed(scan_error),
 .request(recycle_req),.write_cmd(recycle_write),.address(recycle_addr),
 .word_mask(recycle_mask),.data(recycle_data),.ready(brdy),.rvalid(brvalid && recycle),.rdata(brdata),
 .wr_idle(wr_idle),.rd_idle(rd_idle),.lookup(lookup),.index(wrd_index),.old_word(wrd_old),
 .lookup_ready(ir),.merge_valid(ov && recycle),.merge_word(odata),
 .mask_ok(omask==local_mask && !bad_keep));
always @(posedge clk)if(!rst)begin : trace_reuse
  integer q0,q1,reserve;
  if(scan_error)begin
    if(merged || !dirty || wc_idle || finish)$fatal(1,"published after abort");
    if(damage==2 && issued_merge==512)$fatal(1,"EXPECTED_REVOKE_AFTER_ALL_512");
    if(damage==3 && forwarded==38)$fatal(1,"EXPECTED_BAD_MASK_37");
    if(damage==4 && issued_merge==0 && !offered && !write_v)$fatal(1,"EXPECTED_UNAUTHORIZED");
    $fatal(1,"reuse fault t=%0d issued=%0d returned=%0d written=%0d",t,offered,returned,issued_merge);
  end
  if(start_merge)begin
    issued_merge<=0;depth_peak<=0;reserve_peak<=0;shortage<=0;b_stall<=0;final_write<=0;hold_cmd<=0;
    if(!dirty || !wc || !wr_idle || !rd_idle || scan_active || !reading)$fatal(1,"ineligible arm");
  end else if(recycle)begin
    if((!scan_active && !captured_commit) || lookup!==relevant || (lookup && (wrd_index!==plain_word || wrd_old!==plain_old)))
      $fatal(1,"lane or ownership");
    if(hold_cmd && !revoke && (!b_req || last_we!==b_we || last_addr!==b_addr ||
       (b_we && (last_payload!==b_wdata || last_mask!==b_wmask))))$fatal(1,"stalled B changed");
    hold_cmd<=b_req && !brdy;
    last_we<=b_we;last_addr<=b_addr;last_payload<=b_wdata;last_mask<=b_wmask;
    if(b_req && !brdy)b_stall<=b_stall+1;
    q0=forwarded-issued_merge;
    reserve=(offered+1-tok[7])/2-issued_merge;
    if(q0<0 || reserve<q0 || reserve>DEPTH || controller.reserved-controller.popped!=reserve ||
       controller.pushed-controller.popped!=q0)$fatal(1,"reservation accounting");
    if(q0>depth_peak)depth_peak<=q0;
    if(reserve>reserve_peak)reserve_peak<=reserve;
`ifdef NATIVE_COMPUTE
    if(!b_req && offered<1024 && !read_available && !revoke)begin
`else
    if(!b_req && offered<1024 && !revoke)begin
`endif
       if(reserve!=DEPTH || q0!=0)$fatal(1,"unexplained read pause");
       shortage<=shortage+1;
    end
    if(b_req && brdy)begin
      if(!b_we)begin
        if(b_addr!==offered*32 || offered>=1024)$fatal(1,"read sequence");
      end else begin
        q1=4*issued_merge+slot/64;
        if(q0==0 || issued_merge>=512 || b_addr!==(issued_merge*64+tok[7]*32) ||
           b_wmask!==(tok[6] ? 32'hffff0000 : 32'h0000ffff) ||
           b_wdata[tok[6]*512+:512]!==wanted[q1])$fatal(1,"wrong original 64B beat");
        issued_merge<=issued_merge+1;
        final_write<=tick;
      end
    end
    if(merged && (!wr_idle || !rd_idle || offered!=1024 || returned!=1024 || write_v!=512 ||
       forwarded!=512 || issued_merge!=512 || wc_idle || !dirty))$fatal(1,"early publication");
  end
end
