`include "hsa_defines.svh"
`default_nettype none
// HSA quant | B 版 QACT 与 QST，默认空壳仅作结构检查
// Spec: 架构 v2 §4、§8，QUANT 模块 Spec 接口与参数章节
// Reference: third_party/opentpu/rtl/vpu/otpu_quant.sv
// Neighbors: seq, zcu102_shell, tmem, actram, dma, mem_frontend, mxu, vpu. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_quant import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1
) (
  input  wire clk,
  input  wire rst,
  // 命令 start/rdy，MM go 单独释放
  input  wire hsa_types_pkg::cmd_t quant_cmd,
  input  wire quant_start,
  // 执行单元接受能力与完成
  output logic quant_rdy,
  output logic quant_done,
  output hsa_types_pkg::error_t quant_err,
  // 核域性能快照，P0 暂不统计
  output hsa_types_pkg::perf_t quant_perf,
  // TMEM P2，低 lane 在低位，32 位字地址
  output logic [C.ULANES-1:0] q_ren,
  output logic [C.ULANES*32-1:0] q_raddr,
  output logic [C.LANES-1:0] q_rben,
  output logic [C.LANES*32-1:0] q_rbad,
  // TMEM P2，低 lane 在低位，32 位字地址，定拍返回
  input  wire [C.ULANES*32-1:0] q_rdata,
  // TMEM P5，低 lane 在低位，32 位字地址
  output logic q3_ren,
  output logic [1*32-1:0] q3_raddr,
  // TMEM P5，低 lane 在低位，32 位字地址，定拍返回
  input  wire [1*32-1:0] q3_rdata,
  // TMEM P6，低 lane 在低位，32 位字地址
  output logic [C.ULANES-1:0] q2_ren,
  output logic [C.ULANES*32-1:0] q2_raddr,
  output logic [C.LANES-1:0] q2_rben,
  output logic [C.LANES*32-1:0] q2_rbad,
  // TMEM P6，低 lane 在低位，32 位字地址，定拍返回
  input  wire [C.ULANES*32-1:0] q2_rdata,
  // 整组授权 G4
  input  wire quant_gnt,
  // A8 元素写掩码，64 位尺度独立写
  output logic [C.ULANES*C.QUANT_PW-1:0] act_we,
  output logic [8-1:0] act_row,
  output logic [32-1:0] act_idx,
  output logic [C.ULANES*C.QUANT_PW*8-1:0] act_data,
  output logic act_swe,
  output logic [8-1:0] act_srow,
  output logic [16-1:0] act_sblk,
  output logic [64-1:0] act_sdata,
  output logic act_dup,
  output logic [8-1:0] act_off,
  // QONCE 写口互斥
  output logic act_busy,
  // QST 字地址、逐字节使能
  output logic sw_want,
  output logic sw_hold,
  output logic sw_req,
  output logic sw_we,
  output logic [C.AW-1:0] sw_addr,
  output logic [32*C.QUANT_SWW-1:0] sw_wdata,
  output logic [4*C.QUANT_SWW-1:0] sw_be,
  // 写接受与全局写空
  input  wire sw_rdy,
  // FRZ-001/006: QST 末写后等全局排空；QACT 的 done 与 ACT 实际落 RAM 分开。
  input  wire sw_wr_idle,
  // 候选直通，停顿时保持完整载荷
  input  wire mxu_fwd_valid,
  input  wire [C.ULANES*32-1:0] mxu_fwd_data,
  input  wire [C.ULANES-1:0] mxu_fwd_mask,
  input  wire [8-1:0] mxu_fwd_row,
  input  wire [16-1:0] mxu_fwd_blk,
  input  wire [32-1:0] mxu_fwd_dst,
  input  wire mxu_fwd_first,
  input  wire mxu_fwd_last,
  input  wire hsa_types_pkg::tag_t mxu_fwd_tag,
  // 仅 Q_SOURCE 选中源可见 ready
  output logic mxu_fwd_ready,
  // 候选直通，停顿时保持完整载荷
  input  wire vpu_fwd_valid,
  input  wire [C.LANES*32-1:0] vpu_fwd_data,
  input  wire [C.LANES-1:0] vpu_fwd_mask,
  input  wire [8-1:0] vpu_fwd_row,
  input  wire [16-1:0] vpu_fwd_blk,
  input  wire [32-1:0] vpu_fwd_dst,
  input  wire vpu_fwd_first,
  input  wire vpu_fwd_last,
  input  wire hsa_types_pkg::tag_t vpu_fwd_tag,
  // 仅 Q_SOURCE 选中源可见 ready
  output logic vpu_fwd_ready
);

  localparam int QG = 4*C.ACT_BLOCKS>C.TMEM_WORDS/C.D ? 4*C.ACT_BLOCKS : C.TMEM_WORDS/C.D;
  localparam int Q_GR = QG<=8 ? 8 : 1<<bits_for(QG);
  localparam int VARIANT = C.HSA_QUANT_VARIANT;
  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign quant_rdy = '0;
    assign quant_done = '0;
    assign quant_err = hsa_types_pkg::ERR_NONE;
    assign quant_perf = '0;
    assign q_ren = '0;
    assign q_raddr = '0;
    assign q_rben = '0;
    assign q_rbad = '0;
    assign q3_ren = '0;
    assign q3_raddr = '0;
    assign q2_ren = '0;
    assign q2_raddr = '0;
    assign q2_rben = '0;
    assign q2_rbad = '0;
    assign act_we = '0;
    assign act_row = '0;
    assign act_idx = '0;
    assign act_data = '0;
    assign act_swe = '0;
    assign act_srow = '0;
    assign act_sblk = '0;
    assign act_sdata = '0;
    assign act_dup = '0;
    assign act_off = '0;
    assign act_busy = '0;
    assign sw_want = '0;
    assign sw_hold = '0;
    assign sw_req = '0;
    assign sw_we = '0;
    assign sw_addr = '0;
    assign sw_wdata = '0;
    assign sw_be = '0;
    assign mxu_fwd_ready = '0;
    assign vpu_fwd_ready = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_quant_reference");
  end else if (VARIANT == 1) begin : g_base
    // P0 仅开放 TMEM 输入、A8 及线性 QST。候选能力不能悄悄回落。
    if (C.Q_SOURCE!=0 || C.QONCE!=0 || C.QUANT_SPLIT!=0 ||
        C.SUBBLOCK!=32 || C.ACT_PUBLISH!=0 || C.ACT_DUP!=0 || C.SCALE_STORE!=0) begin : g_bad_base
      $error("HSA_CFG_quant_base");
    end

    localparam int V = C.ULANES*32;
    localparam int SW = 32*C.QUANT_SWW;
    localparam int TW = bits_for(C.TMEM_WORDS);
    otpu_pkg::cmd_t cmd;
    // SEQ 已解析基址。这里映射命令字段，不解释原始指令的 w0。
    always_comb begin
      cmd.op = quant_cmd.op;
      cmd.flags = quant_cmd.flags;
      cmd.lg = quant_cmd.lg;
      cmd.w1h = quant_cmd.w1h;
      cmd.w2h = quant_cmd.w2h;
      cmd.w3h = quant_cmd.w3h;
      cmd.w1 = quant_cmd.w1;
      cmd.w2 = quant_cmd.w2;
      cmd.w3 = quant_cmd.w3;
      cmd.w4 = quant_cmd.w4;
      cmd.w5 = quant_cmd.w5;
      cmd.w6 = quant_cmd.w6;
      cmd.w7 = quant_cmd.w7;
    end

    // FRZ-003: 原核 busy 在最后一次 ACT 写时已撤销，保持预约到 done 采样沿。
    logic active, core_rdy, core_done;
    hsa_types_pkg::error_t issue_err, saved_err;
    wire is_store = cmd.op == hsa_isa_pkg::OP_QST;
    wire [15:0] rows = is_store ? cmd.w4[15:0] : {8'b0,cmd.w2[7:0]};
    wire [15:0] kb = is_store ? cmd.w4[31:16] : cmd.w2[31:16];
    wire [31:0] stride = is_store ? cmd.w5 : cmd.w3;
    wire [31:0] cols = 32'(kb)*C.D;
    // 先检查高位，再以足够宽度计算最后一行的末端（开区间）。
    localparam logic [32:0] TM_END = 33'(C.TMEM_WORDS);
    wire [15:0] last_row = rows-16'd1;
    wire [32:0] span = last_row*stride[TW-1:0] + 33'(cols);
    always_comb begin
      issue_err = hsa_types_pkg::ERR_NONE;
      if ((!is_store && cmd.op!=hsa_isa_pkg::OP_QACT) ||
          (is_store ? (|cmd.flags[7:2] || (cmd.flags[1] && !cmd.flags[0])) :
                      (|cmd.flags[7:4])))
        issue_err = hsa_types_pkg::ERR_CONFIG;
      else if (rows==0 || kb==0 || |{cmd.w1h,cmd.w2h,cmd.w3h} ||
               (rows>1 && stride>=C.TMEM_WORDS) ||
               33'(cmd.w1)+span>TM_END ||
               (is_store && (cmd.w3[1:0]!=0 || cmd.w7==0)) ||
               (!is_store && (32'(rows)>C.ACT_ROWS ||
                32'(cmd.w2[15:8])+32'(kb)>C.ACT_BLOCKS ||
                (cmd.flags[3] && 2*32'(rows)>C.MCOLS) ||
                (cmd.flags[1] && 33'(cmd.w4)+33'(cols)>TM_END) ||
                (cmd.flags[2] && 33'(cmd.w5)+33'(rows)>TM_END))))
        issue_err = hsa_types_pkg::ERR_RANGE;
    end
    assign quant_rdy = !rst && !active && core_rdy;
    wire accept = quant_start && quant_rdy;
    wire launch = accept && issue_err==hsa_types_pkg::ERR_NONE;
    assign quant_done = !rst && active && (core_done || saved_err!=hsa_types_pkg::ERR_NONE);
    assign quant_err = quant_done ? saved_err : hsa_types_pkg::ERR_NONE;
    always_ff @(posedge clk) begin
      if (rst) begin
        active <= 1'b0;
        saved_err <= hsa_types_pkg::ERR_NONE;
      end else if (accept) begin
        active <= 1'b1;
        saved_err <= issue_err;
      end else if (quant_done) active <= 1'b0;
    end

    // SW 暂存可同拍送出旧笔并接收新笔。末笔未离开暂存时，禁止原核确认排空。
    logic want, hold, req, wr, valid;
    logic [C.AW-1:0] addr;
    logic [SW-1:0] data;
    logic [SW/8-1:0] be;
    wire room = !valid || sw_rdy;
    wire can_step = !rst && !hold && (!want || room);
    assign sw_want = !rst && (want || valid);
    assign sw_hold = !rst && hold;
    assign sw_req = !rst && valid;
    assign sw_we = sw_req;
    always_ff @(posedge clk) begin
      if (rst) valid <= 1'b0;
      else if (room) begin
        valid <= req && wr;
        if (req && wr) begin
          sw_addr <= addr;
          sw_wdata <= data;
          sw_be <= be;
        end
      end
    end

    // G4 整组读取。写端停顿时不发新读。没有待读的计算拍不依赖空闲授权。
    logic [C.ULANES-1:0] ren, ren2;
    logic [C.LANES-1:0] ben, ben2;
    logic ren3;
    wire reading = (|ren) || (|ren2) || ren3;
    wire step = can_step && (!reading || quant_gnt);
    assign q_ren = can_step ? ren : '0;
    assign q2_ren = can_step ? ren2 : '0;
    assign q3_ren = can_step && ren3;
    assign q_rben = can_step ? ben : '0;
    assign q2_rben = can_step ? ben2 : '0;

    // FRZ-005: grant 后一拍数据必到。若此拍冻结，只保存一次，恢复时配原标签。
    logic returning, held;
    logic [2*V+31:0] saved_data;
    wire [2*V+31:0] incoming = {q3_rdata,q2_rdata,q_rdata};
    wire [2*V+31:0] response = held ? saved_data : incoming;
    always_ff @(posedge clk) begin
      if (rst) begin
        returning <= 1'b0;
        held <= 1'b0;
      end else begin
        returning <= step && reading;
        if (step) held <= 1'b0;
        else if (returning) begin
          held <= 1'b1;
          saved_data <= incoming;
        end
      end
    end

    logic unused_pf_u;
    logic [31:0] unused_pf_frz;
    otpu_quant #(
      .D(C.D), .LANES(C.ULANES), .TLANES(C.LANES), .GR(Q_GR),
      .XD(C.QUANT_XD), .R1(C.QUANT_R1!=0), .PW(C.QUANT_PW),
      .SWW(C.QUANT_SWW), .QSTB(C.QUANT_QSTB!=0), .WG(C.WG), .AW(C.AW),
      .QONCE(1'b0), .SPLIT(1'b0), .QHL(1'b0), .QSTHL(1'b0)
    ) u_quant (
      .clk(clk), .rst(rst), .start(launch), .cmd(cmd),
      .rdy(core_rdy), .done(core_done), .gnt(step),
      .t_ren(ren), .t_raddr(q_raddr), .t_rben(ben), .t_rbad(q_rbad),
      .t_ren2(ren2), .t_raddr2(q2_raddr), .t_rben2(ben2), .t_rbad2(q2_rbad),
      .t_ren3(ren3), .t_raddr3(q3_raddr),
      .t_rdata(response[0 +: V]), .t_rdata2(response[V +: V]),
      .t_rdata3(response[2*V +: 32]),
      .act_we(act_we), .act_row(act_row), .act_idx(act_idx), .act_data(act_data),
      .act_dup(act_dup), .act_off(act_off), .act_wv(act_busy),
      .asc_we(act_swe), .asc_row(act_srow), .asc_blk(act_sblk), .asc_data(act_sdata),
      .a_want(want), .a_hold(hold), .a_req(req), .a_we(wr), .a_rdy(room),
      .a_addr(addr), .a_wdata(data), .a_be(be), .wr_idle(sw_wr_idle && !valid),
      .pf_u(unused_pf_u), .pf_frz(unused_pf_frz)
    );
    assign mxu_fwd_ready = 1'b0;
    assign vpu_fwd_ready = 1'b0;
    assign quant_perf = '0;
  end else begin : g_experiment
    $error("HSA_MISSING_quant_experiment");
  end
endmodule
`default_nettype wire
