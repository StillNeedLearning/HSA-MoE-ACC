// MXU Spec §4, §11 · signed W8 × A8, exact 16-bit product.
// 原始时序参考 third_party/opentpu/rtl/tech/generic/otpu_tech_dsp.sv 的 otpu_pe.M。
// en=1 的上升沿采样，一级流水，II=1。停顿时保持。无数据复位，调用方清 valid。
`default_nettype none
module hsa_mxu_mul_wrapper (
  input  wire                clk,
  input  wire                en,
  input  wire  signed [7:0]  a,
  input  wire  signed [7:0]  b,
  output logic signed [15:0] p
);
`ifdef HSA_MXU_USE_VIVADO_IP
  // 必须使用同目录 create_mxu_ip.tcl 的参数生成，禁止用仿真占位模块。
  hsa_mxu_mult8_ip u_mult (
    .CLK (clk),
    .CE  (en),
    .A   (a),
    .B   (b),
    .P   (p)
  );
`else
  always_ff @(posedge clk) begin
    if (en) p <= a * b;
  end
`endif
endmodule
`default_nettype wire
