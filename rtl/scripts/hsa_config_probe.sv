// Negative elaboration fixtures | 独立构建，不进入设计 filelist
module hsa_config_probe import hsa_config_pkg::*; #(
  parameter int TEST_ID = 0
) ();
  function automatic config_t sample(input int n);
    config_t x;
    x = preset(PROFILE_A);
    case (n)
       1: x.IMEM_WORDS = 32767;
       2: x.ACT_ROWS = 7;
       3: x.WG = 8;
       4: x.TMEM_PMP = 1;
       5: x.VPU_SIG = 1;
       6: x.QONCE = 1;
       7: x.DMA_DEPTH = 16;
       8: x.Q_SOURCE = 3;
       9: x.SEQ_WC = 0;
      10: x.RPB = 4;
      11: x.MXU_QD = 1;
      12: x.QUANT_PW = 3;
      13: x.TMEM_WORDS = 0;
      14: begin x.TMEM_PMP = 1; x.FAST_CLK = 1; x.TMEM_TDP = 0; end
      15: x.LANES = 7;
      16: x.QUANT_XD = 7;
      17: begin x.QONCE = 1; x.QUANT_SWW = 2; end
      18: begin x.DSTEP = 1; x.VPU_SIG = 1; x.VPU_FSUM = 1; end
      19: begin x.Q_SOURCE = 1; x.Q_IN_WORDS = 768; end
      20: x.TMEM_TDP = 0;
      21: x.DSP_PACK = 3;
      22: x.ST16S = 1;
      23: begin x = preset(PROFILE_B); x.TMEM_WORDS = 65536; end
      24: begin x = preset(PROFILE_B); x.HP_COUNT = 2; end
      25: begin x = preset(PROFILE_B); x.DMA_LDQ = 2; end
      default: x = preset(PROFILE_A);
    endcase
    return x;
  endfunction
  // 构造预期值时只改两个字段，逐位比较 B 的其余参数。
  localparam config_t BASE_B = preset(PROFILE_B);
  function automatic config_t expected_b(input int mode);
    config_t x;
    x = BASE_B;
    x.ISSUE_MODE = mode;
    x.SEQ_WC = mode == 2 ? 1 : 0;
    return x;
  endfunction
  if (BASE_B.ISSUE_MODE!=0 || BASE_B.SEQ_WC!=0 || BASE_B.HP_COUNT!=1 ||
      BASE_B.TMEM_WORDS!=32768 || BASE_B.HSA_SEQ_VARIANT!=1) begin : g_base
    $error("B baseline changed unexpectedly");
  end
  for (genvar m=0; m<3; m++) begin : g_modes
    if (with_issue(BASE_B,m) != expected_b(m)) begin : g_diff
      $error("B configuration drift");
    end
  end
  localparam config_t CUSTOM = sample(TEST_ID);
  // Independent reference from v2 §3. Check numbering, including reserved gaps.
  if (hsa_isa_pkg::B_W8_OP_MASK != 256'h100070003001E ||
      hsa_isa_pkg::B_W8_VOP_MASK != 256'h56F1B) begin : g_w8
    $error("HSA_P0_ISA");
  end
  if (TM_HIT_LAT!=1 || ACT_USE_GAP!=4 || ACT_READ_LAT!=1 ||
      B_EXEC_UNITS*B_UNIT_LIMIT!=4 || INSN_WORDS*32!=256 ||
      WAIT_BITS*4!=256 || WDONE_BITS!=16) begin : g_protocol
    $error("HSA_P0_ABI");
  end
  hsa_contract #(.PROFILE(TEST_ID>=23 ? PROFILE_B : PROFILE_A), .C(CUSTOM)) u_check ();
endmodule
