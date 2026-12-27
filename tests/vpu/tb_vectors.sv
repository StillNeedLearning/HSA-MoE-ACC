// File-driven, single-command VOP scoreboard. Golden words come from golden.py.
`timescale 1ns/1ps
module tb_vectors;
  bit clk, start, rst = 1;
  always #5 clk = ~clk;
  wire rdy, done, ren;
  wire [7:0] ae, be, we;
  wire [7:0][31:0] aa, ba, wa, wd;
  logic [7:0][31:0] ad, bd;
  logic [31:0] a[0:8191], b[0:2047], gold[0:2047];
  bit seen[0:2047];
  int fd, total, id, na, nb, ny, written, idx;
  bit active;
  bit grant = 1;
`ifdef HSA_TEST
  hsa_types_pkg::cmd_t cmd;
  wire [3:0] err;
  hsa_vpu #(.PROFILE(hsa_config_pkg::PROFILE_B), .HSA_SCAFFOLD(0),
`ifdef HSA_ROUTING
    .ENABLE_ARGMAX(1),
`endif
`ifdef HSA_CL1
    .LONG_LANES(1)
`else
    .LONG_LANES(2)
`endif
  ) dut (
    .clk, .rst, .vpu_start(start), .vpu_cmd(cmd), .vpu_rdy(rdy),
    .vpu_done(done), .vpu_err(err), .vpu_gnt(grant), .v_ren(ren), .v_rhold(1'b0),
    .va_ren(ae), .va_raddr(aa), .va_rdata(ad),
    .vb_ren(be), .vb_raddr(ba), .vb_rdata(bd),
    .v_wen(we), .v_waddr(wa), .v_wdata(wd),
    .ss_req(1'b0), .ss_pe(1'b0), .ss_in_v(1'b0), .vpu_fwd_ready(1'b0)
  );
  int roots;
  wire sum_cmd = cmd.w6[23:16] == hsa_isa_pkg::V_RSUM ||
                 cmd.w6[23:16] == hsa_isa_pkg::V_RSSQ;
  // Validate each completed sum before WBUF, independently of writeback.
  always @(posedge clk) begin
    if (rst || (start && rdy)) roots = 0;
    else if (sum_cmd) begin
      if (dut.g_base.u_vpu.en_b && dut.g_base.u_vpu.red_act_b &&
          dut.g_base.u_vpu.is_sum_b && dut.g_base.u_vpu.root_v) begin
        if (roots >= ny || dut.g_base.u_vpu.root !== gold[roots])
          $fatal(1,"reduction root case %d row %d",id,roots);
        roots++;
      end
      if (done && roots != ny) $fatal(1,"missing roots case %d",id);
    end
  end
  always @(posedge clk) if (!rst && err !== 0) $fatal(1,"unexpected VPU error");
`else
  otpu_pkg::cmd_t cmd;
  otpu_vpu #(.LANES(8), .WBUF(1), .OUTER(0)) dut (
    .clk, .rst, .start, .cmd, .rdy, .done, .gnt(1'b1), .ren,
    .fol(1'b0), .fol_top(32'b0), .fol_done(1'b0), .rhold(1'b0),
    .ss_req(1'b0), .ss_pe(1'b0), .ss_in_v(1'b0),
    .ta_en(ae), .ta_addr(aa), .ta_data(ad),
    .tb_en(be), .tb_addr(ba), .tb_data(bd),
    .tw_en(we), .tw_addr(wa), .tw_data(wd)
  );
`endif

`ifdef HSA_STRESS
  import hsa_isa_pkg::*;
  int rr, rc, resets;
  wire [7:0] func = cmd.w6[23:16];
  wire [1:0] mode = cmd.w6[25:24];
  wire [15:0] cols = cmd.w4[31:16];
  wire broadcast_case = cmd.w4[15:0] == 3;
  wire reads_any = !(func == V_FILL && mode == B_SCALAR);
`ifdef HSA_CL1
  localparam int CL = 1;
`else
  localparam int CL = 2;
`endif
  // Reconstruct each group from the ISA shape, without consulting the DUT cursor.
  task automatic check_group(input bit wr);
    int row, col, step, baddr;
    logic [7:0] mask, expected_b;
    row = wr ? written / cols : rr;
    col = wr ? written % cols : rc;
    step = func == V_EXP2SUB ? CL : 8;
    if (step > cols-col) step = cols-col;
    mask = (1 << step) - 1;
    expected_b = mode == B_SCALAR ? 0 : mode == B_ROW ? 1 : mask;
    if (row >= 3) $fatal(1,"extra group case %d",id);
    if (wr) begin
      if (we !== mask) $fatal(1,"write mask case %d",id);
    end else if (ae !== (func == V_FILL ? 8'h00 : mask) || be !== expected_b)
      $fatal(1,"read masks case %d A=%h B=%h",id,ae,be);
    for (int l=0; l<step; l++) begin
      if (wr) begin
        if (wa[l] !== 20480+written+l) $fatal(1,"write order case %d",id);
      end else begin
        if (ae[l] && aa[l] !== row*cmd.w5[31:16]+col+l) $fatal(1,"A case %d",id);
        baddr = 4096 + (mode == B_COL ? 0 : row*cmd.w6[15:0]) +
                       (mode == B_ROW ? 0 : col+l);
        if (be[l] && ba[l] !== baddr) $fatal(1,"B case %d",id);
      end
    end
    if (!wr) begin
      rc += step;
      if (rc == cols) begin rr++; rc = 0; end
    end
  endtask
`endif
  always @(posedge clk) if (rst) begin
    active = 0;
  end else begin
`ifdef HSA_STRESS
    if (start && rdy) begin rr = 0; rc = 0; end
    if (broadcast_case) begin
      if (ren && (|ae || |be)) check_group(0);
      if (grant && |we) check_group(1);
      if (done && reads_any && (rr != 3 || rc != 0)) $fatal(1,"short reads case %d",id);
    end
    if (active && rdy !== 0) $fatal(1,"ready before retirement");
    if (cmd.w6[25:24] == 3 && be !== 0) $fatal(1,"scalar read B");
    if (!active && (|ae || |be)) $fatal(1,"stray read");
`endif
    if (start && rdy) active = 1;
    if (|we && cmd.w6[23:16] == 20 &&
        (we !== 8'h03 || wa[0] !== 20480+written || wa[1] !== 20481+written))
      $fatal(1,"ARGMAX pair case %d word %d",id,written);
    if (!active && (|we || done)) $fatal(1,"stray output");
    for (int l=0; l<8; l++) begin
      if (ren && ae[l]) begin
        if (aa[l] >= na) $fatal(1,"A address %d",aa[l]);
        ad[l] <= a[aa[l]];
      end
      if (ren && be[l]) begin
        if (ba[l] < 4096 || ba[l] >= 4096+nb || cmd.w6[23:16]==18)
          $fatal(1,"B address %d",ba[l]);
        bd[l] <= b[ba[l]-4096];
      end
      if (grant && we[l]) begin
        idx = wa[l]-20480;
        if ($isunknown(wa[l]) || idx<0 || idx>=ny || seen[idx])
          $fatal(1,"invalid or duplicate write %h",wa[l]);
        if (wd[l] !== gold[idx])
          $fatal(1,"case %d func %d word %d got %h expected %h",id,cmd.w6[23:16],idx,wd[l],gold[idx]);
        seen[idx] = 1;
        written++;
      end
    end
    if (done) begin
      if (written != ny) $fatal(1,"incomplete writeback");
      active = 0;
    end
  end

  function automatic logic [31:0] read_word();
    logic [31:0] word_in;
    if ($fscanf(fd,"%h",word_in)!=1) $fatal(1,"short vector");
    return word_in;
  endfunction
`ifdef HSA_STRESS
  // Three ADD interruptions and one live RSSQ feedback interruption.
  task automatic abort_op(input int phase);
    if (phase == 3) for (int i=0; i<na; i++) a[i] = 32'h40000000;
    while (rdy !== 1) @(negedge clk);
    start = 1;
    @(negedge clk);
    start = 0;
    if (phase == 1) begin
      while (!(ren && |ae)) @(negedge clk);
      @(negedge clk);
    end
    if (phase == 2) begin
      while (written < 8) @(negedge clk);
      grant = 0;
      while (!(|we)) @(negedge clk);
      repeat (4) @(negedge clk);
      if (written != 8 || !active || we !== 8'hff) $fatal(1,"missing blocked write");
    end
    if (phase == 3) begin
      while ((dut.g_base.u_vpu.en_b && dut.g_base.u_vpu.m0.v &&
              dut.g_base.u_vpu.m0.sq && !dut.g_base.u_vpu.m0.first &&
              dut.g_base.u_vpu.m0.col == 64) !== 1) @(negedge clk);
      if (dut.g_base.u_vpu.rfb[0] !== 32'h40800000 || written || !active)
        $fatal(1,"RSSQ feedback not live");
      @(negedge clk);
      for (int i=0; i<na; i++) a[i] = 32'h3f800000;
    end
    rst = 1;
    @(negedge clk);
    if (done !== 0 || we !== 0 || ae !== 0 || be !== 0) $fatal(1,"reset outputs");
    rst = 0;
    grant = 1;
    written = 0;
    for (int i=0; i<ny; i++) seen[i] = 0;
    repeat (3) @(negedge clk);
    resets++;
    $display("reset phase %d OK",phase);
  endtask
`endif
  initial begin
    fd = $fopen("vectors.txt","r");
    if (!fd || $fscanf(fd,"%d",total)!=1 || total<=0) $fatal(1,"vector header");
    cmd = '0;
    cmd.op = 48;
    repeat(8) @(negedge clk);
    rst = 0;
    for (id=1; id<=total; id++) begin
      cmd.w1 = read_word();
      cmd.w2 = read_word();
      cmd.w3 = read_word();
      cmd.w4 = read_word();
      cmd.w5 = read_word();
      cmd.w6 = read_word();
      cmd.w7 = read_word();
      if ($fscanf(fd,"%d %d %d",na,nb,ny)!=3) $fatal(1,"size");
      if (na>8192 || nb>2048 || ny>2048 || ny<1) $fatal(1,"size bounds");
      for (int i=0; i<na; i++) a[i] = read_word();
      for (int i=0; i<nb; i++) b[i] = read_word();
      for (int i=0; i<ny; i++) begin
        gold[i] = read_word();
        seen[i] = 0;
      end
      written = 0;
`ifdef HSA_STRESS
      if (id == 1) begin
        @(negedge clk);
        for (int phase=0; phase<3; phase++) abort_op(phase);
      end else if (cmd.w6[23:16] == V_RSSQ && cmd.w4[31:16] == 2048) abort_op(3);
      else if (rdy !== 1) $fatal(1,"not ready following done");
`else
      @(negedge clk);
`endif
      while (rdy !== 1) @(negedge clk);
      start = 1;
      @(negedge clk);
      start = 0;
      while (active) @(negedge clk);
      $display("case %d func %d cols %d words %d",id,cmd.w6[23:16],cmd.w4[31:16],written);
    end
    repeat(8) @(negedge clk);
    $fclose(fd);
`ifdef HSA_STRESS
    if (total != 269 || resets != 4) $fatal(1,"incomplete suite");
    $display("PASS STRESS %d commands, 4 resets",total);
`else
`ifdef HSA_TEST
`ifndef HSA_ROUTING
    if (total != 50) $fatal(1,"incomplete base suite");
`else
    if (total != 12) $fatal(1,"incomplete routing suite");
`endif
`else
    if (total != 12) $fatal(1,"incomplete upstream suite");
`endif
    $display("PASS VECTORS %d",total);
`endif
    $finish;
  end
  initial #500000 $fatal(1,"timeout case %d",id);
endmodule
