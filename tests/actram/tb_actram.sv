`timescale 1ns/1ps
// Drive on falling edges, sample registered read outputs 1 ns after rising edges.
module tb_actram;
  logic clk = 0, rst = 1;
  always #5 clk = ~clk;
  logic [7:0] we, w_row, w_off, s_row, r_grp;
  logic [31:0] w_idx;
  logic [63:0] w_data, s_data;
  logic w_dup, swe, r_use;
  logic [15:0] s_blk, r_blk, r_blk2;
  logic [3:0] ren, r_hi;
  wire [4095:0] r_data;
  wire [255:0] r_scale;
  wire [63:0] first8 = r_data[63:0];
  wire [63:0] scale0 = r_scale[63:0];
  integer scenario = 0, checks = 0, tracefile, results;
`ifdef HSA_ACTRAM_TEST
  wire [7:0] we_i = dut.g_base.u_ram.we_i;
  wire [7:0] we_h = dut.g_base.u_ram.we_h;
  wire commit_col0 = dut.g_base.u_ram.g_row[0].g_pc[0].wsel;
  wire commit_scale0 = dut.g_base.u_ram.ssel[0];
  wire commit_scale1 = dut.g_base.u_ram.ssel[1];
  wire [63:0] last8 = r_data[1023:960];
  wire [63:0] scale1 = r_scale[127:64];
  hsa_types_pkg::perf_t perf;
  hsa_actram #(.PROFILE(hsa_config_pkg::PROFILE_B), .HSA_SCAFFOLD(1'b0)) dut (
    .clk, .rst, .actram_perf(perf),
    .act_we(we), .act_row(w_row), .act_idx(w_idx), .act_data(w_data),
    .act_dup(w_dup), .act_off(w_off), .act_swe(swe), .act_srow(s_row),
    .act_sblk(s_blk), .act_sdata(s_data),
    .lda_we(8'b0), .lda_row(8'b0), .lda_idx(32'b0), .lda_data(64'b0),
    .lda_swe(1'b0), .lda_srow(8'b0), .lda_sblk(16'b0), .lda_sdata(64'b0),
    .act_ren(ren), .act_ruse(r_use), .act_rblk(r_blk), .act_rblk2(r_blk2),
    .act_rhi(r_hi), .act_rgrp(r_grp), .act_rdata(r_data), .act_rscale(r_scale));
