`include "hsa_defines.svh"
// Vivado 2018.3 applies nettype none to the frozen input logic declarations.
// Keep port text unchanged and strict implicit-net checking in simulation.
`ifdef SYNTHESIS
`default_nettype wire
`else
`default_nettype none
`endif
// HSA Shell: conservative common-clock CSR and 512/128-bit AXI bridge.
// Spec: 架构 v2 §4、§8
// Reference: third_party/opentpu/rtl/shell/otpu_board.sv
// Neighbors: seq, dma, mxu, quant, vpu, tmem, actram, mem_frontend, ext. clk 上升沿，rst 同步高有效，AXI 独立域另列。
module hsa_zcu102_shell import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE),
  parameter bit HSA_SCAFFOLD = 1'b1,
  parameter int VARIANT = 0,
  parameter bit COMMON_CLOCK = 1'b1,
  parameter logic [39:0] DDR_BASE = 40'h0020000000,
  parameter logic [39:0] CHANNEL_BYTES = 40'h0020000000,
  parameter int MAX_OUTSTANDING = 4
) (
  input  logic clk,
  input  logic rst,
  // ARG0 在低位，RUN 前稳定
  // FRZ-008: 清旧事务、核验映像后单拍 RUN；停止后排空，禁止旧响应跨轮。
  output logic run,
  output logic stop_req,
  output logic clear_req,
  output logic [8*32-1:0] rinit,
  output logic ic_inv,
  output logic [32-1:0] ic_base,
  output logic [32-1:0] ic_n,
  // 核状态与 CHAIN，halted 不表示写排空
  input  logic halted,
  input  hsa_types_pkg::error_t seq_error,
  input  logic [32-1:0] icount,
  input  logic chain_req,
  input  logic [C.AW-1:0] chain_addr,
  input  logic [32-1:0] chain_n,
  input  logic ic_busy,
  // 核域性能快照，空壳 valid=0
  input  hsa_types_pkg::perf_t seq_perf,
  input  hsa_types_pkg::perf_t dma_perf,
  input  hsa_types_pkg::perf_t mxu_perf,
  input  hsa_types_pkg::perf_t quant_perf,
  input  hsa_types_pkg::perf_t vpu_perf,
  input  hsa_types_pkg::perf_t tmem_perf,
  input  hsa_types_pkg::perf_t actram_perf,
  input  hsa_types_pkg::perf_t mem_frontend_perf,
  // 原生口：命令与写数据独立，25 位行号，逐字节写掩码
  input  logic [C.NCH-1:0] n_cvalid,
  input  logic [C.NCH-1:0] n_cwe,
  input  logic [25*C.NCH-1:0] n_caddr,
  input  logic [C.NCH-1:0] n_wvalid,
  input  logic [C.NCH*C.CB*8-1:0] n_wdata,
  input  logic [C.NCH*C.CB-1:0] n_wmask,
  // 按通道顺序返回无 ready，写完按通道计数
  output logic [C.NCH-1:0] n_cready,
  output logic [C.NCH-1:0] n_wready,
  output logic [C.NCH-1:0] n_rvalid,
  output logic [C.NCH*C.CB*8-1:0] n_rdata,
  output logic [16*C.NCH-1:0] n_wdone,
  output logic [C.NCH-1:0] n_err,
  // LOAD 地址为逻辑字节，长度为指令条数
  output logic load_req,
  output logic [32-1:0] prog_addr,
  output logic [32-1:0] prog_n,
  // 核内装载、读写排空分开报告
  input  logic loading,
  input  logic rd_idle,
  input  logic wr_idle,
  // 所有来源停止发出且无待合并写
  input  logic frontend_idle,
  input  hsa_types_pkg::error_t frontend_error,
  // PS 控制与 HP 域，CDC 属 Shell
  input  logic ctrl_clk,
  input  logic ctrl_rst_n,
  input  logic hp_clk,
  input  logic hp_rst_n,
  // AXI 地址，字节单位
  input  logic s_axil_arvalid,
  input  logic [12-1:0] s_axil_araddr,
  input  logic [3-1:0] s_axil_arprot,
  // 地址接收
  output logic s_axil_arready,
  // AXI 地址，字节单位
  input  logic s_axil_awvalid,
  input  logic [12-1:0] s_axil_awaddr,
  input  logic [3-1:0] s_axil_awprot,
  // 地址接收
  output logic s_axil_awready,
  // AXI 写数据与响应接收
  input  logic s_axil_wvalid,
  input  logic [32-1:0] s_axil_wdata,
  input  logic [32/8-1:0] s_axil_wstrb,
  input  logic s_axil_bready,
  input  logic s_axil_rready,
  // AXI 写响应与读数据
  output logic s_axil_wready,
  output logic s_axil_bvalid,
  output logic [2-1:0] s_axil_bresp,
  output logic s_axil_rvalid,
  output logic [32-1:0] s_axil_rdata,
  output logic [2-1:0] s_axil_rresp,
  // AXI 地址，字节单位
  output logic m_hp0_arvalid,
  output logic [C.AXI_AW-1:0] m_hp0_araddr,
  output logic [3-1:0] m_hp0_arprot,
  output logic [8-1:0] m_hp0_arlen,
  output logic [3-1:0] m_hp0_arsize,
  output logic [2-1:0] m_hp0_arburst,
  output logic [4-1:0] m_hp0_arcache,
  output logic m_hp0_arlock,
  output logic [4-1:0] m_hp0_arqos,
  output logic [6-1:0] m_hp0_arid,
  // 地址接收
  input  logic m_hp0_arready,
  // AXI 地址，字节单位
  output logic m_hp0_awvalid,
  output logic [C.AXI_AW-1:0] m_hp0_awaddr,
  output logic [3-1:0] m_hp0_awprot,
  output logic [8-1:0] m_hp0_awlen,
  output logic [3-1:0] m_hp0_awsize,
  output logic [2-1:0] m_hp0_awburst,
  output logic [4-1:0] m_hp0_awcache,
  output logic m_hp0_awlock,
  output logic [4-1:0] m_hp0_awqos,
  output logic [6-1:0] m_hp0_awid,
  // 地址接收
  input  logic m_hp0_awready,
  // AXI 写数据与响应接收
  output logic m_hp0_wvalid,
  output logic [C.HP_BITS-1:0] m_hp0_wdata,
  output logic [C.HP_BITS/8-1:0] m_hp0_wstrb,
  output logic m_hp0_bready,
  output logic m_hp0_rready,
  output logic m_hp0_wlast,
  // AXI 写响应与读数据
  input  logic m_hp0_wready,
  input  logic m_hp0_bvalid,
  input  logic [2-1:0] m_hp0_bresp,
  input  logic m_hp0_rvalid,
  input  logic [C.HP_BITS-1:0] m_hp0_rdata,
  input  logic [2-1:0] m_hp0_rresp,
  input  logic [6-1:0] m_hp0_bid,
  input  logic [6-1:0] m_hp0_rid,
  input  logic m_hp0_rlast,
  // AXI 地址，字节单位
  output logic m_hp1_arvalid,
  output logic [C.AXI_AW-1:0] m_hp1_araddr,
  output logic [3-1:0] m_hp1_arprot,
  output logic [8-1:0] m_hp1_arlen,
  output logic [3-1:0] m_hp1_arsize,
  output logic [2-1:0] m_hp1_arburst,
  output logic [4-1:0] m_hp1_arcache,
  output logic m_hp1_arlock,
  output logic [4-1:0] m_hp1_arqos,
  output logic [6-1:0] m_hp1_arid,
  // 地址接收
  input  logic m_hp1_arready,
  // AXI 地址，字节单位
  output logic m_hp1_awvalid,
  output logic [C.AXI_AW-1:0] m_hp1_awaddr,
  output logic [3-1:0] m_hp1_awprot,
  output logic [8-1:0] m_hp1_awlen,
  output logic [3-1:0] m_hp1_awsize,
  output logic [2-1:0] m_hp1_awburst,
  output logic [4-1:0] m_hp1_awcache,
  output logic m_hp1_awlock,
  output logic [4-1:0] m_hp1_awqos,
  output logic [6-1:0] m_hp1_awid,
  // 地址接收
  input  logic m_hp1_awready,
  // AXI 写数据与响应接收
  output logic m_hp1_wvalid,
  output logic [C.HP_BITS-1:0] m_hp1_wdata,
  output logic [C.HP_BITS/8-1:0] m_hp1_wstrb,
  output logic m_hp1_bready,
  output logic m_hp1_rready,
  output logic m_hp1_wlast,
  // AXI 写响应与读数据
  input  logic m_hp1_wready,
  input  logic m_hp1_bvalid,
  input  logic [2-1:0] m_hp1_bresp,
  input  logic m_hp1_rvalid,
  input  logic [C.HP_BITS-1:0] m_hp1_rdata,
  input  logic [2-1:0] m_hp1_rresp,
  input  logic [6-1:0] m_hp1_bid,
  input  logic [6-1:0] m_hp1_rid,
  input  logic m_hp1_rlast
);

  hsa_contract #(.PROFILE(PROFILE), .C(C)) u_contract ();

  // TODO(HSA-SHELL): PS 对接、CDC 及地址转换。仅在下方替换对应实现分支。
  if (VARIANT < 0 || VARIANT > 2) begin : g_bad_variant
    $error("HSA_CFG_variant");
  end else if (HSA_SCAFFOLD) begin : g_stub
    assign run = '0;
    assign stop_req = '0;
    assign clear_req = '0;
    assign rinit = '0;
    assign ic_inv = '0;
    assign ic_base = '0;
    assign ic_n = '0;
    assign n_cready = '0;
    assign n_wready = '0;
    assign n_rvalid = '0;
    assign n_rdata = '0;
    assign n_wdone = '0;
    assign n_err = '0; // 每通道一个错误位
    assign load_req = '0;
    assign prog_addr = '0;
    assign prog_n = '0;
    assign s_axil_arready = '0;
    assign s_axil_awready = '0;
    assign s_axil_wready = '0;
    assign s_axil_bvalid = '0;
    assign s_axil_bresp = '0;
    assign s_axil_rvalid = '0;
    assign s_axil_rdata = '0;
    assign s_axil_rresp = '0;
    assign m_hp0_arvalid = '0;
    assign m_hp0_araddr = '0;
    assign m_hp0_arprot = '0;
    assign m_hp0_arlen = '0;
    assign m_hp0_arsize = '0;
    assign m_hp0_arburst = '0;
    assign m_hp0_arcache = '0;
    assign m_hp0_arlock = '0;
    assign m_hp0_arqos = '0;
    assign m_hp0_arid = '0;
    assign m_hp0_awvalid = '0;
    assign m_hp0_awaddr = '0;
    assign m_hp0_awprot = '0;
    assign m_hp0_awlen = '0;
    assign m_hp0_awsize = '0;
    assign m_hp0_awburst = '0;
    assign m_hp0_awcache = '0;
    assign m_hp0_awlock = '0;
    assign m_hp0_awqos = '0;
    assign m_hp0_awid = '0;
    assign m_hp0_wvalid = '0;
    assign m_hp0_wdata = '0;
    assign m_hp0_wstrb = '0;
    assign m_hp0_bready = '0;
    assign m_hp0_rready = '0;
    assign m_hp0_wlast = '0;
    assign m_hp1_arvalid = '0;
    assign m_hp1_araddr = '0;
    assign m_hp1_arprot = '0;
    assign m_hp1_arlen = '0;
    assign m_hp1_arsize = '0;
    assign m_hp1_arburst = '0;
    assign m_hp1_arcache = '0;
    assign m_hp1_arlock = '0;
    assign m_hp1_arqos = '0;
    assign m_hp1_arid = '0;
    assign m_hp1_awvalid = '0;
    assign m_hp1_awaddr = '0;
    assign m_hp1_awprot = '0;
    assign m_hp1_awlen = '0;
    assign m_hp1_awsize = '0;
    assign m_hp1_awburst = '0;
    assign m_hp1_awcache = '0;
    assign m_hp1_awlock = '0;
    assign m_hp1_awqos = '0;
    assign m_hp1_awid = '0;
    assign m_hp1_wvalid = '0;
    assign m_hp1_wdata = '0;
    assign m_hp1_wstrb = '0;
    assign m_hp1_bready = '0;
    assign m_hp1_rready = '0;
    assign m_hp1_wlast = '0;
  end else if (VARIANT == 0) begin : g_reference
    $error("HSA_MISSING_zcu102_shell_reference");
  end else if (VARIANT == 1 || VARIANT == 2) begin : g_base
    // This variant REQUIRES clk=ctrl_clk=hp_clk, not merely equal frequencies.
    // Future asynchronous integration must replace this boundary with AXI CDC,
    // reset handshakes and data FIFOs; independent multibit synchronizers are unsafe.
    if (!COMMON_CLOCK || C.NCH != 2 || C.CB != 64 || C.HP_BITS != 128 ||
        C.AXI_AW != 40 || C.HP_COUNT < 1 || C.HP_COUNT > 2 ||
        CHANNEL_BYTES < 64 || CHANNEL_BYTES[5:0] != 0 || DDR_BASE[5:0] != 0 ||
        ({1'b0, DDR_BASE} + 2*{1'b0, CHANNEL_BYTES}) > 41'h10000000000)
      begin : g_bad_geometry
        $error("HSA_CFG_shell_geometry_or_clock");
      end
    /* verilator lint_off UNUSEDSIGNAL */
    wire unused_abi = ^{ctrl_clk, hp_clk, s_axil_arprot, s_axil_awprot,
                       chain_addr, chain_n};
    /* verilator lint_on UNUSEDSIGNAL */
    localparam logic [31:0] SHELL_ID = 32'h48534131;
    logic reset_pending = 1'b1, draining = 1'b1, run_level = 1'b0;
    logic ctrl_error = 1'b0;
    logic aw_have = 1'b0, w_have = 1'b0;
    logic [11:0] wa = '0;
    logic [31:0] wd = '0;
    logic [3:0] ws = '0;
    logic [7:0] arg_written = '0;
    logic [7:0][31:0] args = '0;
    hsa_types_pkg::perf_t [7:0] live_perf, snap_perf;
    logic [1:0] cv = '0, dv = '0, cw = '0;
    logic [1:0][24:0] ca = '0;
    logic [1:0][511:0] data_buf = '0;
    logic [1:0][63:0] mask_buf = '0;
    logic [1:0][1:0] consume_c, consume_d, errors;
    logic [1:0][31:0] completed;
    logic [1:0][1:0] rv;
    logic [1:0][1023:0] read_data;
    logic [1:0] bridge_idle, write_idle;
    logic [1:0] arvalid, arready, awvalid, awready, wvalid, wready;
    logic [1:0] bvalid, bready, rvalid, rready, wlast, rlast;
    logic [1:0][39:0] araddr, awaddr;
    logic [1:0][127:0] wdata, rdata;
    logic [1:0][15:0] wstrb;
    logic [1:0][1:0] bresp, rresp;
    logic [1:0][5:0] bid, rid;
    wire reset_now = rst || !ctrl_rst_n || !hp_rst_n;
    wire fault = (|n_err) || ctrl_error || seq_error != hsa_types_pkg::ERR_NONE ||
                 frontend_error != hsa_types_pkg::ERR_NONE;
    wire commit = aw_have && w_have && !s_axil_bvalid && !reset_now;
    wire stop_write = commit && wa == 12'h008 && ws[0] && wd == 0;
    wire quiesce = reset_now || draining || fault || stop_write;
    wire calibrated = !reset_now && !reset_pending;
    wire all_idle = (&bridge_idle) && !(|cv) && !(|dv) && !(|n_rvalid) &&
                    rd_idle && wr_idle && frontend_idle && !loading && !ic_busy;
    wire fully_written = (&write_idle) && !(|(cv & cw)) && !(|dv) && wr_idle && frontend_idle &&
                         !(|n_wvalid) && !(|(n_cvalid & n_cwe));
    wire accept_native = !quiesce && (run_level || loading || ic_busy || load_req);
    wire [63:0] program_end = {32'd0, prog_addr} + ({32'd0, prog_n} << 5);
    wire program_ok = prog_n != 0 && prog_addr[4:0] == 0 &&
                      (C.ICACHE != 0 || prog_n <= 32'(C.IMEM_WORDS/8)) &&
                      program_end <= 2*{24'd0, CHANNEL_BYTES};
    assign live_perf = {mem_frontend_perf, actram_perf, tmem_perf, vpu_perf,
                        quant_perf, mxu_perf, dma_perf, seq_perf};
    assign rinit = args;
    assign n_err = errors[0] | errors[1];
    assign n_wdone = completed[0] | completed[1];
    assign n_rvalid = rv[0] | rv[1];
    assign n_rdata = read_data[0] | read_data[1];
    assign n_cready = {2{accept_native}} & ~cv;
    assign n_wready = {2{accept_native}} & ~dv;
    assign stop_req = quiesce;
    assign s_axil_awready = !aw_have && !s_axil_bvalid && !reset_now;
    assign s_axil_wready = !w_have && !s_axil_bvalid && !reset_now;
    assign s_axil_arready = !s_axil_rvalid && !reset_now;

    function automatic logic [31:0] merge_bytes(input logic [31:0] old_value,
                                               input logic [31:0] value,
                                               input logic [3:0] enables);
      logic [31:0] v;
      v = old_value;
      for (int b = 0; b < 4; b++)
        if (enables[b]) v[b*8 +: 8] = value[b*8 +: 8];
      return v;
    endfunction

    always_ff @(posedge clk) begin
      run <= 0;
      load_req <= 0;
      clear_req <= 0;
      ic_inv <= 0;
      if (reset_now) begin
        reset_pending <= 1;
        draining <= 1;
        run_level <= 0;
        aw_have <= 0;
        w_have <= 0;
        s_axil_bvalid <= 0;
        s_axil_rvalid <= 0;
        s_axil_bresp <= 0;
        s_axil_rresp <= 0;
        s_axil_rdata <= 0;
        args <= 0;
        arg_written <= 0;
        prog_addr <= 0;
        prog_n <= 0;
        ic_base <= 0;
        ic_n <= 0;
        snap_perf <= '0;
      end else begin
        if (draining && all_idle) begin
          draining <= 0;
          if (reset_pending) begin
            reset_pending <= 0;
            ctrl_error <= 0;
          end
        end
        if (fault) begin
          run_level <= 0;
          draining <= 1;
        end
        if (s_axil_bvalid && s_axil_bready) s_axil_bvalid <= 0;
        if (s_axil_rvalid && s_axil_rready) s_axil_rvalid <= 0;
        if (s_axil_awvalid && s_axil_awready) begin
          wa <= s_axil_awaddr;
          aw_have <= 1;
        end
        if (s_axil_wvalid && s_axil_wready) begin
          wd <= s_axil_wdata;
          ws <= s_axil_wstrb;
          w_have <= 1;
        end
        if (commit) begin
          aw_have <= 0;
          w_have <= 0;
          s_axil_bvalid <= 1;
          s_axil_bresp <= 0;
          if (wa[1:0] != 0) s_axil_bresp <= 2;
          else case (wa)
            12'h008: if (ws[0]) begin
              if (stop_write) begin
                run_level <= 0;
                draining <= 1;
              end else if (wd[31:3] != 0 ||
                           (wd[2:0] != 3'b001 && wd[2:0] != 3'b010 && wd[2:0] != 3'b100))
                s_axil_bresp <= 2;
              else if (wd[1]) begin
                if (!run_level && calibrated && !quiesce && all_idle && program_ok) begin
                  load_req <= 1;
                  ic_inv <= 1;
                  ic_base <= prog_addr;
                  ic_n <= prog_n;
                end else s_axil_bresp <= 2;
              end else if (wd[2]) begin
                if (!run_level && all_idle && !reset_pending) clear_req <= 1;
                else s_axil_bresp <= 2;
              end else if (!run_level && calibrated && !quiesce && all_idle && program_ok && (&arg_written)) begin
                run_level <= 1;
                run <= 1;
              end else if (!run_level) s_axil_bresp <= 2;
            end
            12'h010: if (!run_level && !loading && !ic_busy) prog_addr <= merge_bytes(prog_addr, wd, ws);
                       else s_axil_bresp <= 2;
            12'h014: if (!run_level && !loading && !ic_busy) prog_n <= merge_bytes(prog_n, wd, ws);
                       else s_axil_bresp <= 2;
            12'h080: if (ws[0] && wd[0]) snap_perf <= live_perf;
            default: begin
              if (wa >= 12'h060 && wa <= 12'h07c && !run_level && !loading && !ic_busy) begin
                args[wa[4:2]] <= merge_bytes(args[wa[4:2]], wd, ws);
                if (&ws) arg_written[wa[4:2]] <= 1;
              end else s_axil_bresp <= 2;
            end
          endcase
        end
        if (chain_req) ctrl_error <= 1; // CHAIN is frozen off in the first integration.
        if (s_axil_arvalid && s_axil_arready) begin
          s_axil_rvalid <= 1;
          s_axil_rresp <= 0;
          s_axil_rdata <= 0;
          if (s_axil_araddr[1:0] != 0) s_axil_rresp <= 2;
          else case (s_axil_araddr)
            12'h000: s_axil_rdata <= SHELL_ID;
            12'h004: s_axil_rdata <= 32'h00010000;
            12'h008: s_axil_rdata <= {31'd0, run_level};
            12'h00c: s_axil_rdata <= {24'd0, run_level, {2{calibrated}}, |n_err,
                                      fully_written, loading | ic_busy | load_req, fault, halted};
            12'h010: s_axil_rdata <= prog_addr;
            12'h014: s_axil_rdata <= prog_n;
            12'h020: s_axil_rdata <= icount;
            12'h040: s_axil_rdata <= {16'd0, 8'(C.HP_COUNT), 8'(C.HP_BITS)};
            12'h044: s_axil_rdata <= 32'h0000000f; // common clock, byte mask, ARG, snapshot
            default: begin
              if (s_axil_araddr >= 12'h060 && s_axil_araddr <= 12'h07c)
                s_axil_rdata <= args[s_axil_araddr[4:2]];
              else if (s_axil_araddr >= 12'h100 && s_axil_araddr < 12'h200) begin
                case (s_axil_araddr[4:0])
                  0: begin
                    if (s_axil_araddr == 12'h100) begin
                      snap_perf <= live_perf;
                      s_axil_rdata <= {31'd0, live_perf[0].valid};
                    end else s_axil_rdata <= {31'd0, snap_perf[s_axil_araddr[7:5]].valid};
                  end
                  4: s_axil_rdata <= snap_perf[s_axil_araddr[7:5]].busy_cycles[31:0];
                  8: s_axil_rdata <= snap_perf[s_axil_araddr[7:5]].busy_cycles[63:32];
                  12: s_axil_rdata <= snap_perf[s_axil_araddr[7:5]].stall_cycles[31:0];
                  16: s_axil_rdata <= snap_perf[s_axil_araddr[7:5]].stall_cycles[63:32];
                  20: s_axil_rdata <= snap_perf[s_axil_araddr[7:5]].commits[31:0];
                  24: s_axil_rdata <= snap_perf[s_axil_araddr[7:5]].commits[63:32];
                  default: s_axil_rresp <= 2;
                endcase
              end else s_axil_rresp <= 2;
            end
          endcase
        end
      end
    end

    always_ff @(posedge clk) begin
      for (int ch = 0; ch < 2; ch++) begin
        if (quiesce) begin cv[ch] <= 0; dv[ch] <= 0; end
        else begin
          if (n_cvalid[ch] && n_cready[ch]) begin
            cv[ch] <= 1;
            cw[ch] <= n_cwe[ch];
            ca[ch] <= n_caddr[ch*25 +: 25];
          end
          if (n_wvalid[ch] && n_wready[ch]) begin
            dv[ch] <= 1;
            data_buf[ch] <= n_wdata[ch*512 +: 512];
            mask_buf[ch] <= n_wmask[ch*64 +: 64];
          end
          if (consume_c[0][ch] || consume_c[1][ch]) cv[ch] <= 0;
          if (consume_d[0][ch] || consume_d[1][ch]) dv[ch] <= 0;
        end
      end
    end

    if (VARIANT == 1) begin : g_single
    for (genvar p = 0; p < 2; p++) begin : g_hp
      // One physical transaction at a time: native read order cannot be inverted.
      typedef enum logic [2:0] {IDLE, AR, READ, WRITE, RESP} state_t;
      state_t state = IDLE;
      logic owner = 0, rr = 0, drop_read = 0, read_bad = 0;
      logic aw_pending = 0, w_pending = 0;
      logic [1:0] beat = 0;
      logic [39:0] address = 0;
      logic [511:0] payload = 0, assembled = 0;
      logic [63:0] enables = 0;
      logic selected, launch;
      logic [40:0] candidate;
      always_comb begin
        selected = 1'(p);
        if (C.HP_COUNT == 1) begin
          selected = rr;
          if (!(cv[rr] && (!cw[rr] || dv[rr]))) selected = ~rr;
        end
        launch = p < C.HP_COUNT && state == IDLE && accept_native &&
                 cv[selected] && (!cw[selected] || dv[selected]);
        candidate = {1'b0, DDR_BASE} + (selected ? {1'b0, CHANNEL_BYTES} : 41'd0) +
                    {10'd0, ca[selected], 6'd0};
        consume_c[p] = 0;
        consume_d[p] = 0;
        if (launch) begin
          consume_c[p][selected] = 1;
          consume_d[p][selected] = cw[selected];
        end
      end
      assign bridge_idle[p] = state == IDLE;
      assign write_idle[p] = state != WRITE && state != RESP;
      assign arvalid[p] = hp_rst_n && state == AR;
      assign awvalid[p] = hp_rst_n && state == WRITE && aw_pending;
      assign wvalid[p] = hp_rst_n && state == WRITE && w_pending;
      assign araddr[p] = address;
      assign awaddr[p] = address;
      assign wdata[p] = payload[beat*128 +: 128];
      assign wstrb[p] = enables[beat*16 +: 16];
      assign wlast[p] = beat == 3;
      assign bready[p] = hp_rst_n && state == RESP;
      assign rready[p] = hp_rst_n && state == READ;
      // Intentionally NOT reset by core/control reset: retain external debts.
      // A hard PS AXI reset which destroys responses requires coordinated fabric
      // reinitialization. This bridge never guesses that unobserved debts vanished.
      initial begin errors[p] = 0; completed[p] = 0; rv[p] = 0; read_data[p] = 0; end
      always_ff @(posedge clk) begin
        rv[p] <= 0;
        read_data[p] <= 0;
        if (quiesce) drop_read <= 1;
        if (reset_pending && !reset_now && all_idle) begin
          errors[p] <= 0;
          completed[p] <= 0;
        end
        if (launch) begin
          owner <= selected;
          rr <= ~selected;
          address <= candidate[39:0];
          drop_read <= 0;
          read_bad <= 0;
          assembled <= 0;
          beat <= 0;
          if (candidate[40] || {10'd0, ca[selected], 6'd0} >= {1'b0, CHANNEL_BYTES}) begin
            errors[p][selected] <= 1;
            if (cw[selected]) completed[p][selected*16 +: 16] <=
              completed[p][selected*16 +: 16] + 1'b1;
          end else if (cw[selected]) begin
            state <= WRITE;
            aw_pending <= 1;
            w_pending <= 1;
            payload <= data_buf[selected];
            enables <= mask_buf[selected];
          end else state <= AR;
        end
        if (arvalid[p] && arready[p]) state <= READ;
        if (awvalid[p] && awready[p]) aw_pending <= 0;
        if (wvalid[p] && wready[p]) begin
          if (beat == 3) w_pending <= 0;
          else beat <= beat + 1'b1;
        end
        if (state == WRITE && !aw_pending && !w_pending) state <= RESP;
        if (bvalid[p] && bready[p]) begin
          completed[p][owner*16 +: 16] <= completed[p][owner*16 +: 16] + 1'b1;
          if (bresp[p] != 0 || bid[p] != 0) errors[p][owner] <= 1;
          state <= IDLE;
        end
        if (rvalid[p] && rready[p]) begin
          assembled[beat*128 +: 128] <= rdata[p];
          if (rresp[p] != 0 || rid[p] != 0 || rlast[p] != (beat == 3)) begin
            read_bad <= 1;
            errors[p][owner] <= 1;
          end
          // An early RLAST ends the slave transaction; a missing RLAST drains
          // until it arrives, never reusing this owner's slot in the meantime.
          if (rlast[p]) begin
            state <= IDLE;
            if (!drop_read && !quiesce && !read_bad && rresp[p] == 0 && rid[p] == 0 && beat == 3) begin
              rv[p][owner] <= 1;
              read_data[p][owner*512 +: 512] <= {rdata[p], assembled[383:0]};
            end
          end else if (beat != 3) beat <= beat + 1'b1;
        end
      end
    end
    end
    else begin : g_experiment
      if (MAX_OUTSTANDING < 1 || MAX_OUTSTANDING > 16) begin : g_bad_depth
        $error("HSA_CFG_shell_outstanding_depth");
      end
      for (genvar p = 0; p < 2; p++) begin : g_hp
        // Same AXI ID (zero) => AXI orders R bursts and B responses per HP.
        // Owner tags retain per-native-channel order when PROFILE_B merges ports.
        logic rr = 0, selected, launch, room;
        logic [40:0] candidate;
        logic ar_pending = 0, ar_owner = 0, ar_drop = 0;
        logic [39:0] ar_address = 0;
        int unsigned rhead = 0, rtail = 0, rcount = 0;
        logic [MAX_OUTSTANDING-1:0] r_owner = '0, r_drop = '0;
        logic [1:0] rbeat = 0;
        logic read_bad = 0;
        logic [383:0] assembled = 0;
        int unsigned whead = 0, wtail = 0, awhead = 0, datahead = 0;
        int unsigned wcount = 0, awtodo = 0, wtodo = 0;
        logic [1:0] wbeat = 0;
        logic [MAX_OUTSTANDING-1:0] w_owner = '0, aw_sent = '0, data_sent = '0;
        logic [MAX_OUTSTANDING-1:0][39:0] w_address = '0;
        logic [MAX_OUTSTANDING-1:0][511:0] w_payload = '0;
        logic [MAX_OUTSTANDING-1:0][63:0] w_enables = '0;
        wire rpush = arvalid[p] && arready[p];
        wire rpop = rvalid[p] && rready[p] && rlast[p];
        wire apop = awvalid[p] && awready[p];
        wire dpop = wvalid[p] && wready[p] && wlast[p];
        wire bpop = bvalid[p] && bready[p];
        wire address_bad = candidate[40] || {10'd0, ca[selected], 6'd0} >= {1'b0, CHANNEL_BYTES};
        wire wpush = launch && cw[selected] && !address_bad;
        function automatic int unsigned next_slot(input int unsigned slot);
          return slot == MAX_OUTSTANDING-1 ? 0 : slot + 1;
        endfunction
        function automatic logic eligible(input logic ch);
          return cv[ch] && (cw[ch] ? dv[ch] && wcount < MAX_OUTSTANDING :
                           !ar_pending && rcount < MAX_OUTSTANDING);
        endfunction
        always_comb begin
          selected = 1'(p);
          if (C.HP_COUNT == 1) begin
            selected = rr;
            if (!eligible(rr)) selected = ~rr;
          end
          room = eligible(selected);
          launch = p < C.HP_COUNT && accept_native && room;
          candidate = {1'b0, DDR_BASE} + (selected ? {1'b0, CHANNEL_BYTES} : 41'd0) +
                      {10'd0, ca[selected], 6'd0};
          consume_c[p] = 0;
          consume_d[p] = 0;
          if (launch) begin
            consume_c[p][selected] = 1;
            consume_d[p][selected] = cw[selected];
          end
        end
        assign bridge_idle[p] = rcount == 0 && !ar_pending && wcount == 0;
        assign write_idle[p] = wcount == 0;
        assign arvalid[p] = hp_rst_n && ar_pending;
        assign araddr[p] = ar_address;
        assign rready[p] = hp_rst_n && rcount != 0;
        assign awvalid[p] = hp_rst_n && awtodo != 0;
        assign awaddr[p] = w_address[awhead];
        assign wvalid[p] = hp_rst_n && wtodo != 0;
        assign wdata[p] = w_payload[datahead][wbeat*128 +: 128];
        assign wstrb[p] = w_enables[datahead][wbeat*16 +: 16];
        assign wlast[p] = wbeat == 3;
        assign bready[p] = hp_rst_n && wcount != 0 && aw_sent[whead] && data_sent[whead];
        // Never reset these debts on core/control reset. All accepted native
        // writes (including queued AW/W) drain; presented AR remains stable.
        // Quiesce blocks new admission and poisons every old read generation.
        initial begin errors[p] = 0; completed[p] = 0; rv[p] = 0; read_data[p] = 0; end
        always_ff @(posedge clk) begin
          rv[p] <= 0;
          read_data[p] <= 0;
          for (int ch = 0; ch < 2; ch++) begin
            if ((bpop && w_owner[whead] == 1'(ch)) ||
                (launch && address_bad && cw[selected] && selected == 1'(ch)))
              completed[p][ch*16 +: 16] <= completed[p][ch*16 +: 16] +
                16'(bpop && w_owner[whead] == 1'(ch)) +
                16'(launch && address_bad && cw[selected] && selected == 1'(ch));
          end
          if (quiesce) begin r_drop <= '1; ar_drop <= 1; end
          if (reset_pending && !reset_now && all_idle) begin
            errors[p] <= 0;
            completed[p] <= 0;
          end
          case ({rpush,rpop})
            2'b10: rcount <= rcount + 1;
            2'b01: rcount <= rcount - 1;
            default: ;
          endcase
          case ({wpush,bpop})
            2'b10: wcount <= wcount + 1;
            2'b01: wcount <= wcount - 1;
            default: ;
          endcase
          case ({wpush,apop})
            2'b10: awtodo <= awtodo + 1;
            2'b01: awtodo <= awtodo - 1;
            default: ;
          endcase
          case ({wpush,dpop})
            2'b10: wtodo <= wtodo + 1;
            2'b01: wtodo <= wtodo - 1;
            default: ;
          endcase
          if (launch) begin
            rr <= ~selected;
            if (address_bad) begin
              errors[p][selected] <= 1;
            end else if (cw[selected]) begin
              w_owner[wtail] <= selected;
              w_address[wtail] <= candidate[39:0];
              w_payload[wtail] <= data_buf[selected];
              w_enables[wtail] <= mask_buf[selected];
              aw_sent[wtail] <= 0;
              data_sent[wtail] <= 0;
              wtail <= next_slot(wtail);
            end else begin
              ar_pending <= 1;
              ar_address <= candidate[39:0];
              ar_owner <= selected;
              ar_drop <= 0;
            end
          end
          if (rpush) begin
            ar_pending <= 0;
            r_owner[rtail] <= ar_owner;
            r_drop[rtail] <= ar_drop || quiesce;
            rtail <= next_slot(rtail);
          end
          if (apop) begin aw_sent[awhead] <= 1; awhead <= next_slot(awhead); end
          if (wvalid[p] && wready[p]) begin
            if (wlast[p]) begin
              data_sent[datahead] <= 1;
              datahead <= next_slot(datahead);
              wbeat <= 0;
            end else wbeat <= wbeat + 1'b1;
          end
          if (bpop) begin
            if (bresp[p] != 0 || bid[p] != 0) errors[p][w_owner[whead]] <= 1;
            whead <= next_slot(whead);
          end
          if (rvalid[p] && rready[p]) begin
            if (rbeat < 3) assembled[rbeat*128 +: 128] <= rdata[p];
            if (rresp[p] != 0 || rid[p] != 0 || rlast[p] != (rbeat == 3)) begin
              read_bad <= 1;
              errors[p][r_owner[rhead]] <= 1;
            end
            if (rlast[p]) begin
              if (!quiesce && !r_drop[rhead] && !read_bad && rbeat == 3 && rresp[p] == 0 && rid[p] == 0) begin
                rv[p][r_owner[rhead]] <= 1;
                read_data[p][r_owner[rhead]*512 +: 512] <= {rdata[p],assembled[383:0]};
              end
              rhead <= next_slot(rhead);
              rbeat <= 0;
              read_bad <= 0;
              assembled <= 0;
            end else if (rbeat != 3) rbeat <= rbeat + 1'b1;
          end
        end
        `ifndef SYNTHESIS
        assert property (@(posedge clk) rcount <= MAX_OUTSTANDING && wcount <= MAX_OUTSTANDING);
        assert property (@(posedge clk) awtodo <= wcount && wtodo <= wcount);
        `endif
      end
    end
    assign m_hp0_arvalid = arvalid[0];
    assign m_hp0_awvalid = awvalid[0];
    assign m_hp0_wvalid = wvalid[0];
    assign m_hp0_bready = bready[0];
    assign m_hp0_rready = rready[0];
    assign m_hp0_wlast = wlast[0];
    assign m_hp0_araddr = araddr[0];
    assign m_hp0_awaddr = awaddr[0];
    assign m_hp0_wdata = wdata[0];
    assign m_hp0_wstrb = wstrb[0];
    assign arready[0] = m_hp0_arready;
    assign awready[0] = m_hp0_awready;
    assign wready[0] = m_hp0_wready;
    assign bvalid[0] = m_hp0_bvalid;
    assign rvalid[0] = m_hp0_rvalid;
    assign rlast[0] = m_hp0_rlast;
    assign rdata[0] = m_hp0_rdata;
    assign rresp[0] = m_hp0_rresp;
    assign bresp[0] = m_hp0_bresp;
    assign bid[0] = m_hp0_bid;
    assign rid[0] = m_hp0_rid;
    assign m_hp0_arlen = 8'd3;
    assign m_hp0_awlen = 8'd3;
    assign m_hp0_arsize = 3'd4;
    assign m_hp0_awsize = 3'd4;
    assign m_hp0_arburst = 2'b01;
    assign m_hp0_awburst = 2'b01;
    assign m_hp0_arcache = 4'b0011;
    assign m_hp0_awcache = 4'b0011;
    assign m_hp0_arprot = 3'd0;
    assign m_hp0_awprot = 3'd0;
    assign m_hp0_arlock = 1'b0;
    assign m_hp0_awlock = 1'b0;
    assign m_hp0_arqos = 4'd0;
    assign m_hp0_awqos = 4'd0;
    assign m_hp0_arid = 6'd0;
    assign m_hp0_awid = 6'd0;
    assign m_hp1_arvalid = arvalid[1];
    assign m_hp1_awvalid = awvalid[1];
    assign m_hp1_wvalid = wvalid[1];
    assign m_hp1_bready = bready[1];
    assign m_hp1_rready = rready[1];
    assign m_hp1_wlast = wlast[1];
    assign m_hp1_araddr = araddr[1];
    assign m_hp1_awaddr = awaddr[1];
    assign m_hp1_wdata = wdata[1];
    assign m_hp1_wstrb = wstrb[1];
    assign arready[1] = m_hp1_arready;
    assign awready[1] = m_hp1_awready;
    assign wready[1] = m_hp1_wready;
    assign bvalid[1] = m_hp1_bvalid;
    assign rvalid[1] = m_hp1_rvalid;
    assign rlast[1] = m_hp1_rlast;
    assign rdata[1] = m_hp1_rdata;
    assign rresp[1] = m_hp1_rresp;
    assign bresp[1] = m_hp1_bresp;
    assign bid[1] = m_hp1_bid;
    assign rid[1] = m_hp1_rid;
    assign m_hp1_arlen = 8'd3;
    assign m_hp1_awlen = 8'd3;
    assign m_hp1_arsize = 3'd4;
    assign m_hp1_awsize = 3'd4;
    assign m_hp1_arburst = 2'b01;
    assign m_hp1_awburst = 2'b01;
    assign m_hp1_arcache = 4'b0011;
    assign m_hp1_awcache = 4'b0011;
    assign m_hp1_arprot = 3'd0;
    assign m_hp1_awprot = 3'd0;
    assign m_hp1_arlock = 1'b0;
    assign m_hp1_awlock = 1'b0;
    assign m_hp1_arqos = 4'd0;
    assign m_hp1_awqos = 4'd0;
    assign m_hp1_arid = 6'd0;
    assign m_hp1_awid = 6'd0;

  end else begin : g_experiment
    $error("HSA_MISSING_zcu102_shell_experiment");
  end
endmodule
`default_nettype wire
