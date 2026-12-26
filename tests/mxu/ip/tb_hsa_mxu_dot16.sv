// W8 / A8 scaled 16-lane dot, MXU §4. Every block consumes 8 groups.
// 在每个有效组的第六个后继上升沿检查 48 位累加值，并逐拍核对 block_done。
`timescale 1ns/1ps
`default_nettype none
module tb_hsa_mxu_dot16;
  logic clk = 0, rst = 1, issue = 0, first_block = 0, last_group = 0;
  logic [127:0] act, weight;
  logic [7:0] da, dw;
  wire [47:0] accum;
  wire block_done;
  always #5 clk = ~clk;
  hsa_mxu_dot16 u_dot (
    .clk(clk), .rst(rst), .issue(issue), .first_block(first_block),
    .last_group(last_group), .act(act), .weight(weight), .da(da), .dw(dw),
    .accum(accum), .block_done(block_done)
  );

  integer cycles = 0, issued = 0, completed = 0;
  longint signed total = 0;
  longint signed expect_sum [0:5];
  logic [5:0] due = 0, check_sum = 0;

  // 参考端使用 64 位乘法和累加，输入在负沿改变。避免和 DUT 共享归约树。
  task automatic drive(input integer blk, input integer grp, input logic fire);
    integer x, y, lane, power;
    longint signed dot;
    begin
      @(negedge clk);
      issue = fire;
      first_block = (blk % 4 == 0 && grp == 0);
      last_group = (grp == 7);
      dw = (blk < 2) ? 0 : (blk % 19);
      da = (blk < 2) ? 0 : ((grp / 2 + blk) % 8);
      power = 16 - int'(da) - int'(dw);
      dot = 0;
      for (lane=0; lane<16; lane=lane+1) begin
        x = (blk < 2) ? -128 : ((blk*47 + grp*17 + lane*13) % 256)-128;
        y = (blk == 0) ? -128 : (blk == 1) ? 127 : ((blk*31 + grp*113 + lane*71) % 256)-128;
        act[lane*8+:8] = x[7:0];
        weight[lane*8+:8] = y[7:0];
        dot = dot + x*y;
      end
      if (fire) begin
        issued = issued+1;
        if (first_block) total = 0;
        if (power >= 0) total = total + dot*(64'sd1 << power);
      end
      @(posedge clk);
      #1;
      cycles = cycles+1;
      if (block_done !== due[5])
        $fatal(1, "block_done cycle=%0d actual=%b expected=%b", cycles, block_done, due[5]);
      if (check_sum[5] && accum !== expect_sum[5][47:0])
        $fatal(1, "sum cycle=%0d actual=%h expected=%h", cycles, accum, expect_sum[5]);
      if (block_done) completed = completed+1;
      due = {due[4:0],fire && last_group};
      check_sum = {check_sum[4:0],fire};
      for (lane=5; lane>0; lane=lane-1) expect_sum[lane] = expect_sum[lane-1];
      expect_sum[0] = total;
    end
  endtask
  initial begin
    #100000;
    $fatal(1, "timeout");
  end
  initial begin
    repeat (16) @(posedge clk);
    #1;
    rst = 0;
    for (integer b=0; b<256; b=b+1) begin
      for (integer g=0; g<8; g=g+1) begin
        if (b>1 && ((3*b+g)%7==0)) drive(b, g, 0);
        drive(b, g, 1);
      end
    end
    repeat (9) drive(0, 7, 0);
    if (completed != 256 || issued != 2048) $fatal(1, "missing group or block");
`ifdef HSA_MXU_USE_VIVADO_IP
    $display("PASS MXU_DOT_IP groups=%0d blocks=%0d", issued, completed);
`else
    $display("PASS MXU_DOT_RTL groups=%0d blocks=%0d", issued, completed);
`endif
    $finish;
  end
endmodule
`default_nettype wire
