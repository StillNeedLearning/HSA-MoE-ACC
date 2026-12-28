// Actual OpenTPU instruction fetch, scoreboard and synchronous TMEM with HSA VPU.
`timescale 1ns/1ps
module tb_integration;
  import otpu_pkg::*;
  bit clk, im_we, init, rst=1, seq_rst=1;
  always #5 clk = ~clk;
  logic [31:0] row;
  logic [1023:0] program_row;
  wire [31:0] regs [8];
  for (genvar k=0;k<8;k++) assign regs[k]=0;
  wire cmd_t commands [NUNITS];
  wire [NUNITS-1:0] launch;
  wire ready, done, halted, error, ren;
  wire [3:0] err;
  wire [31:0] icount;
  wire [1:0][7:0] re, rben;
  wire [1:0][7:0][31:0] ra, rd, rbad;
  wire [7:0] we;
  wire [7:0][31:0] wa, wd;
  logic [7:0][31:0] seed;
  wire [7:0] mask = init ? 8'hff : we;
  wire [7:0][31:0] seed_addr;
  for (genvar j=0;j<8;j++) assign seed_addr[j]=j;
  wire [1:0][7:0] reads = ren ? re : '0;
  otpu_seq #(.D(128), .WIN(16), .IMEM_WORDS(1024), .TMEM_WORDS(32768)) seq (
    .clk, .rst(seq_rst), .ucmd(commands), .ustart(launch),
    .urdy({1'b0,ready,3'b0}), .udone({1'b0,done,3'b0}),
    .halted, .error, .icount, .rinit(regs), .rl_v(1'b0), .rl_val(32'b0),
    .im_we, .im_row(row), .im_data(program_row), .sc_we(1'b0), .sc_row(32'b0),
    .sc_data('0), .ic_inv(1'b0), .ic_base(32'b0), .ic_n(32'b0),
    .ic_gnt(1'b0), .ic_rv(1'b0)
  );
  wire hold_read;
`ifdef TM_CONFLICT
  // Move the priority reader to the selected side of the dual-port RAM.
  // TMEM itself records the lost request and replays it.
`ifdef LOSE_B
  localparam int TARGET=1;
  localparam logic [2:0] SIDES=3'b101;
`else
  localparam int TARGET=0;
  localparam logic [2:0] SIDES=3'b100;
