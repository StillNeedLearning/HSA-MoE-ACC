// B serial mode. G4 may be low on every idle cycle. SW and G4 have different stall trains.
wire gnt = reading && (paired ? allow_read : !stalls ||
                       (scenario>=21 ? allow_read : (ticks%11!=4 && ticks%11!=5)));
// In case 12 hold back the last K word long enough to see global idle
// while the final transfer is still in the local slot.
integer tail_wait=0;
wire tail_block = !paired && scenario==12 && a_req && a_addr==319 && tail_wait<25;
always @(posedge clk) if (tail_block) tail_wait<=tail_wait+1;
wire sw_rdy = paired ? allow_sw : !tail_block && (!stalls ||
                    (scenario>=21 ? allow_sw : (ticks%13>=5 && ticks%37!=8)));
wire [7:0] ben, ben2;
wire [255:0] bad, bad2;
hsa_types_pkg::error_t err;
`ifdef WITH_ACT
// Step 6 uses the identical top and port wiring as joint implementation.
assign {act_we,act_row,act_idx,act_data,act_dup,act_off} =
       {joint.act_we,joint.act_row,joint.act_idx,joint.act_data,joint.act_dup,joint.act_off};
assign {asc_we,asc_row,asc_blk,asc_data} =
       {joint.act_swe,joint.act_srow,joint.act_sblk,joint.act_sdata};
`define HSA_Q_DUT joint.u_quant
hsa_quant_actram joint (
  .act_ren(ren),.act_ruse(r_use),.act_rgrp(r_grp),.act_rblk(r_blk),
  .act_rblk2(16'b0),.act_rhi(4'b0),.act_rdata(r_data),.act_rscale(r_scale),
`else
`define HSA_Q_DUT quant
hsa_types_pkg::tag_t unused_tag;
assign unused_tag='0;
hsa_quant #(.PROFILE(hsa_config_pkg::PROFILE_B), .HSA_SCAFFOLD(1'b0)) quant (
  .quant_perf(),
  .act_we, .act_row, .act_idx, .act_data, .act_dup, .act_off, .act_busy(),
  .act_swe(asc_we), .act_srow(asc_row), .act_sblk(asc_blk), .act_sdata(asc_data),
  .mxu_fwd_ready(), .mxu_fwd_valid(1'b0), .mxu_fwd_data(256'b0), .mxu_fwd_mask(8'b0),
  .mxu_fwd_row(8'b0), .mxu_fwd_blk(16'b0), .mxu_fwd_dst(32'b0),
  .mxu_fwd_first(1'b0), .mxu_fwd_last(1'b0), .mxu_fwd_tag(unused_tag),
  .vpu_fwd_ready(), .vpu_fwd_valid(1'b0), .vpu_fwd_data(256'b0), .vpu_fwd_mask(8'b0),
  .vpu_fwd_row(8'b0), .vpu_fwd_blk(16'b0), .vpu_fwd_dst(32'b0),
  .vpu_fwd_first(1'b0), .vpu_fwd_last(1'b0), .vpu_fwd_tag(unused_tag),
`endif
  .clk, .rst, .quant_cmd(cmd), .quant_start(start), .quant_rdy(rdy),
  .quant_done(done), .quant_err(err),
  .q_ren(t_ren), .q_raddr(t_raddr), .q_rdata(t_rdata), .q_rben(ben), .q_rbad(bad),
  .q2_ren(t_ren2), .q2_raddr(t_raddr2), .q2_rdata(t_rdata2), .q2_rben(ben2), .q2_rbad(bad2),
  .q3_ren(t_ren3), .q3_raddr(t_raddr3), .q3_rdata(t_rdata3), .quant_gnt(gnt),
  .sw_want(a_want), .sw_hold(), .sw_req(a_req), .sw_we(a_we),
  .sw_addr(a_addr), .sw_wdata(a_wdata), .sw_be(a_be), .sw_rdy, .sw_wr_idle(wr_idle));

wire held=`HSA_Q_DUT.g_base.held;
wire step=`HSA_Q_DUT.g_base.step;
wire peak_valid=`HSA_Q_DUT.g_base.u_quant.sq_iv;
wire fifo_full=(`HSA_Q_DUT.g_base.u_quant.xs_n == 1024);
`undef HSA_Q_DUT
integer hf;
initial begin
  hf=$fopen("handshakes.csv","w");
  if (!hf) $fatal(1,"Cannot open handshakes.csv");
  $fdisplay(hf,"case,ns,reading,gnt,held,step,sw_req,sw_rdy,accepted,wr_idle,src_mask,col_mask,row_en");
end
logic denied=0, blocked=0, outstanding=0;
wire [1088:0] group_payload={t_ren,t_raddr,t_ren2,t_raddr2,t_ren3,t_raddr3,ben,bad,ben2,bad2};
logic [1088:0] prev_group;
logic [67:0] prev_store;
always @(posedge clk) begin : monitor
  integer lane;
  if (rst) begin
    denied<=0; blocked<=0; outstanding<=0;
    if (reading || a_req || |act_we || asc_we || done) $fatal(1,"Side effect during reset");
  end else begin
    if (scenario!=0) begin
      $fdisplay(hf,"%0d,%0d,%b,%b,%b,%b,%b,%b,%b,%b,%h,%h,%b",
                scenario,$time,reading,gnt,held,step,a_req,sw_rdy,store,wr_idle,t_ren,t_ren2,t_ren3);
      if (err!==hsa_types_pkg::ERR_NONE) $fatal(1,"Unexpected error case %0d",scenario);
    end
    if (start) begin
      if (rdy!==1 || outstanding) $fatal(1,"start without ready");
      outstanding<=1;
    end
    if (outstanding && rdy) $fatal(1,"Ready before retirement");
    if (done) begin
      if (a_req) $fatal(1,"Completion with a local write pending");
      if (!outstanding) $fatal(1,"Unmatched done");
      outstanding<=0;
    end
    if (a_req && (!a_want || !a_we || a_be==0)) $fatal(1,"Invalid SW handshake");
    if (denied && group_payload!==prev_group) $fatal(1,"Changed ungranted TMEM request");
    if (blocked && (!a_req || !a_we || {a_addr,a_be,a_wdata}!==prev_store))
      $fatal(1,"Changed blocked SW write");
    denied<=reading && !gnt;
    blocked<=a_req && !sw_rdy;
    prev_group<=group_payload;
    prev_store<={a_addr,a_be,a_wdata};
    for (lane=0;lane<8;lane=lane+1) begin
      if (t_ren[lane] && t_raddr[lane]>=WORDS) $fatal(1,"TMEM source overflow");
      if (t_ren2[lane] && t_raddr2[lane]>=WORDS) $fatal(1,"TMEM column overflow");
    end
    if (t_ren3 && t_raddr3>=WORDS) $fatal(1,"TMEM row overflow");
  end
end

task automatic reject_cmd(input hsa_types_pkg::error_t expected);
  begin
    start=1;
    @(negedge clk); start=0;
    if (done!==1 || err!==expected || reading || a_req || |act_we || asc_we)
      $fatal(1,"Bad invalid-command response");
    @(negedge clk);
    if (done!==0 || rdy!==1 || err!==hsa_types_pkg::ERR_NONE) $fatal(1,"Bad recovery");
  end
endtask

// Compare all 16 output beats of the hand-computed block after each reset.
task automatic check_restart;
  integer beat;
  logic [63:0] expected;
  begin
    cmd='0; cmd.op=OP_QACT; cmd.w2=32'h00010001; cmd.w3=128;
    start=1; @(negedge clk); start=0; cmd='0;
    beat=0;
    while (done!==1) begin
      if (asc_we && !act_we) $fatal(1,"Orphan scale after restart");
      if (|act_we) begin
        expected = beat<4 || (beat>=8 && beat<12) ? {8{8'h7f}} :
                   beat<8 ? {8{8'h81}} : 64'b0;
        if (act_we!==8'hff || act_idx!==8*beat || act_row!==0 ||
            act_data!==expected || asc_we!==(beat==0) ||
            (beat==0 && {asc_row,asc_blk,asc_data}!=={24'b0,64'h000402003c010204}))
          $fatal(1,"Restart mismatch beat %0d",beat);
        beat=beat+1;
      end
      @(negedge clk);
    end
    if (beat!=16 || |act_we || asc_we || err!==hsa_types_pkg::ERR_NONE)
      $fatal(1,"Incomplete restart");
    repeat(4) @(negedge clk);
  end
endtask

// Exercise the real read pipeline, including cancellation before the last
// ACT write commits. Wait for the phase at negedge to avoid NBA races.
task automatic cancel_qact(input integer phase);
  begin
    cmd='0; cmd.op=OP_QACT; cmd.w2=(phase==1 ? 32'h00400001 : 32'h00010001);
    cmd.w3=(phase==1 ? 8192 : 128);
    start=1; @(negedge clk); start=0;
    case (phase)
      0: while (peak_valid!==1) @(negedge clk);
      1: while (fifo_full!==1) @(negedge clk);
      2: begin
        while (!(act_we===8'hff && act_idx==120)) @(negedge clk);
        @(negedge clk);
      end
    endcase
    rst=1; repeat(3) @(negedge clk); rst=0;
    repeat(80) begin
      @(negedge clk);
      if ({done,reading,a_req,act_we,asc_we,rdy}!==13'b1)
        $fatal(1,"Ghost event after QACT reset phase %0d",phase);
    end
    check_restart();
    $display("PASS QACT cancel phase %0d",phase);
  end
endtask

task automatic protocol_checks;
  begin
    scenario=0; stalls=0;
    if (otpu_fp::q8(32'h7fc00000)!==8'h00 || otpu_fp::q8(32'h7f800000)!==8'h7f ||
        otpu_fp::q8(32'hff800000)!==8'h81 || otpu_fp::q8(32'h3f000000)!==8'h00 ||
        otpu_fp::q8(32'hbfc00000)!==8'hfe || otpu_fp::q8(32'h00000001)!==8'h00)
      $fatal(1,"q8 special value or tie");
    $display("PASS q8 primitive");
    cancel_qact(0);
    cancel_qact(1);
    cancel_qact(2);
    cmd='0; cmd.op=OP_QACT; cmd.w2=32'h00010001; cmd.w3=128;
    cmd.w1=WORDS-127; reject_cmd(hsa_types_pkg::ERR_RANGE);
    cmd.w1=0; cmd.w2=32'h00010002; cmd.w3=32'hffff8000; reject_cmd(hsa_types_pkg::ERR_RANGE);
    cmd.w3=128; cmd.flags=2; cmd.w4=WORDS-127; reject_cmd(hsa_types_pkg::ERR_RANGE);
    cmd.flags=0; cmd.w2=32'h00027f01; reject_cmd(hsa_types_pkg::ERR_RANGE);
    cmd.flags=8; cmd.w2=32'h00010003; reject_cmd(hsa_types_pkg::ERR_RANGE);
    cmd.flags=8'h40; reject_cmd(hsa_types_pkg::ERR_CONFIG);
    cmd.op=OP_MM; reject_cmd(hsa_types_pkg::ERR_CONFIG);
    cmd.op=OP_QST; cmd.flags=1; cmd.w4=32'h00010001; cmd.w3=7; cmd.w7=1;
    reject_cmd(hsa_types_pkg::ERR_RANGE);
    cmd.w3=20000; cmd.w7=0; reject_cmd(hsa_types_pkg::ERR_RANGE);
    cmd.w7=1; cmd.flags=2; reject_cmd(hsa_types_pkg::ERR_CONFIG);
    cmd.flags=1; cmd.w2h=1; reject_cmd(hsa_types_pkg::ERR_RANGE);
    $display("PASS command guards");
    // Cancel during reads, then again with a locally queued SW write.
    cmd='0; cmd.op=OP_QACT; cmd.w2=32'h00010001; cmd.w3=128;
    start=1; @(negedge clk); start=0;
    wait(reading); @(negedge clk); rst=1;
    repeat(3) @(negedge clk); rst=0;
    cmd='0; cmd.op=OP_QST; cmd.flags=1; cmd.w2=1024; cmd.w3=20000;
    cmd.w4=32'h00010001; cmd.w5=128; cmd.w6=128; cmd.w7=1;
    start=1; @(negedge clk); start=0;
    wait(a_req); @(negedge clk); rst=1;
    repeat(3) @(negedge clk); rst=0;
    // Also cancel during drain after the final write has left the QUANT slot.
    start=1; @(negedge clk); start=0;
    do @(posedge clk); while (!(store && a_addr==287));
    @(negedge clk);
    if (wr_idle || done) $fatal(1,"Expected outstanding external write");
    rst=1; repeat(3) @(negedge clk); rst=0;
    repeat(80) begin
      @(negedge clk);
      if (done || reading || a_req || |act_we || asc_we || rdy!==1)
        $fatal(1,"Ghost event after reset");
    end
    check_restart();
    $display("PASS reset and relaunch");
    $fclose(hf);
  end
endtask