`else
  wire [7:0] we_i = dut.we_i;
  wire [7:0] we_h = dut.we_h;
  wire commit_col0 = dut.g_row[0].g_pc[0].wsel;
  otpu_actram #(.D(128), .MCOLS(4), .ROWS(16), .BLOCKS(128), .LANES(8),
                .ASK(0), .UCOLS(0), .DPORT(0)) dut (
    .clk, .rst, .we, .w_row, .w_idx, .w_data, .w_dup, .w_off, .swe, .s_row, .s_blk, .s_data,
    .d_we(8'b0), .d_row(8'b0), .d_idx(32'b0), .d_data(64'b0), .d_swe(1'b0),
    .d_srow(8'b0), .d_sblk(16'b0), .d_sdata(64'b0),
    .ren, .r_use, .r_blk, .r_blk2, .r_hi, .r_grp, .r_data, .r_scale);
`endif

  // Each entry holds one full block, lane 0 in the least significant byte.
  logic [1023:0] golden [0:26];
  logic [63:0] scales [0:26];
  logic [1023:0] changed;
  localparam logic [63:0] NEW_SCALE = 64'h030201003f800000;
  task automatic idle;
    begin
      we=0; w_row=0; w_off=0; w_idx=0; w_data=0; w_dup=0;
      swe=0; s_row=0; s_blk=0; s_data=0;
      ren=0; r_use=0; r_blk=0; r_blk2=0; r_grp=0; r_hi=0;
    end
  endtask
  task automatic put(input integer id, row, blk, copies);
    integer n;
    begin
      for (n=0; n<16; n=n+1) begin
        @(negedge clk);
        idle();
        we=8'hff; w_row=row; w_idx=blk*128+n*8; w_data=golden[id][n*64 +: 64];
        w_dup=(copies!=0); w_off=copies;
        swe=(n==0); s_row=row; s_blk=blk; s_data=scales[id];
      end
    end
  endtask
  task automatic drain;
    begin
      @(negedge clk); idle();
      repeat(3) @(posedge clk);
    end
  endtask
  task automatic fetch(input integer grp, blk, input logic [3:0] mask, hi);
    begin
      @(negedge clk); idle();
      r_grp=grp; r_blk=blk; r_blk2=blk+1; ren=mask; r_hi=hi; r_use=(mask!=0);
      @(posedge clk); #1;
    end
  endtask
  task automatic verify(input integer col, input logic [1023:0] bytes_expected,
                        input logic [63:0] scale_expected);
    begin
      if ((^bytes_expected === 1'bx) || (^scale_expected === 1'bx) ||
          r_data[col*1024 +: 1024] !== bytes_expected || r_scale[col*64 +: 64] !== scale_expected)
        $fatal(1, "Mismatch case=%0d time=%0t group=%0d col=%0d block=%0d",scenario,$time,r_grp,col,r_blk);
      checks=checks+1;
      $fdisplay(results,"%0d,%0d,%0d,%0d,%0d,%h,%h", scenario,$time,r_grp,col,
                r_hi[col]?r_blk2:r_blk,r_data[col*1024 +: 1024],r_scale[col*64 +: 64]);
    end
  endtask
  // Capture the request and write pipeline before the edge, read response after it.
  always @(posedge clk) begin
    $fwrite(tracefile,"%0d,%0d,%b,%h,%0d,%0d,%h,%b,%h,%h,%b,%h,%b,%0d,%0d,",
            $time,scenario,rst,we,w_row,w_idx,w_data,swe,we_i,we_h,
            commit_col0,ren,r_use,r_grp,r_blk);
    #1;
    $fdisplay(tracefile,"%h,%h",first8,scale0);
  end
  integer k;
  initial begin
    tracefile=$fopen("cycles.csv","w"); results=$fopen("readback.csv","w");
    if (!tracefile || !results) $fatal(1,"Cannot open output files");
    $fdisplay(tracefile,"ns,case,rst,we,w_row,w_idx,w_data,swe,we_i,we_h,commit_col0,ren,r_use,r_grp,r_blk,first8,scale0");
    $fdisplay(results,"case,sample_ns,group,col,block,data_hex,scale_hex");
    $readmemh("codes.mem",golden);
    $readmemh("scales.mem",scales);
    idle();
    repeat(3) @(posedge clk);
    @(negedge clk); rst=0;
    scenario=1;
    put(0,0,0,0); drain(); fetch(0,0,1,0); verify(0,golden[0],scales[0]);
    $display("PASS 1 single block");

    // E0..E3: diagnostic reads, never consumed. Generic RAM returns old data at E3.
    // E4: consume updated bytes. Alternating byte enables preserve the other lanes.
    changed=golden[0]; changed[63:0]=64'h7f087f067f047f02;
    for (k=0;k<=4;k=k+1) begin
      @(negedge clk); idle(); scenario=2; ren=1; r_use=(k==4);
      if (k==0) begin
        we=8'h55; w_data=64'h0908070605040302; swe=1; s_data=NEW_SCALE;
      end
      @(posedge clk); #1;
      if (k<4) verify(0,golden[0],scales[0]);
      else verify(0,changed,NEW_SCALE);
    end
    $display("PASS 2 latency and byte mask");
    @(negedge clk); idle(); scenario=3; r_blk=8;
    @(posedge clk); #1; verify(0,changed,NEW_SCALE);
    $display("PASS 3 read hold");

    // Cancel an in-flight write with synchronous reset. Re-read the committed value.
    @(negedge clk); idle(); scenario=4; we=255; swe=1;
    @(negedge clk); idle(); rst=1;
    repeat(2) @(posedge clk);
    @(negedge clk); rst=0;
    drain(); fetch(0,0,1,0); verify(0,changed,NEW_SCALE);
    $display("PASS 4 reset flush");
    @(negedge clk); idle(); scenario=5;
    for (k=0;k<16;k=k+1) put(1+k,0,k,0);
    drain();
    for (k=0;k<16;k=k+1) begin
      fetch(0,k,1,0); verify(0,golden[1+k],scales[1+k]);
    end
    $display("PASS 5 PC12 shape");
    @(negedge clk); idle(); scenario=6;
    for (k=0;k<4;k=k+1) put(17+k,k,34,0);
    drain(); fetch(0,34,15,0);
    for (k=0;k<4;k=k+1) verify(k,golden[17+k],scales[17+k]);
    $display("PASS 6 four columns");
    @(negedge clk); idle(); scenario=7;
    for (k=0;k<4;k=k+1) put(21+k,k/2,16+k%2,2);
    drain();
    for (k=0;k<2;k=k+1) begin
      fetch(0,16+k,15,0);
      verify(0,golden[21+k],scales[21+k]); verify(1,golden[23+k],scales[23+k]);
      verify(2,golden[21+k],scales[21+k]); verify(3,golden[23+k],scales[23+k]);
    end
    $display("PASS 7 DUP");
    @(negedge clk); idle(); scenario=8;
    fetch(0,16,15,12);
    verify(0,golden[21],scales[21]); verify(1,golden[23],scales[23]);
    verify(2,golden[22],scales[22]); verify(3,golden[24],scales[24]);
    $display("PASS 8 alternate block select");
    @(negedge clk); idle(); scenario=9;
    put(25,3,127,0); put(26,15,127,0); drain();
    fetch(3,127,8,0); verify(3,golden[26],scales[26]);
    fetch(0,127,8,0); verify(3,golden[25],scales[25]);
    fetch(0,34,15,0);
    for (k=0;k<4;k=k+1) verify(k,golden[17+k],scales[17+k]);
    $display("PASS 9 row groups and last block");
