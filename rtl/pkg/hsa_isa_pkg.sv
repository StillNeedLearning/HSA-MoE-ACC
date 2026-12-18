// ISA numbering | FeSens/openTPU d84db557, rtl/top/otpu_pkg.sv & opentpu/isa.py
// 枚举定义编号，支持范围另查目标能力。未给研究指令占号。
package hsa_isa_pkg;
  typedef enum logic [7:0] {
    OP_NOP=0, OP_HALT=1, OP_LI=2, OP_ADDI=3, OP_LOOP=4, OP_BAR=5, OP_RLD=6, OP_WAITW=7,
    OP_LD=16, OP_ST=17, OP_DSTEP=18, OP_STREAM=19, OP_LDA=20,
    OP_MM=32, OP_QACT=33, OP_QST=34, OP_VOP=48, OP_GATHER=64
  } opcode_t;
  typedef enum logic [7:0] {
    V_ADD=0, V_SUB=1, V_RSUB=2, V_MUL=3, V_MAX=4, V_MIN=5, V_OUTER=6,
    V_COPY=8, V_EXP2=9, V_RECIP=10, V_RSQRT=11, V_ABS=12, V_FILL=13,
    V_EXP2SUB=14, V_LOG2=15, V_RSUM=16, V_RMAX=17, V_RSSQ=18, V_RDOT=19,
    V_ARGMAX=20, V_SIGMOID=21, V_SILU=22, V_MAC=23
  } vop_t;
  typedef enum logic [1:0] {B_FULL, B_ROW, B_COL, B_SCALAR} broadcast_t;
  typedef enum logic [1:0] {W8, W4I, W4F, WNV} weight_t;
  typedef enum logic [2:0] {U_DMA, U_MXU, U_Q, U_VPU, U_COLL} unit_t;
  typedef logic [3:0] reg_id_t;
  localparam reg_id_t ZERO_REG=0, ARG_BASE=8;
  // 掩码，按 opcode 解释。WF=flags[5:4]，位号不等于掩码。
  localparam logic [7:0] F_UNIT=1, F_ACC=2, F_RMAX=4, F_ASCALE=8, F_PAIR=64, F_RSC=128;
  localparam logic [7:0] F_ROW=1, F_CSCALE=2, F_RSCALE=4, F_DUP=8, F_QLO=16, F_QHL=32, F_QST=64;
  localparam logic [7:0] F_HALF=2, F_QGRP=4, F_QCOL=8, F_SLO=128;
  localparam logic [7:0] F_CHAIN=1, F_RAW=1, F_MUL=2, F_BOUND=4, F_FSUM=4;
  typedef struct packed {
    logic [31:0] w7,w6,w5,w4,w3,w2,w1;
    logic [7:0] flags;
    reg_id_t rd,rc,rb,ra;
    opcode_t op; // 低 8 位，小端装载
  } instr_t;
  // FRZ-007: 静态 W8 构建清单，非运行时译码或已实现能力。
  localparam logic [255:0] B_W8_OP_MASK =
      (256'b1 << OP_HALT) |
      (256'b1 << OP_LI) |
      (256'b1 << OP_ADDI) |
      (256'b1 << OP_LOOP) |
      (256'b1 << OP_LD) |
      (256'b1 << OP_ST) |
      (256'b1 << OP_MM) |
      (256'b1 << OP_QACT) |
      (256'b1 << OP_QST) |
      (256'b1 << OP_VOP);
  // FRZ-007: 静态 W8 构建清单，非运行时译码或已实现能力。
  localparam logic [255:0] B_W8_VOP_MASK =
      (256'b1 << V_ADD) |
      (256'b1 << V_SUB) |
      (256'b1 << V_MUL) |
      (256'b1 << V_MAX) |
      (256'b1 << V_COPY) |
      (256'b1 << V_EXP2) |
      (256'b1 << V_RECIP) |
      (256'b1 << V_RSQRT) |
      (256'b1 << V_FILL) |
      (256'b1 << V_EXP2SUB) |
      (256'b1 << V_RSUM) |
      (256'b1 << V_RSSQ);
endpackage
