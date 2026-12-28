// VOP preflight. For each source merge its sorted row spans with the
// destination spans. No multiplier, element loop, or conservative hull test.
// All addresses are word offsets. High bits are checked before truncation.
`default_nettype none
module hsa_vpu_check #(
  parameter int WORDS = 32768,
  parameter bit ENABLE_ARGMAX = 0,
  parameter bit ENABLE_RMAX = 0
) (
  input wire clk, rst, load, check,
  input wire hsa_types_pkg::cmd_t incoming, cmd,
  output wire complete,
  output hsa_types_pkg::error_t fault
);
  import hsa_isa_pkg::*;
  import hsa_types_pkg::*;
  wire [15:0] rows = cmd.w4[15:0];
  wire [15:0] cols = cmd.w4[31:16];
  wire [15:0] drs = cmd.w5[15:0];
  wire [7:0] fn = cmd.w6[23:16];
  wire [1:0] mode = cmd.w6[25:24];
  wire argmax = fn == V_ARGMAX;
  wire reduce = argmax || fn == V_RMAX || fn == V_RSSQ || fn == V_RSUM;
  wire supported = B_W8_VOP_MASK[fn] || (argmax && ENABLE_ARGMAX) ||
                   (fn == V_RMAX && ENABLE_RMAX);
  wire uses_b = (fn == V_ADD || fn == V_SUB || fn == V_MUL ||
                 fn == V_MAX || fn == V_FILL || fn == V_EXP2SUB) && mode != B_SCALAR;
  wire [1:0] used = {uses_b, fn != V_FILL};
  wire empty = rows == 0 || cols == 0;
  wire [15:0] width_d = !reduce ? cols : argmax ? 16'd2 : 16'd1;
  wire invalid = cmd.op != OP_VOP || !supported || |cmd.flags || |cmd.w6[31:26] ||
                 (!empty && argmax && rows > 1 && drs < 2);
  wire high_addr = |{cmd.w1h,cmd.w1[31:16]} ||
                   (used[0] && |{cmd.w2h,cmd.w2[31:16]}) ||
                   (used[1] && |{cmd.w3h,cmd.w3[31:16]});
  wire [1:0] finished, bad;
  for (genvar p=0; p<2; p++) begin : g_scan
    // Only a later read of an earlier write is illegal. A reduction reads
    // the entire row before writing. A row scalar is used through its last column.
    wire row_bcast = p == 1 && mode == B_ROW;
    wire [15:0] stride = p == 0 ? cmd.w5[31:16] :
                         mode == B_COL ? 16'd0 : cmd.w6[15:0];
    logic [15:0] sr, dr;
    logic [16:0] src, dst;
    wire [17:0] se = {1'b0,src} + (row_bcast ? 18'd1 : {2'b0,cols});
    wire [17:0] de = {1'b0,dst} + {2'b0,width_d};
    wire read_live = used[p] && sr < rows;
    wire write_live = dr < rows;
    wire overlap = read_live && write_live && {1'b0,dst} < se && {1'b0,src} < de;
    wire same_row_late = !reduce && (row_bcast ? de > {1'b0,src}+1 : dst > src);
    assign bad[p] = (read_live && 32'(se) > WORDS) || (write_live && 32'(de) > WORDS) ||
                    (overlap && (dr < sr || (dr == sr && same_row_late)));
    // sr >= dr while both cursors are live. Drop a destination only when
    // even the earliest remaining source cannot intersect it.
    wire step_s = read_live && (!write_live || sr == dr || de > {1'b0,src});
    wire step_d = write_live && (!read_live || de <= {1'b0,src} ||
                  (step_s && (sr == rows-1'b1 || de <= {1'b0,src}+{2'b0,stride})));
    assign finished[p] = (!read_live || (step_s && sr == rows-1'b1)) &&
                         (!write_live || (step_d && dr == rows-1'b1));
    always_ff @(posedge clk) begin
      if (load) begin
        sr <= '0;
        dr <= '0;
        src <= {1'b0, (p == 0 ? incoming.w2[15:0] : incoming.w3[15:0])};
        dst <= {1'b0, incoming.w1[15:0]};
      end else if (!rst && check && !finished[p]) begin
        if (step_s) begin
          sr <= sr + 1'b1;
          src <= src + {1'b0,stride};
        end
        if (step_d) begin
          dr <= dr + 1'b1;
          dst <= dst + {1'b0,drs};
        end
      end
    end
  end
  always_comb begin
    fault = ERR_NONE;
    if (invalid) fault = ERR_CONFIG;
    else if (!empty && (high_addr || |bad)) fault = ERR_RANGE;
  end
  assign complete = empty || fault != ERR_NONE || &finished;
endmodule
`default_nettype wire
