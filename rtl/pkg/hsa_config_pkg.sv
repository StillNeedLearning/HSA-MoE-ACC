// HSA build contract | 静态设计清单，对照架构 v2 §8
package hsa_config_pkg;
  // 建议统一采用 B 版、ISSUE_MODE=0、W8 作为首次功能联调配置。
  localparam int PROFILE_A=0, PROFILE_A_SEQ=1, PROFILE_B=2, PROFILE_X=3;
  localparam int ISSUE_SERIAL=0, ISSUE_SCOREBOARD=1, ISSUE_WAITC=2;
  // FRZ-002..009: B 首轮公共时序，单位为核时钟上升沿间隔。
  localparam int B_TMEM_WORDS = 32768, B_UNIT_LIMIT = 1, B_EXEC_UNITS = 4;
  localparam int TM_HIT_LAT = 1, ACT_READ_LAT = 1, ACT_WRITE_LAT = 3;
  localparam int ACT_USE_GAP = ACT_WRITE_LAT + 1;
  localparam int INSN_WORDS = 8, WAIT_BITS = 64, WDONE_BITS = 16;
  localparam int NRP=8, NWP=4, NG=5;
  localparam int P_MXU=0, P_DMA=1, P_Q=2, P_VA=3, P_VB=4, P_Q3=5, P_Q2=6, P_COLL=7;
  localparam int W_DMA=0, W_MXU=1, W_COLL=2, W_VPU=3;
  localparam int G_DMA=0, G_COLL=1, G_VPU=2, G_MXU=3, G_Q=4;

  typedef struct packed {
    // 全局
    int S, AW, D, LANES, ULANES, MCOLS, WG;
    // 架构
    int HSA_SEQ_VARIANT, HSA_MXU_VARIANT, HSA_VPU_VARIANT, HSA_TMEM_VARIANT, HSA_QUANT_VARIANT, HSA_DMA_VARIANT;
    // SEQ
    int IMEM_WORDS, WIN, ISSUE_MODE, SEQ_WC; // SEQ_WC 仅作为上游兼容镜像
    // SEQ
    int ICACHE, IC_LINES, IC_PF, MM_LOOKAHEAD, LOOP_CACHE_WORDS, SEQ_CUT;
    // MXU
    int MXU_IMPL, MXU_CL, MXU_E, MXU_QD, FIFO_DEPTH, MXU_RF_ROWS;
    // MXU
    int MXU_RF_STYLE, MXU_FIFO_STYLE, MXU_AASK, MXU_BRAW, MXU_WASK, MXU_PUMP, KT, MXU_SPL;
    // MXU
    int DSP_PACK, MX_CUT, WEIGHT_BUF;
    // VPU
    int VPU_CL, VPU_CNS, VPU_SIG, VPU_FSUM, VPU_MAC, OUTER, VPU_OUTER1, C8_STANDALONE;
    // VPU
    int SFU_MODE, SFU_SEG, SFU_SHARE, VEC_FMT, SMX_MODE, ROPE_MODE, V_FWD, WBUF_ROWS;
    // TMEM
    int TMEM_WORDS, RPB, WPB, TMEM_IMPL, TMEM_NCP, TMEM_RQ;
    // TMEM
    int TMEM_NSB, TMEM_SBP, TMEM_SBH, TMEM_RPL, TMEM_TDP, TMEM_GST, TMEM_PMP, TMEM_STYLE, TMEM_PRK, TMEM_SDM;
    // TMEM
    int ARB_POLICY, RETRY_UNIT, WRITE_UNIT, TM_CUT, TM_PACK;
    // QUANT
    int ACT_ROWS, ACT_BLOCKS, ACT_UCOLS, QUANT_XD, QUANT_PW, QUANT_R1, QUANT_SWW;
    // QUANT
    int QUANT_QSTB, QUANT_SPLIT, QUANT_HL, QUANT_QSTHL, QONCE;
    // QUANT
    int ACT_BITS, SUBBLOCK, ACT_PUBLISH, Q_SOURCE, Q_KEEP_WRITE, Q_IN_WORDS, VQ_OP, RMS_BUFS, ACT_DUP, SCALE_STORE, ACT_ISOLATE;
    // DMA
    int DMA_DEPTH, DMA_LDQ, DSTEP, SE_R, DSTEP2, ST16, ST16S;
    // 访存
    int NCH, CB, CHASH, NAT_FILL, RD_DEPTH, BURST_BEATS, PREFETCH_SLOTS, AHEAD_CHUNKS, PF_ROWS, B_POLICY, MAX_GRANTS, AGE_LIMIT;
    // 状态
    int HIST_ROWS, HIST_FMT, KV_TILE, SW_MERGE, MEM_ROUTE, CONST_KIB, CONST_POLICY, CONV_MODE, DMA_DESC;
    // Shell
    int HP_COUNT, HP_BITS, AXI_AW, FAST_CLK, TRACE_DEPTH;
  } config_t;

  // 静态选择发射合同，保留整个父配置，禁止按实现版本推断并发能力。
  function automatic config_t with_issue(input config_t parent, input int mode);
    config_t result;
    result = parent;
    result.ISSUE_MODE = mode;
    result.SEQ_WC = (mode == ISSUE_WAITC) ? 1 : 0;
    return result;
  endfunction

  function automatic config_t preset(input int profile);
    config_t c;
    c = '0;
    c.S = 1;
    c.AW = 32;
    c.D = 128;
    c.LANES = 8;
    c.ULANES = 8;
    c.MCOLS = 4;
    c.WG = 1;
    c.HSA_SEQ_VARIANT = 0;
    c.HSA_MXU_VARIANT = 0;
    c.HSA_VPU_VARIANT = 0;
    c.HSA_TMEM_VARIANT = 0;
    c.HSA_QUANT_VARIANT = 0;
    c.HSA_DMA_VARIANT = 0;
    c.IMEM_WORDS = 32768;
    c.WIN = 16;
    c.ISSUE_MODE = ISSUE_WAITC;
    c.ICACHE = 0;
    c.IC_LINES = 16;
    c.IC_PF = 2;
    c.MM_LOOKAHEAD = 0;
    c.LOOP_CACHE_WORDS = 0;
    c.SEQ_CUT = 0;
    c.MXU_IMPL = 2;
    c.MXU_CL = 16;
    c.MXU_E = 0;
    c.MXU_QD = 2;
    c.FIFO_DEPTH = 1024;
    c.MXU_RF_ROWS = 0;
    c.MXU_RF_STYLE = 0;
    c.MXU_FIFO_STYLE = 0;
    c.MXU_AASK = 1;
    c.MXU_BRAW = 1;
    c.MXU_WASK = 1;
    c.MXU_PUMP = 0;
    c.KT = 0;
    c.MXU_SPL = 0;
    c.DSP_PACK = 0;
    c.MX_CUT = 0;
    c.WEIGHT_BUF = 0;
    c.VPU_CL = 2;
    c.VPU_CNS = 3;
    c.VPU_SIG = 0;
    c.VPU_FSUM = 0;
    c.VPU_MAC = 0;
    c.OUTER = 0;
    c.VPU_OUTER1 = 0;
    c.C8_STANDALONE = 0;
    c.SFU_MODE = 0;
    c.SFU_SEG = 16;
    c.SFU_SHARE = 0;
    c.VEC_FMT = 0;
    c.SMX_MODE = 0;
    c.ROPE_MODE = 0;
    c.V_FWD = 0;
    c.WBUF_ROWS = 0;
    c.TMEM_WORDS = 65536;
    c.RPB = 64;
    c.WPB = 1;
    c.TMEM_IMPL = 3;
    c.TMEM_NCP = 3;
    c.TMEM_RQ = 0;
    c.TMEM_NSB = 2;
    c.TMEM_SBP = 3;
    c.TMEM_SBH = 0;
    c.TMEM_RPL = 1;
    c.TMEM_TDP = 1;
    c.TMEM_GST = 1;
    c.TMEM_PMP = 0;
    c.TMEM_STYLE = 0;
    c.TMEM_PRK = 0;
    c.TMEM_SDM = -1;
    c.ARB_POLICY = 0;
    c.RETRY_UNIT = 0;
    c.WRITE_UNIT = 0;
    c.TM_CUT = 0;
    c.TM_PACK = 0;
    c.ACT_ROWS = 16;
    c.ACT_BLOCKS = 128;
    c.ACT_UCOLS = 0;
    c.QUANT_XD = 1024;
    c.QUANT_PW = 1;
    c.QUANT_R1 = 0;
    c.QUANT_SWW = 1;
    c.QUANT_QSTB = 0;
    c.QUANT_SPLIT = 0;
    c.QUANT_HL = 0;
    c.QUANT_QSTHL = 0;
    c.QONCE = 0;
    c.ACT_BITS = 8;
    c.SUBBLOCK = 32;
    c.ACT_PUBLISH = 0;
    c.Q_SOURCE = 0;
    c.Q_KEEP_WRITE = 1;
    c.Q_IN_WORDS = 0;
    c.VQ_OP = 0;
    c.RMS_BUFS = 1;
    c.ACT_DUP = 0;
    c.SCALE_STORE = 0;
    c.ACT_ISOLATE = 0;
    c.DMA_DEPTH = 128;
    c.DMA_LDQ = 1;
    c.DSTEP = 0;
    c.SE_R = 0;
    c.DSTEP2 = 0;
    c.ST16 = 0;
    c.ST16S = 0;
    c.NCH = 2;
    c.CB = 64;
    c.CHASH = 0;
    c.NAT_FILL = 1;
    c.RD_DEPTH = 32;
    c.BURST_BEATS = 1;
    c.PREFETCH_SLOTS = 0;
    c.AHEAD_CHUNKS = 0;
    c.PF_ROWS = 1;
    c.B_POLICY = 0;
    c.MAX_GRANTS = 4;
    c.AGE_LIMIT = 16;
    c.HIST_ROWS = 0;
    c.HIST_FMT = 0;
    c.KV_TILE = 0;
    c.SW_MERGE = 0;
    c.MEM_ROUTE = 0;
    c.CONST_KIB = 0;
    c.CONST_POLICY = 0;
    c.CONV_MODE = 0;
    c.DMA_DESC = 0;
    c.HP_COUNT = 2;
    c.HP_BITS = 128;
    c.AXI_AW = 40;
    c.FAST_CLK = 0;
    c.TRACE_DEPTH = 0;
    if (profile == PROFILE_A_SEQ || profile == PROFILE_B) begin
      c.HSA_SEQ_VARIANT = 1;
      c.ISSUE_MODE = ISSUE_SERIAL;
    end
    if (profile == PROFILE_B) begin
      c.TMEM_WORDS = B_TMEM_WORDS;
      c.HP_COUNT = 1; // 两个逻辑通道仍需桥侧合流
      c.HSA_MXU_VARIANT = 1;
      c.HSA_VPU_VARIANT = 1;
      c.HSA_TMEM_VARIANT = 1;
      c.HSA_QUANT_VARIANT = 1;
      c.HSA_DMA_VARIANT = 1;
    end
    if (profile == PROFILE_X) c.QUANT_XD = 256;
    return with_issue(c, c.ISSUE_MODE);
  endfunction

  function automatic int bits_for(input int n);
    return n <= 1 ? 1 : $clog2(n);
  endfunction
  function automatic bit pow2(input int n);
    return n > 0 && ((n & (n-1)) == 0);
  endfunction
  function automatic bit arb_mask(input config_t c);
    return (c.TMEM_IMPL == 0 || (c.TMEM_IMPL == 3 && c.TMEM_RPL == 1))
      && c.RPB >= NRP*c.LANES && (c.WPB == 1 || (c.TMEM_IMPL == 3 && c.WPB == 2));
  endfunction
endpackage
