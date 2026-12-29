// PC14 synthetic operands. Move the destination below the B profile's 32K limit.
`timescale 1ns/1ps
module tb_pc14;
`ifdef HSA_TEST
  import hsa_types_pkg::*;
`else
  import otpu_pkg::*;
`endif
  localparam int DST = 20480;
  bit clk, start;
  bit rst = 1, gnt = 1;
  always #5 clk = ~clk;
  cmd_t cmd;
  wire rdy, done, ren;
  wire [7:0] ae, be, we;
  wire [7:0][31:0] aa, ba, wa, wd;
  logic [7:0][31:0] ad, bd;
  int reads, writes, stalls, completions, mid_stalls;
  int cycles, accepted, first_read, first_write;
  bit replay_a, replay_b;
  int replays;
  wire lose_a = ren && |ae && reads == 64;
  wire lose_b = ren && |be && reads == 144;
`ifdef HSA_TEST
  wire [3:0] err;
  wire perf_t perf;
  int busy_edges, simultaneous, peak;
  wire [2:0] occupancy = dut.g_base.u_vpu.g_wbuf.wn;
  bit invalid;
  hsa_vpu #(
`ifdef HSA_ROUTING
    .ENABLE_ARGMAX(1), .ENABLE_RMAX(1),
`endif
    .PROFILE(hsa_config_pkg::PROFILE_B), .HSA_SCAFFOLD(0)) dut (
    .clk, .rst, .vpu_start(start), .vpu_cmd(cmd), .vpu_rdy(rdy),
    .vpu_done(done), .vpu_err(err), .vpu_perf(perf), .vpu_gnt(gnt), .v_ren(ren), .v_rhold(lose_a || lose_b),
    .va_ren(ae), .va_raddr(aa), .va_rdata(ad),
    .vb_ren(be), .vb_raddr(ba), .vb_rdata(bd),
    .v_wen(we), .v_waddr(wa), .v_wdata(wd),
    .ss_req(1'b0), .ss_pe(1'b0), .ss_in_v(1'b0), .vpu_fwd_ready(1'b0)
  );
  bit pending;
  always @(posedge clk) if (!rst) begin
    if (pending) busy_edges++;
    if (occupancy > peak) peak = occupancy;
    if (occupancy > 4) $fatal(1,"WBUF overflow");
    if (dut.g_base.u_vpu.g_wbuf.push && dut.g_base.u_vpu.g_wbuf.pop) simultaneous++;
    if (pending && rdy !== 0) $fatal(1,"second command allowed");
    if (err !== ((invalid && done) ? ERR_CONFIG : ERR_NONE)) $fatal(1,"error timing");
    if (invalid && (|ae || |be || |we)) $fatal(1,"rejected command accessed TMEM");
    if (start && rdy) pending <= 1;
    if (done) pending <= 0;
  end
`else
  otpu_vpu #(.LANES(8), .CL(2), .WBUF(1), .OUTER(0), .HAS_SE(0)) dut (
    .clk, .rst, .start, .cmd, .rdy, .done, .gnt, .ren,
    .fol(1'b0), .fol_top(32'b0), .fol_done(1'b0), .rhold(lose_a || lose_b),
    .ss_req(1'b0), .ss_pe(1'b0), .ss_in_v(1'b0),
    .ta_en(ae), .ta_addr(aa), .ta_data(ad),
    .tb_en(be), .tb_addr(ba), .tb_data(bd),
    .tw_en(we), .tw_addr(wa), .tw_data(wd)
  );

`endif
  // Hold the head while the pipeline still produces data, then hold the last group.
  always @(negedge clk) begin
    gnt = !(writes == 2040 && |we && stalls < 50);
    if (writes == 256 && |we && mid_stalls < 50) gnt = 0;
  end

  always @(posedge clk) if (!rst) begin
    cycles++;
    if (start && rdy) accepted = cycles;
    if (mid_stalls > 0 && mid_stalls < 50 && we !== 8'hff) $fatal(1,"head withdrawn");
    if (stalls > 0 && stalls < 50 && we !== 8'hff) $fatal(1,"tail withdrawn");
    // TMEM retains the successful side, returning the lost side one clock late.
    replay_a <= lose_a;
    replay_b <= lose_b;
    if (replay_a || replay_b) begin
      if (ren !== 0) $fatal(1,"advanced during replay");
      replays++;
      for (int i=0; i<8; i++) begin
        if (replay_a) ad[i] <= 32'h3fc00000 + reads-8+i;
        if (replay_b) bd[i] <= i[0] ? 32'hc0000000 : 32'h40000000;
      end
    end
    if (ren && (|ae || |be)) begin
      if (reads == 0) first_read = cycles-accepted;
      if (ae !== 8'hff || be !== 8'hff) $fatal(1,"read mask");
      for (int i=0; i<8; i++) begin
        if (aa[i] !== 24580+reads+i || ba[i] !== 28676+reads+i)
          $fatal(1,"read address at %d",reads+i);
        // Alternating signs, unique mantissas. Multiplication by -2 is exact.
        ad[i] <= 32'h3fc00000 + reads+i;
        bd[i] <= i[0] ? 32'hc0000000 : 32'h40000000;
        if (lose_a) ad[i] <= 'x;
        if (lose_b) bd[i] <= 'x;
      end
      reads += 8;
    end
    if (|we) begin
      if (writes == 0) first_write = cycles-accepted;
      if (we !== 8'hff) $fatal(1,"write mask");
      for (int i=0; i<8; i++) begin
        if (wa[i] !== DST+writes+i ||
            wd[i] !== (i[0] ? 32'hc0400000 : 32'h40400000)+writes+i)
          $fatal(1,"write col=%d addr=%d data=%h",writes+i,wa[i],wd[i]);
      end
      if (gnt) writes += 8;
      else if (writes == 256) mid_stalls++;
      else stalls++;
    end
    if (done) begin
      if (writes != 2048) $fatal(1,"early done");
      if (completions == 0)
        $display("PC14 latency read=%0d write=%0d done=%0d replays=%0d denied=%0d",
                 first_read, first_write, cycles-accepted, replays, mid_stalls+stalls);
      completions++;
    end
  end

  initial begin
    cmd = '0;
    cmd.op = 48;
    cmd.w1 = DST;
    cmd.w2 = 24580;
    cmd.w3 = 28676;
    cmd.w4 = 134217729;
    cmd.w5 = 402655232;
    cmd.w6 = 202752;
    repeat (8) @(negedge clk);
    rst = 0;
    @(negedge clk);
    while (!rdy) @(negedge clk);
    start = 1;
    @(negedge clk);
    start = 0;
    wait (completions == 1);
    repeat (16) @(negedge clk);
    if (reads != 2048 || writes != 2048 || stalls != 50 || completions != 1)
      $fatal(1,"counts %d %d %d %d",reads,writes,stalls,completions);
    if (rdy !== 1) $fatal(1,"not ready after retirement");
    if (replays != 2 || mid_stalls != 50) $fatal(1,"missing replay or stall");
`ifdef HSA_TEST
    if (peak < 3 || simultaneous == 0) $fatal(1,"WBUF coverage");
    if (perf.valid !== 1 || perf.busy_cycles !== 64'(busy_edges) ||
        perf.stall_cycles !== 102 || perf.commits !== 1) $fatal(1,"performance counters");
    $display("WBUF peak=%d simultaneous=%d busy=%d stalls=%d",peak,simultaneous,busy_edges,perf.stall_cycles);
`ifndef HSA_ROUTING
    invalid = 1;
    cmd.w6[23:16] = hsa_isa_pkg::V_ARGMAX;
    start = 1;
    @(negedge clk);
    start = 0;
    wait (completions == 2);
    repeat (8) @(negedge clk);
    if (completions != 2 || rdy !== 1) $fatal(1,"reject retirement");
    if (perf.commits !== 1 || perf.busy_cycles !== 64'(busy_edges)) $fatal(1,"reject accounting");
    $display("PASS HSA B paired replay and disabled ARGMAX rejection");
`endif
`endif
    $display("PASS PC14 2048 products, 50 blocked cycles, one done");
    $finish;
  end
  initial #10000 $fatal(1,"timeout");
endmodule