`endif
  bit injected;
  int losses;
  wire contend = !injected && ren && |re[0] && |re[1];
  wire [2:0] lost;
  wire [2:0][7:0][31:0] data_ports;
  wire [2:0][7:0] requests = {reads,{8{contend}}};
  wire [7:0][31:0] rival_addr;
  for (genvar k=0;k<8;k++) assign rival_addr[k]=ra[TARGET][k]+32;
  assign rd=data_ports[2:1];
  assign hold_read=|lost[2:1];
  always @(posedge clk) if (!seq_rst) begin
    if (contend) injected <= 1;
    if (lost[1+TARGET]) losses++;
    if (lost[2-TARGET]) $fatal(1,"unexpected loss on paired side");
  end
  otpu_tmem #(.WORDS(32768), .LANES(8), .NRP(3), .NWP(1), .IMPL(3),
    .NSB(2), .SBP(3), .RPL(1), .TDP(1), .SIDE(SIDES), .TOPP(0),
    .PRANK({3'd2,3'd1,3'd0}), .GRP({3'd2,3'd2,3'd0})) mem (
    .clk, .clk_f(clk), .rst, .r_en(requests), .r_req(requests),
    .r_addr({ra,rival_addr}), .r_ben('0), .r_bad('0), .r_data(data_ports),
    .lost(lost), .w_en(mask), .w_req(mask), .w_gnt(1'b1),
    .w_addr(init ? seed_addr : wa), .w_data(init ? seed : wd), .dump(1'b0)
  );
`else
  assign hold_read=0;
  otpu_tmem #(.WORDS(32768), .LANES(8), .NRP(2), .NWP(1), .IMPL(0)) mem (
    .clk, .clk_f(clk), .rst, .r_en(reads), .r_req(reads), .r_addr(ra),
    .r_ben(rben), .r_bad(rbad), .r_data(rd), .w_en(mask), .w_req(mask),
    .w_gnt(1'b1), .w_addr(init ? seed_addr : wa), .w_data(init ? seed : wd),
    .dump(1'b0)
  );
`endif
`ifdef HSA_CL1
  localparam int CL=1;
`else
  localparam int CL=2;
`endif
  hsa_vpu #(.PROFILE(hsa_config_pkg::PROFILE_B), .HSA_SCAFFOLD(0),
            .ENABLE_ARGMAX(1), .LONG_LANES(CL)) dut (
    .clk, .rst, .vpu_start(launch[U_VPU]), .vpu_cmd(commands[U_VPU]),
    .vpu_rdy(ready), .vpu_done(done), .vpu_err(err), .vpu_gnt(1'b1),
    .v_ren(ren), .v_rhold(hold_read),
    .va_ren(re[0]), .va_raddr(ra[0]), .va_rdata(rd[0]), .va_rben(rben[0]), .va_rbad(rbad[0]),
    .vb_ren(re[1]), .vb_raddr(ra[1]), .vb_rdata(rd[1]), .vb_rben(rben[1]), .vb_rbad(rbad[1]),
    .v_wen(we), .v_waddr(wa), .v_wdata(wd), .ss_req(1'b0), .ss_pe(1'b0),
    .ss_in_v(1'b0), .vpu_fwd_ready(1'b0)
  );

  function automatic logic [255:0] vop(input logic [7:0] fn, input int dst, src, rhs, n, base);
    return {base,8'b0,fn,16'd8,32'h00080008,n[15:0],16'd1,rhs,src,dst,32'h30};
  endfunction
  int issued, retired, writes, cycles;
  logic [31:0] expected [0:23];
  bit [23:0] seen;
  always @(posedge clk) if (!seq_rst) begin
    cycles++;
    if (error !== 0 || err !== 0) $fatal(1,"SEQ or VPU error");
    if (launch[U_VPU]) begin
      if (!ready || issued!=retired) $fatal(1,"overlap");
      issued++;
    end
    for (int i=0;i<8;i++) if (we[i]) begin
      if (wa[i]<8 || wa[i]>31 || seen[wa[i]-8] || wd[i]!==expected[wa[i]-8])
        $fatal(1,"write %d data %h expected %h",wa[i],wd[i],expected[wa[i]-8]);
      seen[wa[i]-8]=1;
      writes++;
    end
    if (done) begin
      retired++;
      if (retired>issued) $fatal(1,"extra done");
    end
  end
  initial begin
    // Input [1,1,2,1,1,1,1,2]. EXP2 -> [2,2,4,...], MUL by input -> [2,2,8,...].
    for (int i=0;i<8;i++) begin
      seed[i]=(i==2 || i==7) ? 32'h40000000 : 32'h3f800000;
      expected[i]=(i==2 || i==7) ? 32'h40800000 : 32'h40000000;
      expected[i+8]=(i==2 || i==7) ? 32'h41000000 : 32'h40000000;
    end
    expected[16]=32'h43180000; // RSSQ = 152
    expected[17]=32'h41000000; // maximum 8
    expected[18]=32'h42cc0000; // first index 2 + 100
    for (int i=0;i<3;i++) expected[19+i]=expected[16+i];
    repeat (8) @(negedge clk);
    rst=0;
    init=1;
    im_we=1;
    row=0;
    program_row={vop(V_ARGMAX,25,16,0,8,100),vop(V_RSSQ,24,16,0,8,0),
                 vop(V_MUL,16,8,0,8,0),vop(V_EXP2,8,0,0,8,0)};
    @(negedge clk);
    init=0;
    row=1;
    program_row={512'b0,256'd1,vop(V_COPY,27,24,0,3,0)};
    @(negedge clk);
    im_we=0;
    repeat (4) @(negedge clk);
    seq_rst=0;
    wait (halted===1);
    repeat (4) @(negedge clk);
`ifdef TM_CONFLICT
    if (!injected || losses!=1) $fatal(1,"expected one conflict, got %d",losses);
    $display("TMEM target=%d losses=%d",TARGET,losses);
`endif
    if (issued!=5 || retired!=5 || writes!=22 || seen!=24'h3fffff || icount!==6)
      $fatal(1,"bad counts %d %d %d",issued,retired,writes);
    $display("PASS INTEGRATION CL=%d cycles=%d VOPs=%d writes=%d icount=%d",CL,cycles,retired,writes,icount);
    $finish;
  end
  initial #50000 $fatal(1,"timeout issued=%d retired=%d writes=%d",issued,retired,writes);
endmodule
