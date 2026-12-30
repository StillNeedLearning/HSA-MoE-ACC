// Exercise the public command boundary, not just the combinational predicates.
`timescale 1ns/1ps
module tb_checks;
  import hsa_types_pkg::*;
  bit clk, rst=1, start, waiting;
  always #5 clk = ~clk;
  cmd_t cmd;
  wire ready, done, ren;
  wire [3:0] err;
  wire perf_t perf;
  wire [7:0] ae, be, we;
  wire [7:0][31:0] aa, ba, wa;
  int fd, count, id, status, n, words, good, rejected, completions, busy_edges;
  int addresses[0:2047];
  hsa_vpu #(.PROFILE(hsa_config_pkg::PROFILE_B), .HSA_SCAFFOLD(0), .ENABLE_ARGMAX(1)) dut (
    .clk, .rst, .vpu_start(start), .vpu_cmd(cmd), .vpu_rdy(ready),
    .vpu_done(done), .vpu_err(err), .vpu_perf(perf), .vpu_gnt(1'b1), .v_ren(ren), .v_rhold(1'b0),
    .va_ren(ae), .va_raddr(aa), .va_rdata({8{32'h3f800000}}),
    .vb_ren(be), .vb_raddr(ba), .vb_rdata({8{32'h3f800000}}),
    .v_wen(we), .v_waddr(wa), .ss_req(1'b0), .ss_pe(1'b0),
    .ss_in_v(1'b0), .vpu_fwd_ready(1'b0)
  );
  always @(posedge clk) if (!rst) begin
    if (waiting) begin
      busy_edges++;
      if (ready !== 0) $fatal(1,"busy ready");
    end
    if (start && ready) waiting = 1;
    if (!done && err !== ERR_NONE) $fatal(1,"err outside done");
    if ((!waiting || !n) && {ae,be,we} !== 0) $fatal(1,"case %d unexpected access",id);
    for (int i=0;i<8;i++) begin
      if ((ae[i] && aa[i]>=32768) || (be[i] && ba[i]>=32768)) $fatal(1,"read bounds");
      if (we[i]) begin
        if (words>=n || wa[i] !== addresses[words]) $fatal(1,"case %d wrong write %d",id,words);
        words++;
      end
    end
    if (done) begin
      if (!waiting || err !== status[3:0] || words!=n)
        $fatal(1,"case %d err=%d expected=%d writes=%d expected=%d",id,err,status,words,n);
      if (status==0) good++; else rejected++;
      completions++;
      waiting = 0;
    end
  end
  initial begin
    fd=$fopen("checks.txt","r");
    if (!fd || $fscanf(fd,"%d",count)!=1 || count!=425) $fatal(1,"bad case file");
    repeat(8) @(negedge clk);
    rst=0;
    @(negedge clk);
    if (perf !== '0) $fatal(1,"reset counters");
    for (id=1;id<=count;id++) begin
      if ($fscanf(fd,"%h %d %d",cmd,status,n)!=3 || n>2048) $fatal(1,"case header");
      for (int i=0;i<n;i++) if ($fscanf(fd,"%d",addresses[i])!=1) $fatal(1,"trace");
      words=0;
      while (ready!==1) @(negedge clk);
      start=1;
      @(negedge clk);
      start=0;
      cmd='x; // a sender may change every bit immediately after acceptance
      while (waiting) @(negedge clk);
      if (completions!=id || perf.commits!==64'(good) || perf.valid!==1 ||
          perf.stall_cycles!==0 || perf.busy_cycles!==64'(busy_edges)) $fatal(1,"counters case %d",id);
    end
    $fclose(fd);
    repeat(8) @(negedge clk);
    rst=1;
    @(negedge clk);
    if (perf !== '0) $fatal(1,"stale performance data");
    $display("PASS CHECKS valid=%0d rejected=%0d",good,rejected);
    $finish;
  end
  initial #2000000 $fatal(1,"timeout id=%d",id);
endmodule
