// HSA MXU W8 | MXU Spec §3–6、B 首轮接口冻结
// 一笔命令，go 后才访存。未实现的模式以 done+err 退休，无外部副作用。
// 参考 third_party/opentpu/rtl/mxu/otpu_mxu.sv 和 opentpu/isasim.py::_mm。
`default_nettype none
module hsa_mxu_w8 import hsa_config_pkg::*; #(
  parameter config_t C = preset(PROFILE_B),
  parameter bit OVERLAP_K = 1'b0,
  parameter int K_PAR = 16,
  parameter bit FOLD_M1 = 0,
  parameter bit FAST_K = 0,
  parameter bit STREAM_ROWS = 0,
  parameter bit EPI_OVERLAP = 0,
  parameter bit ROW_PINGPONG = 0
) (
  input  wire logic clk,
  input  wire logic rst,
  // 命令 start/rdy，MM go 单独释放
  input  wire hsa_types_pkg::cmd_t mxu_cmd,
  input  wire logic mxu_start,
  // FRZ-004: B 每次 start 后仅一次 go。放行前不得消费 ACT、动态 KV、旧累加或写回。
  input  wire logic mxu_go,
  // 执行单元接受能力与完成
  output logic mxu_rdy,
  output logic mxu_done,
  output hsa_types_pkg::error_t mxu_err,
  // 核域性能快照，空壳 valid=0
  output hsa_types_pkg::perf_t mxu_perf,
  // TMEM P0，低 lane 在低位，32 位字地址
  output logic [C.ULANES-1:0] mx_ren,
  output logic [C.ULANES*32-1:0] mx_raddr,
  output logic [C.LANES-1:0] mx_rben,
  output logic [C.LANES*32-1:0] mx_rbad,
  // TMEM P0，低 lane 在低位，32 位字地址，定拍返回
  input  wire logic [C.ULANES*32-1:0] mx_rdata,
  // TMEM W1，按 lane 提交
  output logic [C.ULANES-1:0] mx_wen,
  output logic [C.ULANES*32-1:0] mx_waddr,
  output logic [C.ULANES*32-1:0] mx_wdata,
  // 整组授权 G3
  input  wire logic mxu_gnt,
  // MXU 读重放
  input  wire logic mx_lost,
  // ACT 按列读使能和成对块号
  output logic [C.MCOLS-1:0] act_ren,
  output logic act_ruse,
  output logic [16-1:0] act_rblk,
  output logic [16-1:0] act_rblk2,
  output logic [C.MCOLS-1:0] act_rhi,
  output logic [8-1:0] act_rgrp,
  // ACT 每列 D 字节和一份尺度
  input  wire logic [C.MCOLS*C.D*8-1:0] act_rdata,
  input  wire logic [C.MCOLS*64-1:0] act_rscale,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  output logic mxu_b_req,
  output logic [C.AW-1:0] mxu_b_addr,
  // 按源有序返回，gnt 表示接受
  input  wire logic mxu_b_gnt,
  input  wire logic mxu_b_rvalid,
  input  wire logic [C.D*8-1:0] mxu_b_rdata,
  // 外存字地址，A 读尺度，B 读码或 DMA 读写
  output logic mxu_a_req,
  output logic [C.AW-1:0] mxu_a_addr,
  // 按源有序返回，gnt 表示接受
  input  wire logic mxu_a_gnt,
  input  wire logic mxu_a_rvalid,
  input  wire logic [256-1:0] mxu_a_rdata,
  output logic [bits_for(C.FIFO_DEPTH+1)-1:0] pf_level,
  output logic pf_starve,
  output logic pf_blocked
);
  import hsa_types_pkg::*;
  typedef enum logic [4:0] {
    IDLE, WAIT_GO, CHECK_CMD, FACTOR_REQ, FACTOR_RET, LOAD_ROW, FILL_ROW,
    READ_BLOCK, CAPTURE, DOT, SUM_WAIT, SELECT_ROW, OLD_REQ, OLD_RET,
    SCALE, RESULT_WAIT, DRAIN, WRITE_MAX, RETIRE
  } state_t;
  state_t state;
  cmd_t cmd;
  error_t fault;
  wire [15:0] n = cmd.w4[15:0];
  wire [7:0] kb = cmd.w4[23:16];
  wire [7:0] k0 = cmd.w4[31:24];
  wire [15:0] stride = cmd.w6[15:0];
  wire [7:0] m = cmd.w6[23:16];
  wire [7:0] ab = cmd.w6[31:24];
  wire unit_scale = cmd.flags[0];
  wire add_old = cmd.flags[1];
  wire rmax = cmd.flags[2];
  wire ascale = cmd.flags[3];
  wire rsc = cmd.flags[7];
  localparam int DEPTH = C.FIFO_DEPTH<C.ACT_BLOCKS ? C.FIFO_DEPTH : C.ACT_BLOCKS;

  // 地址全宽验算。k0 只移动 dw，B 的 sa 已包括调用者选定的偏移。
  wire [48:0] last_row = {33'd0,n}-49'd1;
  wire [48:0] code_end = {17'd0,cmd.w1} + last_row*cmd.w5 + {34'd0,kb,7'b0};
  wire [48:0] scale_end = {17'd0,cmd.w2}+last_row*cmd.w7+49'd4+
                         (rsc ? 49'd0 : {41'd0,k0}+{41'd0,kb});
  wire [32:0] out_end = {1'b0,cmd.w3} + ({25'b0,m}-33'd1)*stride + {17'd0,n};
  wire [32:0] max_end = {1'b0,cmd.w3} + {25'd0,m}*stride + {25'd0,m};
  wire [32:0] alpha_end = {1'b0,cmd.w2} + {25'd0,m};
  wire [32:0] tm_capacity = 33'(C.TMEM_WORDS);
  // B 首轮采用 2 GiB 逻辑窗口。检查的终点是半开区间。
  wire invalid_mode = cmd.op!=hsa_isa_pkg::OP_MM || cmd.lg!=0 || cmd.w7[31] ||
                      (|cmd.flags[6:4]) || (ascale && !(unit_scale && add_old)) ||
                      ((ascale || rmax) && m>4) || (n==0 || kb==0 || m==0);
  wire invalid_addr = (|{cmd.w1h,cmd.w2h,cmd.w3h}) ||
                      cmd.w1[6:0]!=0 || cmd.w5[6:0]!=0 ||
                      ((m>1 || rmax) && stride<n) ||
                      (!unit_scale && (cmd.w2[1:0]!=0 || cmd.w7[1:0]!=0)) ||
                      {24'd0,m}>C.ACT_ROWS || {24'd0,kb}>DEPTH ||
                      ({24'd0,ab}+{24'd0,kb})>C.ACT_BLOCKS ||
                      code_end>49'h80000000 || (!unit_scale && scale_end>49'h80000000) ||
                      out_end>tm_capacity || (rmax && max_end>tm_capacity) ||
                      (ascale && alpha_end>tm_capacity);

  logic [31:0] code_base, scale_base;
  logic [15:0] col;
  logic [7:0] group_row, block_idx;
  logic [1:0] lane;
  logic [2:0] subgroup;
  wire [7:0] row_id = group_row+{6'd0,lane};
  wire last_lane = lane==3 || row_id+8'd1==m;
  wire [31:0] y_addr = cmd.w3+{24'd0,row_id}*stride+{16'd0,col};
  wire [31:0] max_addr = cmd.w3+{24'd0,m}*stride+{30'd0,lane};

  logic [7:0] level, dw;
  logic [31:0] sw;
  logic [1023:0] weight;
  logic loaded;
  localparam int SLICES = K_PAR/16;
  localparam int REDUCE = $clog2(SLICES);
  wire fold = FOLD_M1 && m==1;
  wire stream = STREAM_ROWS && m==1;
  wire issue = state==DOT && !rst;
  wire final_k = block_idx+8'd1==kb;
  wire last_step = subgroup == (fold ? 3'(128/(4*K_PAR)-1) : 3'(128/K_PAR-1));
  // 在当前块最后一次发射时读下一块。一拍后来自 ACT 和行 RAM 的数据同时有效。
  wire follow = FAST_K && issue && last_step && !final_k;
  wire fetch_block = (state==READ_BLOCK && !rst) || follow;
  wire [7:0] fetch_idx = block_idx + {7'd0,follow};
  // M=1 无第二个 ACT 组重读。末次采样后把行 RAM 交给下一列，锁存当前 Sw。
  wire next_column = stream && col+16'd1!=n;
  // 双槽在当前列第一次读时即翻转填充槽。先等两路完整响应，再切换消费槽。
  wire recycle = next_column && (ROW_PINGPONG ? state==READ_BLOCK && block_idx==0 :
                                issue && last_step && final_k);
  logic rd_bank, wr_bank;
  logic [4:0] rd_base_lo;
  always_ff @(posedge clk) begin
    if (rst || state==LOAD_ROW) wr_bank <= 0;
    else if (ROW_PINGPONG && recycle) wr_bank <= !wr_bank;
    if (state==FILL_ROW && loaded) begin
      rd_bank <= wr_bank;
      rd_base_lo <= scale_base[4:0];
    end
  end
  logic start_row;
  logic [31:0] saved_sw;
  always_ff @(posedge clk) begin
    start_row <= !rst && recycle;
    if (recycle) saved_sw <= sw;
  end
  assign pf_level = (state==IDLE || state==WAIT_GO || state==CHECK_CMD ||
                     state==RETIRE || state==LOAD_ROW) ? '0 : bits_for(C.FIFO_DEPTH+1)'(level);
  assign pf_starve = !rst && state==FILL_ROW && !loaded;
  hsa_mxu_weight_row #(.DEPTH(DEPTH), .PINGPONG(ROW_PINGPONG)) u_row (
    .clk(clk),
    .rst(rst),
    .load(state==LOAD_ROW || start_row),
    .code_base(code_base),
    .scale_base(scale_base),
    .kb(kb),
    .k0(k0),
    .unit_scale(unit_scale),
    .row_scale(rsc),
    .a_req(mxu_a_req),
    .a_addr(mxu_a_addr),
    .a_gnt(mxu_a_gnt),
    .a_rvalid(mxu_a_rvalid),
    .a_data(mxu_a_rdata),
    .b_req(mxu_b_req),
    .b_addr(mxu_b_addr),
    .b_gnt(mxu_b_gnt),
    .b_rvalid(mxu_b_rvalid),
    .b_data(mxu_b_rdata),
    .read_en(fetch_block),
    .read_blk(fetch_idx),
    .rd_bank(rd_bank), .wr_bank(wr_bank), .rd_base_lo(rd_base_lo),
    .weight(weight),
    .sw(sw),
    .dw(dw),
    .level(level),
    .full(loaded),
    .stalled(pf_blocked)
  );

  // ACT 在请求后一拍采样。每个输出列只取一次权重，M>4 时重放行。
  assign act_rblk  = {8'd0,ab}+{8'd0,fetch_idx};
  assign act_rblk2 = '0;
  assign act_rhi   = '0;
  assign act_rgrp  = group_row >> 2;
  assign act_ruse  = fetch_block;
  // 每个 16 元素切片独立使用所属 32 元素组的 da，所有部分和按模 2^48 相加。
  // FAST_K 只在首拍直取 RAM 输出，后续拍移位。移位量随单行折叠方式选择。
  logic [1023:0] w_shift;
  logic [1023:0] x_shift [0:3];
  logic [31:0] da_shift [0:3], sa [0:3];
  logic [47:0] sums [0:3];
  logic [3:0] block_done;
  wire direct_in = FAST_K && subgroup==0;
  wire [1023:0] w_data = direct_in ? weight : w_shift;
  wire [1023:0] x_data [0:3];
  wire [31:0] da_data [0:3];
  wire [47:0] partial [0:3][0:REDUCE][0:SLICES-1];
  wire [SLICES-1:0] complete [0:3];
  logic [47:0] pair0, pair1, combined;
  logic [1:0] combined_v;

  always_ff @(posedge clk) begin
    if (state==CAPTURE) w_shift <= weight;
    else if (issue) w_shift <= fold ? w_data >> (32*K_PAR) : w_data >> (8*K_PAR);
  end
  for (genvar j=0; j<4; j++) begin : g_col
    wire in_rows = group_row+8'(j)<m;
    assign act_ren[j] = fetch_block && in_rows;
    assign x_data[j] = direct_in ? act_rdata[j*1024+:1024] : x_shift[j];
    assign da_data[j] = direct_in ? act_rscale[j*64+32+:32] : da_shift[j];
    always_ff @(posedge clk) begin
      if (state==CAPTURE || (issue && direct_in)) begin
        if (block_idx==0) sa[j] <= act_rscale[j*64+:32];
      end
      if (state==CAPTURE) begin
        x_shift[j] <= act_rdata[j*1024+:1024];
        da_shift[j] <= act_rscale[j*64+32+:32];
      end else if (issue && in_rows) begin
        x_shift[j] <= fold ? x_data[j] >> (32*K_PAR) : x_data[j] >> (8*K_PAR);
        if (fold) da_shift[j] <= da_data[j] >> K_PAR;
        else if (K_PAR>=32 || subgroup[0])
          da_shift[j] <= da_data[j] >> (K_PAR==16 ? 8 : K_PAR/4);
        else da_shift[j] <= da_data[j];
      end
    end

    for (genvar p=0; p<SLICES; p++) begin : g_seg
      // FOLD_M1=0 时不生成跨列取数。静态索引在所有 K_PAR 下均位于块内。
      localparam int F = FOLD_M1 ? (j*SLICES+p)%8 : p;
      hsa_mxu_dot16 u_dot (
        .clk(clk), .rst(rst),
        .first_block(block_idx==0 && subgroup==0),
        .last_group(last_step && (!OVERLAP_K || final_k)),
        .issue(issue && (fold || in_rows)),
        .act(fold ? x_data[0][F*128+:128] : x_data[j][p*128+:128]),
        .weight(fold ? w_data[F*128+:128] : w_data[p*128+:128]),
        .da(fold ? da_data[0][(F/2)*8+:8] : da_data[j][(p/2)*8+:8]),
        .dw(dw), .accum(partial[j][0][p]), .block_done(complete[j][p])
      );
    end
    // 只在点积末尾归并并行部分和，每级延迟一拍，与有效标记同行。
    wire [REDUCE:0] done_pipe;
    assign done_pipe[0] = complete[j][0];
    for (genvar st=0; st<REDUCE; st++) begin : g_stage
      logic tag;
      always_ff @(posedge clk) tag <= !rst && done_pipe[st];
      assign done_pipe[st+1] = tag;
      for (genvar q=0; q<(SLICES>>(st+1)); q++) begin : g_pair
        logic [47:0] value;
        always_ff @(posedge clk) if (done_pipe[st])
          value <= partial[j][st][q*2] + partial[j][st][q*2+1];
        assign partial[j][st+1][q] = value;
      end
    end
    assign sums[j] = partial[j][REDUCE][0];
    assign block_done[j] = done_pipe[REDUCE];
  end
  always_ff @(posedge clk) begin
    combined_v <= rst ? 2'b0 : {combined_v[0],fold && block_done[0]};
    if (fold && block_done[0]) begin
      pair0 <= sums[0]+sums[1];
      pair1 <= sums[2]+sums[3];
    end
    if (combined_v[0]) combined <= pair0+pair1;
  end

  // 共享一条后处理流水。四列累加寄存器保留到最后结果提交。
  logic [31:0] alpha [0:3], maximum [0:3];
  logic [31:0] prior, result_q, result;
  logic valid;
  // 仅单行非 RMAX。锁住输出地址与 Sw，允许下一列在上一列后处理期间点积。
  // 旧值和 alpha 在后续 SELECT_ROW 放行前不变。valid 只占一拍，拒写由结果槽吸收。
  wire overlap_out = EPI_OVERLAP && stream && !rmax;
  logic out_pending, out_valid;
  logic [31:0] out_addr, out_data, out_sw;
  hsa_mxu_epilogue u_epi (
    .clk(clk),
    .rst(rst),
    .fire(state==SCALE),
    .raw(fold ? combined : sums[lane]),
    .sw(overlap_out ? out_sw : (next_column ? saved_sw : sw)),
    .sa(sa[lane]),
    .old(prior),
    .alpha(alpha[lane]),
    .acc(add_old),
    .ascale(ascale),
    .result(result),
    .valid(valid)
  );

  // 单槽输出。TMEM 读写互斥。读丢失时冻结地址，写只按 G3 授权提交。
  wire want_rd = !rst && (state==FACTOR_REQ || state==OLD_REQ);
  wire want_wr = !rst && (overlap_out ? out_valid : (state==DRAIN || state==WRITE_MAX));
  wire [31:0] rd_addr = state==FACTOR_REQ ? cmd.w2+{30'd0,lane} : y_addr;
  // MXU_TQ 读端独立，重放期间原请求保持。TMEM 内部屏蔽重复发起。
  localparam bit TQ = C.TMEM_IMPL==3 && C.TMEM_RPL!=0;
  wire rd_take = want_rd && (TQ ? !mx_lost : mxu_gnt);
  wire wr_take = want_wr && mxu_gnt;
  always_ff @(posedge clk) begin
    if (rst) begin
      out_pending <= 0;
      out_valid <= 0;
    end else if (overlap_out) begin
      if (state==SCALE) begin
        out_pending <= 1;
        out_addr <= y_addr;
        out_sw <= next_column ? saved_sw : sw;
      end
      if (valid) begin
        out_valid <= 1;
        out_data <= result;
      end
      if (wr_take) begin
        out_pending <= 0;
        out_valid <= 0;
      end
    end
  end
  always_comb begin
    mx_ren='0;
    mx_raddr='0;
    mx_rben='0;
    mx_rbad='0;
    mx_wen='0;
    mx_waddr='0;
    mx_wdata='0;
    if (want_rd) begin
      mx_ren[0]=1'b1;
      mx_raddr[31:0]=rd_addr;
      mx_rben[rd_addr[2:0]]=1'b1;
      mx_rbad[rd_addr[2:0]*32+:32]=rd_addr;
    end
    if (want_wr) begin
      mx_wen[0]=1'b1;
      mx_waddr[31:0]=overlap_out ? out_addr : ((state==DRAIN) ? y_addr : max_addr);
      mx_wdata[31:0]=overlap_out ? out_data : ((state==DRAIN) ? result_q : maximum[lane]);
    end
  end

  assign mxu_rdy = !rst && state==IDLE;
  assign mxu_done = !rst && state==RETIRE;
  assign mxu_err = mxu_done ? fault : ERR_NONE;
  always_ff @(posedge clk) begin
    if (rst) begin
      state <= IDLE;
      fault <= ERR_NONE;
      cmd <= '0;
      group_row <= 0;
      lane <= 0;
      col <= 0;
      block_idx <= 0;
      subgroup <= 0;
    end else case (state)
      IDLE: if (mxu_start) begin
        cmd <= mxu_cmd;
        fault <= ERR_NONE;
        state <= WAIT_GO;
      end
      WAIT_GO: if (mxu_go) state <= CHECK_CMD;
      CHECK_CMD: begin
        if (invalid_mode || invalid_addr) begin
          fault <= invalid_mode ? ERR_CONFIG : ERR_RANGE;
          state <= RETIRE;
        end else begin
          code_base <= cmd.w1;
          scale_base <= cmd.w2;
          lane <= 0;
          col <= 0;
          state <= ascale ? FACTOR_REQ : LOAD_ROW;
        end
      end
      FACTOR_REQ: if (rd_take) state <= FACTOR_RET;
      FACTOR_RET: begin
        alpha[lane] <= mx_rdata[31:0];
        if ({6'd0,lane}+8'd1==m) begin
          lane <= 0;
          state <= LOAD_ROW;
        end else begin
          lane <= lane+1'b1;
          state <= FACTOR_REQ;
        end
      end
      LOAD_ROW: begin
        group_row <= 0;
        block_idx <= 0;
        state <= FILL_ROW;
      end
      FILL_ROW: if (loaded) state <= READ_BLOCK;
      READ_BLOCK: begin
        if (recycle) begin
          code_base <= code_base+cmd.w5;
          scale_base <= scale_base+cmd.w7;
        end
        subgroup <= 0;
        state <= FAST_K ? DOT : CAPTURE;
      end
      CAPTURE: begin
        subgroup <= 0;
        state <= DOT;
      end
      DOT: begin
        subgroup <= subgroup+1'b1;
        // 前一块的偏移与首项标签均已进管线。共享累加器仍然严格按发射顺序更新。
        if (last_step) begin
          subgroup <= 0;
          if (recycle) begin
            code_base <= code_base+cmd.w5;
            scale_base <= scale_base+cmd.w7;
          end
          if (OVERLAP_K && !final_k) begin
            block_idx <= block_idx+1'b1;
            state <= FAST_K ? DOT : READ_BLOCK;
          end else state <= SUM_WAIT;
        end
      end
      SUM_WAIT: if (fold ? combined_v[1] : block_done[0]) begin
        if (final_k) begin
          lane <= 0;
          state <= SELECT_ROW;
        end else begin
          block_idx <= block_idx+1'b1;
          state <= READ_BLOCK;
        end
      end
      SELECT_ROW: if (!overlap_out || !out_pending) state <= add_old ? OLD_REQ : SCALE;
      OLD_REQ: if (rd_take) state <= OLD_RET;
      OLD_RET: begin
        prior <= mx_rdata[31:0];
        state <= SCALE;
      end
      SCALE: begin
        if (!overlap_out) state <= RESULT_WAIT;
        else if (next_column) begin
          col <= col+16'd1;
          block_idx <= 0;
          state <= FILL_ROW;
        end else state <= DRAIN; // 最终完成以有效写提交为准
      end
      RESULT_WAIT: if (valid) begin
        result_q <= result;
        if (rmax) maximum[lane] <= col==0 ? result : otpu_fp::fp_max(maximum[lane],result);
        state <= DRAIN;
      end
      DRAIN: if (wr_take) begin
        if (!last_lane) begin
          lane <= lane+1'b1;
          state <= SELECT_ROW;
        end else if (group_row+8'd4<m) begin
          group_row <= group_row+8'd4;
          block_idx <= 0;
          state <= READ_BLOCK;
        end else if (col+16'd1!=n) begin
          col <= col+16'd1;
          if (stream) begin
            block_idx <= 0;
            state <= FILL_ROW;
          end else begin
            code_base <= code_base+cmd.w5;
            scale_base <= scale_base+cmd.w7;
            state <= LOAD_ROW;
          end
        end else begin
          lane <= 0;
          state <= rmax ? WRITE_MAX : RETIRE;
        end
      end
      WRITE_MAX: if (wr_take) begin
        if (row_id+1'b1==m) state <= RETIRE;
        else lane <= lane+1'b1;
      end
      RETIRE: state <= IDLE;
      default: begin
        fault <= ERR_PROTOCOL;
        state <= RETIRE;
      end
    endcase
  end

  // 运行期累计，复位清零。stall 为事件并集，不与各分项相加。
  always_ff @(posedge clk) begin
    if (rst) mxu_perf <= '0;
    else begin
      mxu_perf.valid <= 1'b1;
      if (state!=IDLE && state!=RETIRE)
        mxu_perf.busy_cycles <= mxu_perf.busy_cycles+1'b1;
      if ((state==WAIT_GO && !mxu_go) || pf_starve || (want_rd && !rd_take) ||
          (want_wr && !wr_take))
        mxu_perf.stall_cycles <= mxu_perf.stall_cycles+1'b1;
      if (wr_take) mxu_perf.commits <= mxu_perf.commits+1'b1;
    end
  end

`ifndef SYNTHESIS
  always_ff @(posedge clk) if (!rst) begin
    if (overlap_out && ((out_pending && (state==SCALE || mxu_done || want_rd)) ||
        (valid && (!out_pending || out_valid)) || (out_valid && !out_pending)))
      $fatal(1,"MXU result slot invalid");
    if (mxu_start && !mxu_rdy) $fatal(1,"MXU start when busy");
    if (mxu_go && state!=WAIT_GO) $fatal(1,"MXU go without pending command");
    if (mxu_done && (want_wr || want_rd || mxu_b_req || mxu_a_req))
      $fatal(1,"MXU retired with side effects");
    if ((|block_done) && block_done!=
        ((fold || m-group_row>=4) ? 4'hf : ((4'b1 << (m-group_row))-1'b1)))
      $fatal(1,"MXU column completion mismatch");
  end
`endif
endmodule
`default_nettype wire
