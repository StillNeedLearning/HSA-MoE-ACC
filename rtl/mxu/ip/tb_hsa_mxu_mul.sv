// Arithmetic and clock-enable regression, independent of the top-level MXU.
`timescale 1ns / 1ps
`default_nettype none
module tb_hsa_mxu_mul;
  logic clk = 1'b0;
  logic en = 1'b0;
  logic signed [7:0] a, b;
  wire signed [15:0] p;
  integer expected;
  integer held;
  integer tested;

  hsa_mxu_mul_wrapper u_mul (.clk(clk), .en(en), .a(a), .b(b), .p(p));
  always #5 clk = ~clk;

  // Drive before setup, observe after NBA; each input consumes exactly one edge.
  task automatic check(input integer x, input integer y, input logic accept);
    begin
      @(negedge clk);
      en = accept;
      a = x[7:0];
      b = y[7:0];
      if (accept) begin
        expected = x * y;
        tested = tested + 1;
      end else begin
        held = held + 1;
      end
      @(posedge clk);
      #1;
      if (p !== expected[15:0])
        $fatal(1, "a=%0d b=%0d ce=%0b actual=%0d expected=%0d", a, b, en, p, expected);
    end
  endtask

  initial begin
    #750000;
    $fatal(1, "timeout after %0d products", tested);
  end

  initial begin
    tested = 0;
    held = 0;
    // Allow the device simulation's GSR interval to expire.
    repeat (16) @(posedge clk);
    for (integer x = -128; x < 128; x = x + 1) begin
      for (integer y = -128; y < 128; y = y + 1) begin
        check(x, y, 1'b1);
        if (y == -128 || y == 0 || y == 127)
          check(127, -128, 1'b0);
      end
      repeat (4) check(-123, 42, 1'b0);
    end
`ifdef HSA_MXU_USE_VIVADO_IP
    $display("PASS MXU_MUL_IP signed_pairs=%0d held=%0d", tested, held);
`else
    $display("PASS MXU_MUL_RTL signed_pairs=%0d held=%0d", tested, held);
`endif
    $finish;
  end
endmodule
`default_nettype wire
