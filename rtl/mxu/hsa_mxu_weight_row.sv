// MXU Spec §5 | W8 row buffer，独立 A/B 请求与按序响应，clk 单域。
// 每槽一行，装满后允许 ACT 多组重放。双槽用地址高位区分。命令检查保证 KB<=128。
// B 深度取 ACT_BLOCKS 与 FIFO_DEPTH 较小者。A 仅读 Sw 和 dw 覆盖的行。
// 返回无 ready，地址握手前已为整行留槽。复位须与前端一起清除旧响应。
`default_nettype none
module hsa_mxu_weight_row #(
  parameter int DEPTH=128,
  parameter bit PINGPONG=0
) (
  input  wire logic clk, rst, load,
  input  wire logic [31:0] code_base, scale_base, // DDR byte
  input  wire logic [7:0] kb, k0,
  input  wire logic unit_scale, row_scale,
  output logic a_req, b_req,
  output logic [31:0] a_addr, b_addr, // word
  input  wire logic a_gnt, b_gnt, a_rvalid, b_rvalid,
  input  wire logic [255:0] a_data,
  input  wire logic [1023:0] b_data,
  input  wire logic read_en,
  input  wire logic [7:0] read_blk,
  input  wire logic rd_bank, wr_bank, // 仅双槽有效。读旧槽期间仅写新槽。
  input  wire logic [4:0] rd_base_lo, // 当前读取的 Sw 字节地址低 5 位
  output logic [1023:0] weight,
  output logic [31:0] sw,
  output logic [7:0] dw,
  output logic [7:0] level,
  output logic full, stalled
);
  localparam int PTR_W = $clog2(DEPTH);
  localparam int SLOTS = PINGPONG ? 2 : 1;
  localparam int RAM_AW = PTR_W + (PINGPONG ? 1 : 0);
  wire [RAM_AW-1:0] rd_ptr = RAM_AW'({rd_bank,read_blk[PTR_W-1:0]});
  logic [1023:0] chunks [0:SLOTS*DEPTH-1];
  // 最多 5 个 dw 行，另外保留第 0 项。首行可与 Sw 共享。
  logic [255:0] lines [0:SLOTS*8-1];
  logic filling;
  logic [7:0] bi, br;
  logic [2:0] ai, ar, a_count;
  logic [31:0] a_byte, b_byte, next_dw_line;
  wire [9:0] start_byte = {5'd0,scale_base[4:0]}+10'd4+{2'd0,k0};
  wire [9:0] end_byte = start_byte+{2'b0,kb}-10'd1;
  wire [4:0] first_line = start_byte[9:5];
  wire [4:0] second_line = first_line==0 ? 5'd1 : first_line;
  wire [4:0] extra_lines = end_byte[9:5]+5'd1-second_line;
  wire [RAM_AW-1:0] wr_ptr = RAM_AW'({wr_bank,br[PTR_W-1:0]});
  wire [9:0] rd_start = PINGPONG ? ({5'd0,rd_base_lo}+10'd4+{2'd0,k0}) : start_byte;
  wire [8:0] dw_off = {4'd0,rd_start[4:0]} + {1'b0,read_blk};
  wire [2:0] index = dw_off[7:5] + {2'b0,rd_start[9:5]!=0};
  localparam int LINE_AW = PINGPONG ? 4 : 3;
  wire [LINE_AW-1:0] rd_line = LINE_AW'({rd_bank,index});
  wire [LINE_AW-1:0] wr_line = LINE_AW'({wr_bank,ar});
  wire take_a = a_req && a_gnt;
  wire take_b = b_req && b_gnt;
  wire ret_a = filling && a_rvalid && ((ar<ai) || take_a);
  wire ret_b = filling && b_rvalid && ((br<bi) || take_b);

  assign a_req = !rst && filling && ai<a_count;
  assign b_req = !rst && filling && bi<kb;
  assign a_addr = {2'b0,a_byte[31:2]};
  assign b_addr = {2'b0,b_byte[31:2]};
  assign stalled = (a_req && !a_gnt) || (b_req && !b_gnt);
  assign level = br;

  always_ff @(posedge clk) begin
    if (rst || load) begin
      filling <= !rst;
      full <= 1'b0;
      ai <= '0;
      ar <= '0;
      bi <= '0;
      br <= '0;
      b_byte <= code_base;
      a_byte <= {scale_base[31:5],5'd0};
      next_dw_line <= {scale_base[31:5],5'd0}+{22'b0,second_line,5'd0};
      a_count <= unit_scale ? 3'd0 : (row_scale ? 3'd1 : 3'd1+extra_lines[2:0]);
      sw <= 32'h3f800000;
    end else if (filling) begin
      if (take_a) begin
        ai <= ai + 1'b1;
        a_byte <= (ai==0) ? next_dw_line : a_byte + 32'd32;
      end
      if (take_b) begin
        bi <= bi + 1'b1;
        b_byte <= b_byte + 32'd128;
      end
      if (ret_a) begin
        ar <= ar + 1'b1;
        if (ar==0) sw <= a_data[scale_base[4:2]*32+:32];
      end
      if (ret_b) br <= br + 1'b1;
      if (ar==a_count && br==kb) begin
        filling <= 1'b0;
        full <= 1'b1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (ret_b) chunks[wr_ptr] <= b_data;
    if (ret_a) lines[wr_line] <= a_data;
    if (read_en) begin
      weight <= chunks[rd_ptr];
      dw <= (unit_scale || row_scale) ? 8'd0 : lines[rd_line][dw_off[4:0]*8+:8];
    end
  end

`ifndef SYNTHESIS
  always_ff @(posedge clk) if (!rst) begin
    if (filling && ((a_rvalid && !ret_a) || (b_rvalid && !ret_b)))
      $fatal(1,"MXU response without credit");
    if (load && filling) $fatal(1,"MXU row reused with pending responses");
    if (read_en && ret_b && rd_bank==wr_bank) $fatal(1,"MXU row bank collision");
    if (read_en && ((!full && rd_bank==wr_bank) || read_blk>=kb)) $fatal(1,"MXU missing row entry");
  end
`endif
endmodule
`default_nettype wire
