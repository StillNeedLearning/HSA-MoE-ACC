// HSA B VPU + team TMEM/QUANT/ACT RAM. Upstream SEQ supplies resolved commands.
`timescale 1ns/1ps
module tb_team;
  import otpu_pkg::*;
  localparam int B = hsa_config_pkg::PROFILE_B;
  bit clk, rst=1, seq_rst=1, im_we, init;
  always #5 clk = ~clk;

  localparam int VOPS=20, NWR=10956;
  logic [255:0] imem[0:21];
  logic [31:0] image[0:6143];
  logic [63:0] gold[0:NWR-1];
  logic [1087:0] act_gold[0:5];
  logic [31:0] row;
  logic [1023:0] im_data;
  wire [31:0] regs [8];
  for (genvar k=0;k<8;k++) assign regs[k]=0;
  wire cmd_t commands [NUNITS];
  wire [NUNITS-1:0] launch;
  wire ready, done, halted, error, ren, grant, hold_read;
  wire [3:0] err, qerr;
  wire [31:0] icount;
  wire hsa_types_pkg::perf_t perf;
  wire [7:0] ae, be, we, qe, q2e, aben, bben, qben, q2ben;
  wire [255:0] aa, ba, ad, bd, abad, bbad, qa, q2a, qbad, q2bad, qd, q2d;
  wire [7:0][31:0] wa, wd;
  wire q3e, qgrant, qrdy, qdone;
  wire [31:0] q3a, q3d;
  wire [7:0] act_we, act_row, act_srow, act_off;
  wire [31:0] act_idx;
  wire [15:0] act_sblk;
  wire [63:0] act_data, act_sdata;
  wire act_swe, act_dup;
  bit [3:0] act_ren;
  bit [15:0] act_rblk;
  wire [4095:0] act_rdata;
  wire [255:0] act_rscale;
  int cycles, issued, retired, writes, codes, scales, quant_events;
  int read_losses, denied, wait_q, pair_wait, wait_cycles;
  bit collided;
  logic [7:0][31:0] dma_addr, dma_data;
  wire [7:0][31:0] rival_addr;
  for (genvar i=0;i<8;i++) assign rival_addr[i]=32'd16384+i;
  // Force G0 vs VA and G0 vs W3 contention using disjoint DMA scratch words.
  wire compete = !seq_rst && ren && |ae && !collided;
  wire pair_pending = we[0] && wa[0]==9200;
  wire block_write = !seq_rst && |we && (denied<50 || (pair_pending && pair_wait<50));
  wire [7:0] dma_read = {8{compete}};
  wire [7:0] dma_write = {8{init || block_write}};
  wire [255:0] dma_wa = init ? dma_addr : rival_addr;

  otpu_seq #(.D(128), .WIN(16), .IMEM_WORDS(32768), .TMEM_WORDS(32768)) seq (
    .clk, .rst(seq_rst), .ucmd(commands), .ustart(launch),
    .urdy({1'b0,ready,(qrdy && wait_q>=17),2'b0}), .udone({1'b0,done,qdone,2'b0}),
    .halted, .error, .icount, .rinit(regs), .rl_v(1'b0), .rl_val(32'b0),
    .im_we, .im_row(row), .im_data, .sc_we(1'b0), .sc_row(32'b0),
    .sc_data(256'b0), .ic_inv(1'b0), .ic_base(32'b0), .ic_n(32'b0),
    .ic_gnt(1'b0), .ic_rv(1'b0)
  );
  hsa_vpu #(.PROFILE(B), .HSA_SCAFFOLD(0), .ENABLE_ARGMAX(1), .ENABLE_RMAX(1)) dut (
    .clk, .rst, .vpu_start(launch[U_VPU]), .vpu_cmd(commands[U_VPU]),
    .vpu_rdy(ready), .vpu_done(done), .vpu_err(err), .vpu_perf(perf),
    .vpu_gnt(grant), .v_ren(ren), .v_rhold(hold_read),
    .va_ren(ae), .va_raddr(aa), .va_rdata(ad), .va_rben(aben), .va_rbad(abad),
    .vb_ren(be), .vb_raddr(ba), .vb_rdata(bd), .vb_rben(bben), .vb_rbad(bbad),
    .v_wen(we), .v_waddr(wa), .v_wdata(wd), .ss_req(1'b0), .ss_pe(1'b0),
    .ss_in_v(1'b0), .vpu_fwd_ready(1'b0)
  );
  hsa_tmem #(.PROFILE(B), .HSA_SCAFFOLD(0)) tm (
    .clk, .rst, .clk_f(clk),
    .mx_ren(8'b0), .mx_raddr(256'b0), .mx_rben(8'b0), .mx_rbad(256'b0),
    .mx_wen(8'b0), .mx_waddr(256'b0), .mx_wdata(256'b0),
    .dm_ren(dma_read), .dm_raddr(rival_addr), .dm_rben(dma_read), .dm_rbad(rival_addr),
    .dm_wen(dma_write), .dm_waddr(dma_wa), .dm_wdata(dma_data),
    .va_ren(ae), .va_raddr(aa), .va_rdata(ad), .va_rben(aben), .va_rbad(abad),
    .vb_ren(be), .vb_raddr(ba), .vb_rdata(bd), .vb_rben(bben), .vb_rbad(bbad),
    .v_wen(we), .v_waddr(wa), .v_wdata(wd), .vpu_gnt(grant), .v_ren(ren), .v_rhold(hold_read),
    .q_ren(qe), .q_raddr(qa), .q_rben(qben), .q_rbad(qbad), .q_rdata(qd),
    .q2_ren(q2e), .q2_raddr(q2a), .q2_rben(q2ben), .q2_rbad(q2bad), .q2_rdata(q2d),
    .q3_ren(q3e), .q3_raddr(q3a), .q3_rdata(q3d), .quant_gnt(qgrant)
  );
  hsa_quant #(.PROFILE(B), .HSA_SCAFFOLD(0)) quant (
    .clk, .rst, .quant_cmd(commands[U_Q]), .quant_start(launch[U_Q]), .quant_rdy(qrdy),
    .quant_done(qdone), .quant_err(qerr), .quant_gnt(qgrant),
    .q_ren(qe), .q_raddr(qa), .q_rben(qben), .q_rbad(qbad), .q_rdata(qd),
    .q2_ren(q2e), .q2_raddr(q2a), .q2_rben(q2ben), .q2_rbad(q2bad), .q2_rdata(q2d),
    .q3_ren(q3e), .q3_raddr(q3a), .q3_rdata(q3d),
    .act_we, .act_row, .act_idx, .act_data, .act_swe, .act_srow, .act_sblk, .act_sdata,
    .act_dup, .act_off, .sw_rdy(1'b1), .sw_wr_idle(1'b1),
    .mxu_fwd_valid(1'b0), .vpu_fwd_valid(1'b0)
  );
  hsa_actram #(.PROFILE(B), .HSA_SCAFFOLD(0)) act (
    .clk, .rst, .act_we, .act_row, .act_idx, .act_data, .act_swe, .act_srow,
    .act_sblk, .act_sdata, .act_dup, .act_off, .lda_we(8'b0), .lda_swe(1'b0),
    .act_ren, .act_ruse(|act_ren), .act_rblk, .act_rblk2(16'b0),
    .act_rhi(4'b0), .act_rgrp(8'b0), .act_rdata, .act_rscale
  );

  always @(posedge clk) if (!seq_rst) begin
    cycles++;
    if (err !== 0 || qerr !== 0 || error !== 0) $fatal(1,"module error");
    if (compete) collided <= 1;
    if (hold_read) read_losses++;
    if (hold_read || (|we && !grant)) wait_cycles++;
    if (|we && !grant) denied <= denied+1;
    if (pair_pending && !grant) begin
      if (we!==8'h03 || wa[1]!==9201 || wd[0]!==32'hbf000000 || wd[1]!==32'h42d20000 || done)
        $fatal(1,"ARGMAX pair changed during pressure");
      pair_wait <= pair_wait+1;
    end
    if (launch[U_VPU]) begin
      if (issued != retired || !ready) $fatal(1,"VPU overlap");
      issued++;
    end
    for (int j=0;j<8;j++) if (grant && we[j]) begin
      if (writes>=NWR || {wa[j],wd[j]} !== gold[writes])
        $fatal(1,"write %d op %d got %h %h expected %h",writes,issued,wa[j],wd[j],gold[writes]);
      writes++;
    end
    if (done) begin
      retired++;
      if (issued != retired) $fatal(1,"duplicate retirement");
      $display("retired=%0d words=%0d cycle=%0d",retired,writes,cycles);
    end
    if (retired == VOPS && wait_q < 17) wait_q <= wait_q+1;
    if (launch[U_Q] && (wait_q < 17 || writes!=NWR)) $fatal(1,"early QACT");
    if (|act_we) begin
      if (act_we!==8'hff || act_row!==0 || act_idx!==codes || codes>=768 ||
          act_data!==act_gold[codes/128][8*(codes%128)+:64]) $fatal(1,"ACT codes at %d",codes);
      codes+=8;
    end
    if (act_swe) begin
      if (act_srow!==0 || act_sblk!==scales || scales>=6 ||
          act_sdata!==act_gold[scales][1087:1024]) $fatal(1,"ACT scale %d",scales);
      scales++;
    end
    if (qdone) quant_events++;
  end

  initial begin
    $readmemh("seed.hex",image);
    $readmemh("imem.hex",imem);
    $readmemh("writes.hex",gold);
    $readmemh("act.hex",act_gold);
    repeat(8) @(negedge clk);
    rst=0;
    init=1;
    for (int k=0;k<6144;k+=8) begin
      for (int i=0;i<8;i++) begin
        dma_addr[i]=k+i;
        dma_data[i]=image[k+i];
      end
      @(negedge clk);
    end
    init=0;
    im_we=1;
    for (row=0;row<6;row++) begin
      if (row==5) im_data={512'b0,imem[21],imem[20]};
      else im_data={imem[4*row+3],imem[4*row+2],imem[4*row+1],imem[4*row]};
      @(negedge clk);
    end
    im_we=0;
    repeat (4) @(negedge clk);
    seq_rst=0;
    wait (halted===1);
    repeat (5) @(negedge clk);
    if (retired!=VOPS || issued!=VOPS || writes!=NWR || icount!==22 || quant_events!=1 ||
        codes!=768 || scales!=6 || read_losses<1 || denied!=100 || pair_wait!=50) $fatal(1,"coverage");
    if (perf.valid!==1 || perf.commits!==64'(VOPS) || perf.stall_cycles!==64'(wait_cycles))
      $fatal(1,"counters");
    for (int k=0;k<6;k++) begin
      act_ren=1;
      act_rblk=k;
      @(negedge clk);
      if ({act_rscale[63:0],act_rdata[1023:0]} !== act_gold[k]) $fatal(1,"ACT readback %d",k);
    end
    $display("Perf busy=%0d stalls=%0d commits=%0d pair_wait=%0d",perf.busy_cycles,perf.stall_cycles,perf.commits,pair_wait);
    $display("PASS TEAM writes=%0d codes=%0d scales=%0d lost=%0d denied=%0d cycles=%0d",writes,codes,scales,read_losses,denied,cycles);
    $finish;
  end
  initial #500000 $fatal(1,"timeout issued %d retired %d writes %d",issued,retired,writes);
endmodule
