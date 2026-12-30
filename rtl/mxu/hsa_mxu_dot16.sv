// W8 × A8 整数点积 | MXU Spec §4.1 · 参考 otpu_mxu.sv:1–31
// 每拍一个 16 元素组，四列各处理一行 ACT。八组共用一个 dw，每两组共用 da。
// 输出 valid 与末组同步。无中途回压，上游在开始一块前锁定全部输入。
`default_nettype none
module hsa_mxu_dot16 (
  input  wire logic clk,
  input  wire logic rst,
  input  wire logic first_block, // 本次发射为 dot 的首组，覆盖旧累加值
  input  wire logic last_group,  // 每块第八组，返回 block_done
  input  wire logic issue,
  input  wire logic [127:0] act,
  input  wire logic [127:0] weight,
  input  wire logic [7:0] da,
  input  wire logic [7:0] dw,
  output logic [47:0] accum,
  output logic block_done
);
  // 16 × (-128) × (-128) = +262144，需要带符号 20 位。
  logic signed [15:0] product [0:15];
  logic signed [16:0] sum2 [0:7];
  logic signed [17:0] sum4 [0:3];
  logic signed [18:0] sum8 [0:1];
  logic signed [19:0] sum16;
  logic signed [47:0] term;
  logic [5:0] shift [0:4]; // [5] = 丢弃，指数为负时贡献为零
  logic [5:0] valid, first, last;
  wire [8:0] offset = {1'b0,da} + {1'b0,dw};

  for (genvar i=0; i<16; i++) begin : g_mul
    hsa_mxu_mul_wrapper u_mul (
      .clk (clk),
      .en  (issue),
      .a   ($signed(act[i*8+:8])),
      .b   ($signed(weight[i*8+:8])),
      .p   (product[i])
    );
  end

  always_ff @(posedge clk) begin
    if (rst) begin
      valid <= '0;
      block_done <= 1'b0;
    end else begin
      valid <= {valid[4:0],issue};
      block_done <= valid[5] && last[5];
    end
    first <= {first[4:0],first_block};
    last  <= {last[4:0],last_group};
    shift[0] <= offset>16 ? 6'd32 : 6'd16-offset[5:0];
    for (int i=1; i<5; i++) shift[i] <= shift[i-1];
    for (int i=0; i<8; i++) sum2[i] <= product[2*i] + product[2*i+1];
    for (int i=0; i<4; i++) sum4[i] <= sum2[2*i] + sum2[2*i+1];
    for (int i=0; i<2; i++) sum8[i] <= sum4[2*i] + sum4[2*i+1];
    sum16 <= sum8[0] + sum8[1];
    term <= shift[4][5] ? 48'sd0 : ($signed({{28{sum16[19]}},sum16}) <<< shift[4][4:0]);
    if (valid[5]) accum <= first[5] ? term : accum + term;
  end
endmodule
`default_nettype wire
