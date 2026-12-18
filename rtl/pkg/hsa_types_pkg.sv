// Boundary records | 固定 ABI，随配置变化的总线在端口处推导
package hsa_types_pkg;
  typedef struct packed {
    logic [7:0] op, flags;
    logic [3:0] lg, w1h, w2h, w3h; // 地址扩展到 36 位，AW=32 时高位清零
    logic [31:0] w1,w2,w3,w4,w5,w6,w7; // w1…3 已解析寄存器
  } cmd_t;
  typedef enum logic [1:0] {SP_TMEM,SP_DRAM,SP_ACT} space_t;
  typedef struct packed {
    logic v;
    space_t sp;
    logic [31:0] lo, hi; // [lo,hi)，单位依地址空间
  } range_t;
  typedef struct packed {
    logic barrier;
    range_t [3:0] rd;
    range_t [2:0] wr;
  } footprint_t;
  typedef struct packed {
    logic [5:0] ns;
    logic [8:0] rows;
    logic a_en, a_sel;
    logic [1:0] dmode, g_src;
    logic q_en, pad64, pair;
  } ss_cfg_t;
  // 项目内部提案，非原始板壳寄存器 ABI
  typedef enum logic [3:0] {ERR_NONE, ERR_CONFIG, ERR_RANGE, ERR_MEM, ERR_PROTOCOL} error_t;
  typedef struct packed {
    logic valid;
    logic [63:0] busy_cycles, stall_cycles, commits;
  } perf_t;
  typedef struct packed {
    logic [7:0] epoch, slot;
    logic [3:0] source;
  } tag_t;
endpackage
