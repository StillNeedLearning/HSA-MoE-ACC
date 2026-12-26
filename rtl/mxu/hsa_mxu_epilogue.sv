// MXU Spec §4.1–4.2 | 串行 drain 使用的定长流水线，每列一个结果。
// 参考 FeSens/openTPU otpu_mx_lane (Apache-2.0)，共用 otpu_fp 逐级函数。
// i48→FP32 RNE，先乘 Sw，再乘 Sa×2^-16，最后加已舍入的 old×alpha。
// 无内部停顿；外层保证结果槽可用才 fire。valid 清空隔离未复位数据。
`default_nettype none
module hsa_mxu_epilogue
  import otpu_fp::*;
(
  input  wire logic clk,
  input  wire logic rst,
  input  wire logic fire,
  input  wire logic [47:0] raw,
  input  wire logic [31:0] sw, sa, old, alpha,
  input  wire logic acc, ascale, // 保持至 valid
  output logic [31:0] result,
  output logic valid
);
  logic [11:0] v;
  logic [47:0] magnitude, norm;
  logic [5:0] zeros;
  logic sign;
  logic [31:0] cast_fp, scaled, prior, y;
  fmul_mid_t mul_w, mul_a, mul_old, mul_sa;
  f32_t sa16;
  fadd_p1_t add1;
  fadd_p2_t add2;
  fadd_nm_t add3;

  // 使用上游 lzc32，分两拍完成取绝对值及首一检测。
  wire [5:0] count = (magnitude[47:16]!=0) ? lzc32(magnitude[47:16])
                                              : 6'd32+lzc32({magnitude[15:0],16'd0});
  wire round_up = norm[23] && (norm[24] || (|norm[22:0]));
  wire [24:0] rounded = {1'b0,norm[47:24]} + {24'b0,round_up};
  wire [7:0] exponent = 8'd174 - {2'b00,zeros} + {7'd0,rounded[24]};

  always_ff @(posedge clk) begin
    v <= rst ? '0 : {v[10:0],fire};
    if (fire) begin
      magnitude <= raw[47] ? -raw : raw;
      sign <= raw[47];
      mul_sa  <= fp_mul_s1(sa,32'h37800000);
      mul_old <= fp_mul_s1(old,alpha);
    end
    if (v[0]) begin
      zeros <= count;
      sa16 <= fp_mul_s2(mul_sa);
      prior <= ascale ? fp_mul_s2(mul_old) : old;
    end
    if (v[1]) norm <= magnitude << zeros;
    if (v[2]) cast_fp <= (norm=='0) ? F_ZERO : {sign,exponent,rounded[22:0]};
    if (v[3]) mul_w <= fp_mul_s1(cast_fp,sw);
    if (v[4]) scaled <= fp_mul_s2(mul_w);
    if (v[5]) mul_a <= fp_mul_s1(scaled,sa16);
    if (v[6]) y <= fp_mul_s2(mul_a);
    if (v[7]) add1 <= fp_add_s1(prior,y);
    if (v[8]) add2 <= fp_add_s2(add1);
    if (v[9]) add3 <= fp_add_s3(add2);
    if (v[10]) result <= acc ? fp_add_s4(add3) : y;
  end
  assign valid = v[11];
`ifndef SYNTHESIS
  // 本实现共用数据寄存器，下一笔不能穿过上一笔。
  always_ff @(posedge clk) if (!rst && fire && (|v))
    $fatal(1,"overlapping MXU epilogues");
`endif
endmodule
`default_nettype wire
