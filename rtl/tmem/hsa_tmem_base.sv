`default_nettype none
// B / FRZ-002, FRZ-005. Port numbering, IQ, side assignment and masks follow
// third_party/opentpu/rtl/top/otpu_slice.sv (Apache-2.0, d84db55).
// Local adapter for the frozen single-slice interface. No COLL or RLD client.
module hsa_tmem_base import hsa_config_pkg::*; #(
  parameter config_t C = preset(PROFILE_B)
) (
  input  wire clk,
  input  wire rst,
  input  wire clk_f,
  // 性能计数器未集成，valid=0
  output hsa_types_pkg::perf_t tmem_perf,
  // TMEM P0，低 lane 在低位，32 位字地址
  input  wire [C.ULANES-1:0] mx_ren,
  input  wire [C.ULANES*32-1:0] mx_raddr,
  input  wire [C.LANES-1:0] mx_rben,
  input  wire [C.LANES*32-1:0] mx_rbad,
  // TMEM P0，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] mx_rdata,
  // TMEM P1，低 lane 在低位，32 位字地址
  // FRZ-005: G0 必收；其他组整组授权。命中后一拍取数，失利重放，写不重复。
  input  wire [C.LANES-1:0] dm_ren,
  input  wire [C.LANES*32-1:0] dm_raddr,
  input  wire [C.LANES-1:0] dm_rben,
  input  wire [C.LANES*32-1:0] dm_rbad,
  // TMEM P1，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] dm_rdata,
  // TMEM P2，低 lane 在低位，32 位字地址
  input  wire [C.ULANES-1:0] q_ren,
  input  wire [C.ULANES*32-1:0] q_raddr,
  input  wire [C.LANES-1:0] q_rben,
  input  wire [C.LANES*32-1:0] q_rbad,
  // TMEM P2，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] q_rdata,
  // TMEM P3，低 lane 在低位，32 位字地址
  input  wire [C.LANES-1:0] va_ren,
  input  wire [C.LANES*32-1:0] va_raddr,
  input  wire [C.LANES-1:0] va_rben,
  input  wire [C.LANES*32-1:0] va_rbad,
  // TMEM P3，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] va_rdata,
  // TMEM P4，低 lane 在低位，32 位字地址
  input  wire [C.LANES-1:0] vb_ren,
  input  wire [C.LANES*32-1:0] vb_raddr,
  input  wire [C.LANES-1:0] vb_rben,
  input  wire [C.LANES*32-1:0] vb_rbad,
  // TMEM P4，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.LANES*32-1:0] vb_rdata,
  // TMEM P5，低 lane 在低位，32 位字地址
  input  wire q3_ren,
  input  wire [1*32-1:0] q3_raddr,
  // TMEM P5，低 lane 在低位，32 位字地址，定拍返回
  output logic [1*32-1:0] q3_rdata,
  // TMEM P6，低 lane 在低位，32 位字地址
  input  wire [C.ULANES-1:0] q2_ren,
  input  wire [C.ULANES*32-1:0] q2_raddr,
  input  wire [C.LANES-1:0] q2_rben,
  input  wire [C.LANES*32-1:0] q2_rbad,
  // TMEM P6，低 lane 在低位，32 位字地址，定拍返回
  output logic [C.ULANES*32-1:0] q2_rdata,
  // TMEM W0，按 lane 提交
  input  wire [C.LANES-1:0] dm_wen,
  input  wire [C.LANES*32-1:0] dm_waddr,
  input  wire [C.LANES*32-1:0] dm_wdata,
  // TMEM W1，按 lane 提交
  input  wire [C.ULANES-1:0] mx_wen,
  input  wire [C.ULANES*32-1:0] mx_waddr,
  input  wire [C.ULANES*32-1:0] mx_wdata,
  // TMEM W3，按 lane 提交
  input  wire [C.LANES-1:0] v_wen,
  input  wire [C.LANES*32-1:0] v_waddr,
  input  wire [C.LANES*32-1:0] v_wdata,
  // 整组授权 G2
  output logic vpu_gnt,
  // 整组授权 G3
  output logic mxu_gnt,
  // 整组授权 G4
  output logic quant_gnt,
  // MXU 读重放
  output logic mx_lost,
  // VA/VB 任一重放即保持
  output logic v_rhold,
  // VPU 消费读返回
  input  wire v_ren
);
  if (C.TMEM_WORDS != B_TMEM_WORDS || C.LANES != 8 || C.ULANES != 8 ||
      C.S != 1 || C.WG != 1 || C.TMEM_IMPL != 3 || C.TMEM_NSB != 2 ||
      C.TMEM_SBP != 3 || C.TMEM_SBH != 0 || C.WPB != 1 || !arb_mask(C) ||
      C.TMEM_RPL != 1 || C.TMEM_TDP != 1 || C.TMEM_GST != 1 ||
      C.TMEM_PMP != 0 || C.TMEM_STYLE != 0 || C.TMEM_SDM != -1 ||
      C.TMEM_PRK != 0 || C.ARB_POLICY != 0 || C.RETRY_UNIT != 0 ||
      C.WRITE_UNIT != 0 || C.TM_CUT != 0 || C.TM_PACK != 0) begin : g_unsupported
    $error("HSA_TMEM_BASE_UNSUPPORTED");
  end

  localparam logic [NRP-1:0][2:0] RANKS = {3'd1,3'd6,3'd7,3'd3,3'd2,3'd5,3'd0,3'd4};
  localparam logic [NRP-1:0][2:0] GROUPS = {3'd1,3'd4,3'd4,3'd2,3'd2,3'd4,3'd0,3'd3};
  typedef logic [7:0][31:0] words_t;
  logic [NRP-1:0][7:0] asks, banks, req, ben, take;
  words_t [NRP-1:0] ra, bad, rd;
  logic [NWP-1:0][7:0] we, accepted, wm;
  words_t [NWP-1:0] wa, wd;
  logic [NWP-1:0] wg, illegal_w;
  logic [NRP-1:0] blocked, self_blocked, lost, frozen, illegal_r;
  logic q3_saved, q3_fetch, q_bad, v_bad, mx_bad, dm_bad;
  assign asks = {8'b0,q2_ren,{7'b0,q3_ren},vb_ren,va_ren,q_ren,dm_ren,mx_ren};
  assign banks = {8'b0,q2_rben,8'b0,vb_rben,va_rben,q_rben,dm_rben,mx_rben};
  assign ra = {256'b0,q2_raddr,{224'b0,q3_raddr},vb_raddr,va_raddr,q_raddr,dm_raddr,mx_raddr};
  assign bad = {256'b0,q2_rbad,256'b0,vb_rbad,va_rbad,q_rbad,dm_rbad,mx_rbad};
  assign we = {v_wen,8'b0,mx_wen,dm_wen};
  assign wa = {v_waddr,256'b0,mx_waddr,dm_waddr};
  assign wd = {v_wdata,256'b0,mx_wdata,dm_wdata};

  // Inspect active words at full width before truncation. The loader must
  // reject bad programs: there is no DMA backpressure or error pin here.
  always_comb begin
    illegal_r = '0;
    illegal_w = '0;
    wm = '0;
    for (int p=0; p<NRP; p++)
      for (int i=0; i<8; i++)
        if ((asks[p][i] && ra[p][i] >= C.TMEM_WORDS) ||
            (banks[p][i] && bad[p][i] >= C.TMEM_WORDS)) illegal_r[p] = 1'b1;
    for (int p=0; p<NWP; p++)
      for (int i=0; i<8; i++)
        if (we[p][i]) begin
          if (wa[p][i] >= C.TMEM_WORDS) illegal_w[p] = 1'b1;
          wm[p][wa[p][i][2:0]] = 1'b1;
        end
  end
  assign dm_bad = illegal_r[P_DMA] || illegal_w[W_DMA];
  assign v_bad = illegal_r[P_VA] || illegal_r[P_VB];
  assign mx_bad = illegal_r[P_MXU];
  assign q_bad = illegal_r[P_Q] || illegal_r[P_Q2] || illegal_r[P_Q3];

  // Only admitted writers reserve banks. WBUF can drain while VA/VB replay.
  wire dm_ok = !rst && !dm_bad;
  assign wg[W_DMA] = dm_ok;
  assign wg[W_COLL] = 1'b0;
  assign vpu_gnt = !rst && !illegal_w[W_VPU] &&
                   !(dm_ok && |(wm[W_DMA] & wm[W_VPU]));
  assign mxu_gnt = !rst && !illegal_w[W_MXU] && !frozen[P_MXU] &&
                   !(dm_ok && |(wm[W_DMA] & wm[W_MXU])) &&
                   !(vpu_gnt && |(wm[W_VPU] & wm[W_MXU]));
  assign wg[W_VPU] = vpu_gnt;
  assign wg[W_MXU] = mxu_gnt;
  for (genvar p=0; p<NWP; p++) begin : g_accept
    assign accepted[p] = wg[p] ? we[p] : '0;
  end

  // One local register in parallel with the two upstream replay-valid flops.
  // Its D input is v_rhold (reset-qualified lost[VA] OR lost[VB]).
  // The current combinational v_rhold output to the customer is unchanged.
  (* keep = "true" *) logic v_pair_busy_q;
  always_ff @(posedge clk) v_pair_busy_q <= v_rhold;
`ifndef SYNTHESIS
  always_ff @(posedge clk) if (!rst && v_pair_busy_q !== (frozen[P_VA] || frozen[P_VB]))
    $fatal(1, "HSA_TMEM_PAIR_FREEZE_MISMATCH");
