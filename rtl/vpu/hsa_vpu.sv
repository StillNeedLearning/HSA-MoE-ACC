`include "hsa_defines.svh"
`default_nettype none
// HSA VPU | B W8 基线。默认空壳不接收事务。
// Spec: 架构 v2 §4、§8，VPU 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/vpu/otpu_vpu.sv
// Neighbors: seq, zcu102_shell, tmem, dma, quant. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_vpu import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1,
  // Local opt-in for Qwen routing. The frozen B W8 mask is unchanged.
  parameter bit ENABLE_ARGMAX = 1'b0,
  parameter bit ENABLE_RMAX = 1'b0,
  parameter int LONG_LANES = C.VPU_CL
) (
  input  wire logic clk,
  input  wire logic rst,
  // 命令 start/rdy，MM go 单独释放
  input  wire hsa_types_pkg::cmd_t vpu_cmd,
  // FRZ-003/005: B 单元一笔，VA/VB 配对消费，末写提交后 done。
  input  wire logic vpu_start,
  // 执行单元接受能力与完成
  output logic vpu_rdy,
  output logic vpu_done,
  output hsa_types_pkg::error_t vpu_err,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t vpu_perf,
  // TMEM P3，低 lane 在低位，32 位字地址
  output logic [C.LANES-1:0] va_ren,
  output logic [C.LANES*32-1:0] va_raddr,
  output logic [C.LANES-1:0] va_rben,
  output logic [C.LANES*32-1:0] va_rbad,
  // TMEM P3，低 lane 在低位，32 位字地址，定拍返回
  input  wire logic [C.LANES*32-1:0] va_rdata,
  // TMEM P4，低 lane 在低位，32 位字地址
  output logic [C.LANES-1:0] vb_ren,
  output logic [C.LANES*32-1:0] vb_raddr,
  output logic [C.LANES-1:0] vb_rben,
  output logic [C.LANES*32-1:0] vb_rbad,
  // TMEM P4，低 lane 在低位，32 位字地址，定拍返回
  input  wire logic [C.LANES*32-1:0] vb_rdata,
  // TMEM W3，按 lane 提交
  output logic [C.LANES-1:0] v_wen,
  output logic [C.LANES*32-1:0] v_waddr,
  output logic [C.LANES*32-1:0] v_wdata,
  // 整组授权 G2
  input  wire logic vpu_gnt,
  // VA/VB 任一重放即保持
  input  wire logic v_rhold,
  // VPU 消费读返回
  output logic v_ren,
  // 可选共享 SE，SR=1
  input  wire logic ss_req,
  input  wire hsa_types_pkg::ss_cfg_t ss_cfg,
  input  wire logic ss_pe,
  input  wire logic ss_in_v,
  input  wire logic [C.LANES*32-1:0] ss_in_d,
  input  wire logic [3-1:0] ss_fk,
  input  wire logic [5-1:0] ss_fi,
  input  wire logic [C.LANES*32-1:0] ss_fd,
  // SE 返回
  output logic ss_gnt,
  output logic ss_y_v,
  output logic [C.LANES*32-1:0] ss_y_d,
  output logic ss_o_v,
  output logic [32-1:0] ss_o_d,
  // 候选直通，停顿时保持完整载荷
  output logic vpu_fwd_valid,
  output logic [C.LANES*32-1:0] vpu_fwd_data,
  output logic [C.LANES-1:0] vpu_fwd_mask,
  output logic [8-1:0] vpu_fwd_row,
  output logic [16-1:0] vpu_fwd_blk,
  output logic [32-1:0] vpu_fwd_dst,
  output logic vpu_fwd_first,
  output logic vpu_fwd_last,
  output hsa_types_pkg::tag_t vpu_fwd_tag,
  // 仅 Q_SOURCE 选中源可见 ready
  input  wire logic vpu_fwd_ready
);

  localparam bit WBUF = arb_mask(C);
  localparam int VEC_BITS = C.LANES*32;
  localparam int RL = 64/C.LANES;
  localparam int VARIANT = C.HSA_VPU_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign vpu_rdy = '0;
    assign vpu_done = '0;
    assign vpu_err = hsa_types_pkg::ERR_NONE;
    assign vpu_perf = '0;
    assign va_ren = '0;
    assign va_raddr = '0;
    assign va_rben = '0;
    assign va_rbad = '0;
    assign vb_ren = '0;
    assign vb_raddr = '0;
    assign vb_rben = '0;
    assign vb_rbad = '0;
    assign v_wen = '0;
    assign v_waddr = '0;
    assign v_wdata = '0;
    assign v_ren = '0;
    assign ss_gnt = '0;
    assign ss_y_v = '0;
    assign ss_y_d = '0;
    assign ss_o_v = '0;
    assign ss_o_d = '0;
    assign vpu_fwd_valid = '0;
    assign vpu_fwd_data = '0;
    assign vpu_fwd_mask = '0;
    assign vpu_fwd_row = '0;
    assign vpu_fwd_blk = '0;
    assign vpu_fwd_dst = '0;
    assign vpu_fwd_first = '0;
    assign vpu_fwd_last = '0;
    assign vpu_fwd_tag = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_vpu_reference");
  end else if (VARIANT == 1) begin : g_base
    if (PROFILE != PROFILE_B || !WBUF || C.DSTEP != 0 || C.V_FWD != 0 ||
        C.C8_STANDALONE != 0 || C.VPU_SIG != 0 || C.VPU_FSUM != 0 ||
        C.VPU_MAC != 0 || C.OUTER != 0 || C.VPU_OUTER1 != 0) begin : g_bad_base
      $error("HSA_CFG_vpu_base_requires_B_W8");
    end

    // FRZ-003: hide the upstream second queue entry until retirement.
    typedef enum logic [1:0] {IDLE, CHECK, EXECUTE, RESPOND} state_t;
    state_t state;
    hsa_types_pkg::cmd_t saved;
    hsa_types_pkg::error_t fault, response;
    wire checked;
    wire core_ready, core_done;
    if (LONG_LANES != 1 && LONG_LANES != 2) begin : g_bad_lanes
      $error("HSA_CFG_vpu_long_lanes");
    end
    wire accept = vpu_start && vpu_rdy;
    wire empty = saved.w4[15:0] == 0 || saved.w4[31:16] == 0;
    wire dispatch = !rst && state == CHECK && checked && !empty &&
                    fault == hsa_types_pkg::ERR_NONE && core_ready;
    assign vpu_rdy = !rst && state == IDLE && core_ready;
    assign vpu_done = !rst && (state == RESPOND || (state == EXECUTE && core_done));
    assign vpu_err = (vpu_done && state == RESPOND) ? response : hsa_types_pkg::ERR_NONE;
    hsa_vpu_check #(.WORDS(C.TMEM_WORDS), .ENABLE_ARGMAX(ENABLE_ARGMAX),
                    .ENABLE_RMAX(ENABLE_RMAX)) u_check (
      .clk, .rst, .load(accept), .check(state == CHECK), .incoming(vpu_cmd),
      .cmd(saved), .complete(checked), .fault(fault)
    );
    always_ff @(posedge clk) begin
      if (rst) begin
        state <= IDLE;
        response <= hsa_types_pkg::ERR_NONE;
      end else begin
        case (state)
          IDLE: if (accept) begin
            saved <= vpu_cmd;
            state <= CHECK;
          end
          CHECK: if (checked) begin
            if (empty || fault != hsa_types_pkg::ERR_NONE) begin
              response <= fault;
              state <= RESPOND;
            end else if (core_ready) state <= EXECUTE;
          end
          EXECUTE: if (core_done) state <= IDLE;
          RESPOND: state <= IDLE;
        endcase
      end
    end

    // Same packed command ABI (including high address nibbles).
    otpu_pkg::cmd_t core_cmd;
    assign core_cmd = saved;
    wire [31:0] unused_in [C.LANES];
    wire [31:0] unused_out [C.LANES];
    wire unused_pf_u, unused_ss_gnt, unused_ss_y_v, unused_ss_o_v;
    wire [31:0] unused_pf_frz, unused_ss_o_d;
    for (genvar l=0; l<C.LANES; l++) begin : g_idle_stream
      assign unused_in[l] = '0;
    end
    // FRZ-005: WBUF retires on pop of the final write, never on enqueue.
    otpu_vpu #(.LANES(C.LANES), .CL(LONG_LANES), .WBUF(WBUF),
               .HAS_SE(1'b0), .OUTER(1'b0)) u_vpu (
      .clk, .rst, .start(dispatch), .cmd(core_cmd),
      .rdy(core_ready), .done(core_done), .gnt(vpu_gnt), .ren(v_ren),
      .rhold(v_rhold), .fol(1'b0), .fol_top(32'b0), .fol_done(1'b0),
      .ta_en(va_ren), .ta_addr(va_raddr), .ta_data(va_rdata),
      .ta_ben(va_rben), .ta_bad(va_rbad),
      .tb_en(vb_ren), .tb_addr(vb_raddr), .tb_data(vb_rdata),
      .tb_ben(vb_rben), .tb_bad(vb_rbad),
      .tw_en(v_wen), .tw_addr(v_waddr), .tw_data(v_wdata),
      .pf_u(unused_pf_u), .pf_frz(unused_pf_frz), .ss_req(1'b0),
      .ss_gnt(unused_ss_gnt), .ss_cfg('0),
      .ss_pe(1'b0), .ss_in_v(1'b0), .ss_in_d(unused_in),
      .ss_fk(3'b0), .ss_fi(5'b0), .ss_fd(unused_in),
      .ss_y_v(unused_ss_y_v), .ss_y_d(unused_out),
      .ss_o_v(unused_ss_o_v), .ss_o_d(unused_ss_o_d)
    );
    // Shell snapshots these cumulative counts after the run drains. A stalled
    // write and a lost read on one edge count as one wait cycle.
    hsa_types_pkg::perf_t counters;
    always_ff @(posedge clk) begin
      if (rst) counters <= '0;
      else begin
        if (state != IDLE) counters.busy_cycles <= counters.busy_cycles + 64'd1;
        if (state == EXECUTE && ((|v_wen && !vpu_gnt) || v_rhold))
          counters.stall_cycles <= counters.stall_cycles + 64'd1;
        if (vpu_done) begin
          counters.valid <= 1'b1;
          if (vpu_err == hsa_types_pkg::ERR_NONE)
            counters.commits <= counters.commits + 64'd1;
        end
      end
    end
    assign vpu_perf = counters;
    assign ss_gnt = '0;
    assign ss_y_v = '0;
    assign ss_y_d = '0;
    assign ss_o_v = '0;
    assign ss_o_d = '0;
    assign vpu_fwd_valid = '0;
    assign vpu_fwd_data = '0;
    assign vpu_fwd_mask = '0;
    assign vpu_fwd_row = '0;
    assign vpu_fwd_blk = '0;
    assign vpu_fwd_dst = '0;
    assign vpu_fwd_first = '0;
    assign vpu_fwd_last = '0;
    assign vpu_fwd_tag = '0;
  end else begin : g_experiment
    $error("HSA_MISSING_vpu_experiment");
  end
endmodule
`default_nettype wire
