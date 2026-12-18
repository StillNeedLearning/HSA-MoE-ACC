// Elaboration checks | v2 §8.5。保留配置依赖未接入时拒绝展开。
module hsa_contract import hsa_config_pkg::*; #(
  parameter int PROFILE = PROFILE_A,
  parameter config_t C = preset(PROFILE)
) ();
  localparam int W = C.D/4<C.LANES ? C.D/4 : C.LANES;
  localparam int U = C.ULANES*C.QUANT_PW;
  localparam int SW = 4*C.QUANT_SWW;
  localparam int CLS = C.MXU_CL<C.D/8 ? C.MXU_CL : C.D/8;
  localparam int EL = C.MXU_E==0 ? C.MCOLS/2 : C.MXU_E;
  // B 冻结容量和跨模块几何，实验改动使用 X。只检查构建期约束。
  if (PROFILE==PROFILE_B && (C.TMEM_WORDS!=B_TMEM_WORDS ||
      C.IMEM_WORDS!=32768 || C.HP_COUNT!=1 || C.NCH!=2 || C.CB!=64 ||
      C.LANES!=8 || C.ULANES!=8 || C.MCOLS!=4 || C.WG!=1 || C.D!=128 ||
      C.ACT_ROWS!=16 || C.ACT_BLOCKS!=128 || C.QUANT_PW!=1 ||
      C.ACT_UCOLS!=0 || C.DMA_LDQ!=1 || C.WIN!=16)) begin : g_b_p0
    $error("HSA_CFG_b_p0");
  end
  if ($bits(hsa_isa_pkg::instr_t)!=256 ||
      $bits(hsa_types_pkg::cmd_t)!=256) begin : g_abi
    $error("HSA_CFG_abi");
  end
  if (PROFILE<0 ||
      PROFILE>3 ||
      C.S!=1 ||
      C.AW!=32 ||
      C.AXI_AW!=40 ||
      C.HP_BITS!=128 ||
      !(C.HP_COUNT inside {1,2})) begin : g_profile
    $error("HSA_CFG_profile");
  end
  if (C.IMEM_WORDS<8 ||
      C.IMEM_WORDS%INSN_WORDS!=0 ||
      !(C.WIN inside {16,32})) begin : g_imem
    $error("HSA_CFG_imem");
  end
  if (!(C.ISSUE_MODE inside {ISSUE_SERIAL, ISSUE_SCOREBOARD, ISSUE_WAITC}) ||
      C.SEQ_WC != ((C.ISSUE_MODE == ISSUE_WAITC) ? 1 : 0)) begin : g_issue
    $error("HSA_CFG_issue");
  end
  if (C.ICACHE!=0 && (C.D>128 ||
      !pow2(C.IC_LINES) ||
      C.IC_LINES<2 ||
      C.IC_LINES>=C.IMEM_WORDS/256 ||
      C.IC_PF<1 ||
      C.IC_PF>4)) begin : g_icache
    $error("HSA_CFG_icache");
  end
  if (!pow2(C.D) ||
      C.D<32 ||
      !pow2(C.LANES) ||
      C.LANES<4 ||
      C.LANES>16 ||
      !pow2(C.ULANES) ||
      C.ULANES<4 ||
      C.ULANES>C.LANES ||
      !(C.MCOLS inside {4,8})) begin : g_geometry
    $error("HSA_CFG_geometry");
  end
  if (C.ACT_ROWS<C.MCOLS ||
      C.ACT_ROWS>255 ||
      C.ACT_ROWS%C.MCOLS!=0 ||
      !pow2(C.ACT_BLOCKS) ||
      C.ACT_UCOLS<0 ||
      C.ACT_UCOLS>C.MCOLS) begin : g_act
    $error("HSA_CFG_act");
  end
  if (!pow2(C.QUANT_PW) ||
      U>C.D ||
      C.D%U!=0 ||
      (C.QUANT_XD!=0 && (!pow2(C.QUANT_XD) ||
      C.QUANT_XD<2*C.QUANT_PW))) begin : g_quant
    $error("HSA_CFG_quant");
  end
  if (!pow2(C.QUANT_SWW) ||
      (C.QUANT_SWW>1 && (SW>2*C.ULANES ||
      SW>U ||
      SW>=C.D)) ||
      (C.QUANT_QSTB!=0 && (C.QUANT_XD==0 ||
      SW!=U ||
      C.QUANT_SWW==1))) begin : g_sww
    $error("HSA_CFG_sww");
  end
  if (((C.QUANT_HL!=0 ||
      C.QUANT_QSTHL!=0) && (C.QUANT_SPLIT==0 ||
      C.QUANT_XD*C.ULANES<8192 ||
      C.SEQ_WC==0)) ||
      (C.QUANT_QSTHL!=0 && (C.WG==1 ||
      C.QUANT_QSTB==0))) begin : g_split
    $error("HSA_CFG_split");
  end
  if (C.QONCE!=0 && (C.QUANT_SWW==1 ||
      SW!=U ||
      U<8 ||
      (4*W)%U!=0 ||
      W<2 ||
      W>16)) begin : g_qonce
    $error("HSA_CFG_qonce");
  end
  if (C.Q_SOURCE<0 ||
      C.Q_SOURCE>2 ||
      (C.Q_SOURCE!=0 && C.Q_IN_WORDS<=0) ||
      (C.Q_SOURCE==0 && C.Q_KEEP_WRITE==0)) begin : g_source
    $error("HSA_CFG_source");
  end
  if (C.MXU_IMPL!=2 ||
      C.MXU_CL<1 ||
      (C.D/8)%CLS!=0 ||
      C.D/8/CLS>2 ||
      EL>C.ULANES ||
      C.MXU_E<0 ||
      C.MXU_E>C.MCOLS) begin : g_mxu
    $error("HSA_CFG_mxu");
  end
  if (C.WG!=1 && !(C.WG==8 && C.MCOLS==8 && C.NCH==8 && C.D==128 && C.CB==128 && CLS==16)) begin : g_group
    $error("HSA_CFG_group");
  end
  if (C.TMEM_WORDS<1 ||
      C.TMEM_WORDS>1048576 ||
      C.TMEM_WORDS%C.LANES!=0 ||
      !(C.TMEM_IMPL inside {0,1,3}) ||
      (C.TMEM_IMPL==1 && (C.WPB!=1 ||
      C.RPB!=1))) begin : g_tmem
    $error("HSA_CFG_tmem");
  end
  if (C.TMEM_IMPL==3 && (!pow2(C.TMEM_NSB) ||
      C.TMEM_SBP<bits_for(C.LANES) ||
      C.TMEM_SBP+$clog2(C.TMEM_NSB)>bits_for(C.TMEM_WORDS) ||
      arb_mask(C)!=(C.TMEM_RPL!=0) ||
      !(C.WPB==1 ||
      (C.WPB==2 && C.TMEM_PMP!=0 && C.TMEM_RPL!=0)))) begin : g_bank
    $error("HSA_CFG_bank");
  end
  if ((C.TMEM_IMPL!=3 && (C.TMEM_TDP!=0 ||
      C.TMEM_GST!=0 ||
      C.TMEM_RPL!=0)) ||
      (C.TMEM_GST!=0 && C.TMEM_RPL==0) ||
      (C.TMEM_PMP!=0 && C.TMEM_TDP==0) ||
      C.TMEM_PMP<0 ||
      C.TMEM_PMP>2 ||
      ((C.TMEM_PMP==1 ||
      C.MXU_PUMP!=0) && C.FAST_CLK!=1) ||
      (C.MXU_PUMP!=0 && (C.WG==1 ||
      C.MXU_BRAW==0))) begin : g_pump
    $error("HSA_CFG_pump");
  end
  if ((C.VPU_SIG!=0 ||
      C.VPU_FSUM!=0) && (C.LANES!=8 ||
      C.D<32 ||
      (C.DSTEP==0 && C.C8_STANDALONE==0))) begin : g_c8
    $error("HSA_CFG_c8");
  end
  if (!(C.VPU_CNS inside {3,5}) ||
      C.VPU_CL<1 ||
      C.VPU_CL>C.LANES ||
      (C.VPU_OUTER1!=0 && (C.OUTER!=0 ||
      C.VPU_MAC==0))) begin : g_vpu
    $error("HSA_CFG_vpu");
  end
  if (!pow2(C.DMA_DEPTH) ||
      C.DMA_DEPTH<32 ||
      (C.DSTEP!=0 && C.DMA_DEPTH<64) ||
      !(C.DMA_LDQ inside {1,2}) ||
      !pow2(C.RD_DEPTH)) begin : g_dma
    $error("HSA_CFG_dma");
  end
  if (!pow2(C.FIFO_DEPTH) ||
      C.FIFO_DEPTH<2 ||
      C.MXU_QD<2 ||
      C.MXU_QD>7 ||
      (C.MXU_RF_ROWS!=0 && (C.MXU_RF_ROWS<16 ||
      !pow2(C.MXU_RF_ROWS)))) begin : g_fifo
    $error("HSA_CFG_fifo");
  end
  if (C.SE_R!=0 ||
      C.ACT_BITS!=8 ||
      C.TM_PACK!=0 ||
      C.MEM_ROUTE!=0 ||
      C.TMEM_PMP==2 ||
      C.WG!=1 ||
      C.NCH!=2 ||
      C.CB!=64 ||
      C.D!=128) begin : g_reserved
    $error("HSA_CFG_reserved");
  end

  // 模式编号在 README 和配置包中定义，禁止超界后回落为默认模式。
  if (!(C.DSP_PACK inside {0,1,2}) || !(C.MX_CUT inside {[0:4]}) ||
      !(C.WEIGHT_BUF inside {0,1,2}) || !(C.SFU_MODE inside {[0:3]}) ||
      !(C.SFU_SEG inside {16,32,64}) || !(C.VEC_FMT inside {[0:3]}) ||
      !(C.SMX_MODE inside {0,1,2}) || !(C.ROPE_MODE inside {0,1,2}) ||
      !(C.V_FWD inside {0,1,2}) || !(C.SW_MERGE inside {0,2,4,8}) ||
      !(C.Q_KEEP_WRITE inside {0,1}) || !(C.Q_IN_WORDS inside {0,768,2048}) ||
      !(C.KV_TILE inside {0,16,32,64}) || !(C.HIST_ROWS inside {0,6,7,14}) ||
      !(C.PREFETCH_SLOTS inside {0,1,2}) || !(C.AHEAD_CHUNKS inside {0,8,16,32}) ||
      (C.PREFETCH_SLOTS==0 && C.AHEAD_CHUNKS!=0) ||
      (C.SMX_MODE==1 && C.VPU_FSUM==0) ||
      (C.CONV_MODE==1 && C.VPU_MAC==0)) begin : g_options
    $error("HSA_CFG_options");
  end
  if ((C.DSTEP==0 && (C.DSTEP2!=0 || C.ST16!=0)) ||
      (C.ST16S!=0 && C.ST16==0) || !(C.ST16 inside {0,1,2}) ||
      (C.WG==1 && (C.KT!=0 || C.MXU_SPL!=0)) ||
      (C.TMEM_IMPL==1 && !(C.TMEM_NCP inside {2,3,4,5,7}))) begin : g_dependency
    $error("HSA_CFG_dependency");
  end
endmodule
