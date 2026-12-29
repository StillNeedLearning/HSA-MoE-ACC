// 独立 W8 乘加与尺度边界 / MXU arithmetic unit tests.
// 固定输入在负沿变化，正沿采样，对齐后在负沿逐位检查。
module tb_hsa_mxu_arith;
  logic clk, rst, issue, first, last, done;
  logic [127:0] a,b;
  logic [7:0] da,dw;
  logic [47:0] accum;
  logic fire,acc,ascale,valid;
  logic [47:0] raw;
  logic [31:0] sw,sa,old,alpha,y;
  hsa_mxu_dot16 u_dot(
    .clk(clk),.rst(rst),.first_block(first),.last_group(last),.issue(issue),
    .act(a),.weight(b),.da(da),.dw(dw),.accum(accum),.block_done(done)
  );
  hsa_mxu_epilogue u_ep(
    .clk(clk),.rst(rst),.fire(fire),.raw(raw),.sw(sw),.sa(sa),.old(old),
    .alpha(alpha),.acc(acc),.ascale(ascale),.result(y),.valid(valid)
  );
  always #5 clk=~clk;

  // 用显式 32 位常数验证整数转 FP32、两级乘法、ACC 和 ASCALE。
  task automatic fp_check(input logic [47:0] value, input logic [31:0] expected);
    raw=value;
    fire=1;
    @(negedge clk);
    fire=0;
    repeat (11) begin
      if (valid) $fatal(1,"early valid");
      @(negedge clk);
    end
    if (valid!==1 || y!==expected) $fatal(1,"FP raw=%h expected=%h got=%h v=%b",raw,expected,y,valid);
    @(negedge clk);
    if (valid) $fatal(1,"repeated valid");
  endtask

  initial begin
    clk=0; rst=1; issue=0; fire=0;
    first=1; last=1; da=0; dw=0;
    a=0; b=0;
    repeat(4) @(negedge clk);
    rst=0;
    // 单组连续发射，覆盖所有 8 位有符号输入对及 +262144 的 20 位边界。
    for (int i=0;i<65536+6;i++) begin
      int ai,bi;
      longint ref_value;
      issue=(i<65536);
      a={16{i[15:8]}};
      b={16{i[7:0]}};
      @(negedge clk);
      if (i>=6) begin
        ai=((i-6)>>8)&255;
        bi=(i-6)&255;
        if (ai>127) ai-=256;
        if (bi>127) bi-=256;
        ref_value=longint'(ai)*longint'(bi)*16*65536;
        if (done!==1 || accum!==ref_value[47:0])
          $fatal(1,"a=%0d b=%0d expected=%0d got=%0d v=%b",ai,bi,ref_value,$signed(accum),done);
      end else if (done) $fatal(1,"early block_done");
    end
    // 16+0+32，含气泡、负移位忽略、指数和进位。
    first=1; last=0; issue=1; a={16{8'h01}}; b=a; da=16;
    @(negedge clk);
    first=0; issue=0;
    @(negedge clk);
    issue=1; da=255; dw=255;
    @(negedge clk);
    da=15; dw=0; last=1;
    @(negedge clk);
    issue=0;
    repeat (6) @(negedge clk);
    if (!done || accum!==48'd48) $fatal(1,"interleaved sum %h",accum);
    // Sw=1, Sa=65536 抵消 2^-16，直接检查 i48→fp32 的 ties-to-even。
    sw=32'h3f800000; sa=32'h47800000; acc=0; ascale=0; old=0; alpha=0;
    fp_check(0,0);
    fp_check(1,32'h3f800000);
    fp_check(48'hffffffffffff,32'hbf800000);
    fp_check(48'd16777217,32'h4b800000);
    fp_check(48'd16777219,32'h4b800002);
    fp_check(48'h7fffffffffff,32'h57000000);
    fp_check(48'h800000000000,32'hd7000000);
    sw=32'h3f000000; sa=32'h40000000;
    acc=1; old=32'h40000000;
    fp_check(48'd65536,32'h40400000);
    ascale=1; alpha=32'hbf000000;
    fp_check(48'd65536,32'h00000000);
    $display("PASS MXU arithmetic 65536 pairs, 1 scaled stream, 9 epilogue cases");
    $finish;
  end
endmodule