`endif

  // Requests determine the physical match. Never feed quant_gnt back to req.
  // When Q3 and Q need distinct rows of one B-side RAM, reserve Q3 once
  // in the upstream guest's held return. No external consumption until grant.
  assign q3_fetch = !rst && !q_bad && q3_ren && !q3_saved && !(|dm_ren);
  always_comb begin
    req = asks;
    ben = banks;
    if (dm_bad) begin req[P_DMA]='0; ben[P_DMA]='0; end
    if (mx_bad || frozen[P_MXU]) begin req[P_MXU]='0; ben[P_MXU]='0; end
    if (!v_ren || v_bad || v_pair_busy_q) begin
      req[P_VA]='0; req[P_VB]='0; ben[P_VA]='0; ben[P_VB]='0;
    end
    if (q_bad || (q3_ren && !q3_saved && |dm_ren)) begin
      req[P_Q]='0; req[P_Q2]='0; ben[P_Q]='0; ben[P_Q2]='0;
    end
    req[P_Q3][0] = q3_fetch;
    if (rst) begin req='0; ben='0; end
  end
  assign quant_gnt = !rst && !q_bad && (!q3_ren || q3_saved || q3_fetch) &&
                     !blocked[P_Q] && !blocked[P_Q2];
  always_ff @(posedge clk) begin
    if (rst || quant_gnt) q3_saved <= 1'b0;
    else if (q3_fetch) q3_saved <= 1'b1;
  end
  always_comb begin
    take = req;
    if (!quant_gnt) begin take[P_Q]='0; take[P_Q2]='0; end
  end
  assign mx_lost = !rst && lost[P_MXU];
  assign v_rhold = !rst && (lost[P_VA] || lost[P_VB]);
  assign mx_rdata = rd[P_MXU];
  assign dm_rdata = rd[P_DMA];
  assign va_rdata = rd[P_VA];
  assign vb_rdata = rd[P_VB];
  assign q_rdata = rd[P_Q];
  assign q2_rdata = rd[P_Q2];
  assign q3_rdata = rd[P_Q3][0];
  // No snapshot request at this boundary. Do not publish fabricated counters.
  assign tmem_perf = '0;

  hsa_tmem_ram_b #(
    .WORDS(C.TMEM_WORDS), .LANES(8), .NRP(NRP), .NWP(NWP), .WPB(1),
    .GEN_R(8'h01), .GEN_W(4'h2), .PBR(8'h5f), .SH_HOST(P_DMA),
    .SH_MASK(8'ha0), .IMPL(3), .PRANK(RANKS), .GRP(GROUPS),
    .NSB(C.TMEM_NSB), .SBP(C.TMEM_SBP), .SBH(C.TMEM_SBH),
    .RPL(1'b1), .RPLM(8'h7f), .NO_RPL_STATE((8'b1 << P_Q) | (8'b1 << P_Q2)), .TOPP(P_DMA), .TDP(1'b1),
    .SIDE(8'hf0), .GST(1'b1), .PMP(0), .IQ(1'b1)
  ) u_ram (
    .clk, .clk_f, .rst, .r_en(take), .r_req(req), .r_addr(ra), .q_mask_any({(|q2_ren),(|q_ren)}),
    .r_ben(ben), .r_bad(bad), .r_data(rd), .w_en(accepted),
    .w_req(we), .w_gnt(wg), .w_addr(wa), .w_data(wd),
    .blk_x(blocked), .blk_s(self_blocked), .lost, .frz(frozen), .dump(1'b0)
  );
`ifndef SYNTHESIS
  // A prefetched Q3 word has no tag. Check identity through the grant edge.
  logic [31:0] saved_q3_addr_check;
  always_ff @(posedge clk) begin
    if (rst) saved_q3_addr_check <= '0;
    else if (q3_fetch && !quant_gnt) saved_q3_addr_check <= q3_raddr;
  end
  always_ff @(posedge clk) if (!rst) begin
    if (|illegal_r || |illegal_w) $fatal(1,"HSA_TMEM_RANGE");
    if (lost[P_Q] || lost[P_Q2] || lost[P_Q3]) $fatal(1,"HSA_TMEM_UNREPORTED_LOSS");
    if (q3_saved && !q3_ren) $fatal(1,"HSA_TMEM_Q3_WITHDRAWN");
    if (q3_saved && q3_ren && q3_raddr !== saved_q3_addr_check)
      $fatal(1,"HSA_TMEM_Q3_ADDRESS_CHANGED");
  end
`endif
endmodule
`default_nettype wire