`ifdef HSA_ACTRAM_TEST
    // Full W8 PC12 shape: row 0 and its same-cycle copy in row 1.
    @(negedge clk); idle(); scenario=10;
    for (k=0;k<16;k=k+1) put(1+k,0,k,1);
    drain();
    for (k=0;k<16;k=k+1) begin
      fetch(0,k,3,0);
      verify(0,golden[1+k],scales[1+k]);
      verify(1,golden[1+k],scales[1+k]);
    end
    $display("PASS 10 PC12 shape with DUP");

    // FRZ-006: update only the last eight bytes, then the scale two edges later.
    // Count from the scale write t. Probe at t+3, use at t+4, sample at t+5.
    @(negedge clk); idle(); scenario=11;
    changed=golden[16]; changed[1023:960]=64'h0123456789abcdef;
    we=8'hff; w_idx=2040; w_data=changed[1023:960]; w_dup=1; w_off=1;
    @(negedge clk); idle();
    @(negedge clk); swe=1; s_blk=15; s_data=NEW_SCALE; w_dup=1; w_off=1;
    @(posedge clk);
    for (k=1;k<=4;k=k+1) begin
      @(negedge clk); idle();
      if (k>=3) begin ren=3; r_blk=15; r_use=(k==4); end
      @(posedge clk);
      if (commit_scale0 !== (k==3) || commit_scale1 !== (k==3))
        $fatal(1,"Unexpected scale commit at t+%0d",k);
      if (k==3) begin
        #1;
        verify(0,changed,scales[16]); verify(1,changed,scales[16]);
      end
    end
    @(negedge clk); idle(); r_blk=15; // keep the sampled block number in the trace
    @(posedge clk);
    verify(0,changed,NEW_SCALE); verify(1,changed,NEW_SCALE);
    if (perf.valid !== 1'b0) $fatal(1,"P0 performance snapshot must be invalid");
    $display("PASS 11 late scale, DUP, sample at t+5");

    // The last column must hold its previous block while only columns 0..2 advance.
    @(negedge clk); idle(); scenario=12;
    fetch(0,17,15,0);
    verify(3,golden[24],scales[24]);
    fetch(0,16,7,0);
    verify(0,golden[21],scales[21]); verify(1,golden[23],scales[23]);
    verify(2,golden[21],scales[21]);
    if (r_data[4095:3072] !== golden[24] || r_scale[255:192] !== scales[24])
      $fatal(1,"Disabled column 3 changed on a partial read");
    $display("PASS 12 partial read, column 3 holds");
`endif
    @(negedge clk); idle();
    $fclose(tracefile); $fclose(results);
    $display("ACTRAM_PASS checks=%0d",checks);
    $finish;
  end
  initial #20000 $fatal(1,"Timeout");
endmodule
