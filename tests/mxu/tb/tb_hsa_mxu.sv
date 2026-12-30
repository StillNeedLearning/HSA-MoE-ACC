// B 版 W8 MXU 事务与数值自检 / Standalone MXU testbench.
// 负沿送激励，正沿检查 DUT 采样值，模拟存储的同步返回在下周期有效。
// DDR A/B 独立按请求顺序返回，不支持对返回回压。TMEM 读丢失时重试。
module tb_hsa_mxu #(
  parameter int VARIANT = 1,
  parameter int K_PAR = 16,
  parameter int FOLD_M1 = 0,
  parameter int STREAM_ROWS = 0,
  parameter int FAST_K = 0,
  parameter int EPI_OVERLAP = 0,
  parameter int ROW_PINGPONG = 0
);
  import hsa_config_pkg::*;
  import hsa_isa_pkg::*;
  localparam config_t C = preset(PROFILE_B);
  localparam int CODE = 'h100000, SCALE = 'h80000, ALPHA = 64, OUT = 128;
  localparam int MAX_BLOCKS = 131072, MAX_LINES = 32768;

  logic clk;
  logic rst;
  logic clk_f;
  hsa_types_pkg::cmd_t mxu_cmd;
  logic mxu_start;
  logic mxu_go;
  logic mxu_rdy;
  logic mxu_done;
  hsa_types_pkg::error_t mxu_err;
  hsa_types_pkg::perf_t mxu_perf;
  logic [C.ULANES-1:0] mx_ren;
  logic [C.ULANES*32-1:0] mx_raddr;
  logic [C.LANES-1:0] mx_rben;
  logic [C.LANES*32-1:0] mx_rbad;
  logic [C.ULANES*32-1:0] mx_rdata;
  logic [C.ULANES-1:0] mx_wen;
  logic [C.ULANES*32-1:0] mx_waddr;
  logic [C.ULANES*32-1:0] mx_wdata;
  logic mxu_gnt;
  logic mx_lost;
  logic [C.MCOLS-1:0] act_ren;
  logic act_ruse;
  logic [16-1:0] act_rblk;
  logic [16-1:0] act_rblk2;
  logic [C.MCOLS-1:0] act_rhi;
  logic [8-1:0] act_rgrp;
  logic [C.MCOLS*C.D*8-1:0] act_rdata;
  logic [C.MCOLS*64-1:0] act_rscale;
  logic mxu_b_req;
  logic [C.AW-1:0] mxu_b_addr;
  logic mxu_b_gnt;
  logic mxu_b_rvalid;
  logic [C.D*8-1:0] mxu_b_rdata;
  logic mxu_a_req;
  logic [C.AW-1:0] mxu_a_addr;
  logic mxu_a_gnt;
  logic mxu_a_rvalid;
  logic [256-1:0] mxu_a_rdata;
  logic [bits_for(C.FIFO_DEPTH+1)-1:0] pf_level;
  logic pf_starve;
  logic pf_blocked;
  logic pf_req;
  logic [C.AW-1:0] pf_code_addr;
  logic [C.AW-1:0] pf_scale_addr;
  hsa_types_pkg::tag_t pf_tag;
  logic [bits_for(C.PREFETCH_SLOTS+1)-1:0] pf_credit;
  logic pf_grant;
  hsa_types_pkg::tag_t pf_return_tag;
  logic mxu_fwd_valid;
  logic [C.ULANES*32-1:0] mxu_fwd_data;
  logic [C.ULANES-1:0] mxu_fwd_mask;
  logic [8-1:0] mxu_fwd_row;
  logic [16-1:0] mxu_fwd_blk;
  logic [32-1:0] mxu_fwd_dst;
  logic mxu_fwd_first;
  logic mxu_fwd_last;
  hsa_types_pkg::tag_t mxu_fwd_tag;
  logic mxu_fwd_ready;

  wire probe_r0, probe_issue;
  wire [4:0] probe_state;
  wire [7:0] probe_base_row;
  hsa_mxu #(.PROFILE(PROFILE_B), .VARIANT(VARIANT), .HSA_SCAFFOLD(1'b0),
            .K_PAR(K_PAR), .FOLD_M1(FOLD_M1), .STREAM_ROWS(STREAM_ROWS), .FAST_K(FAST_K),
            .EPI_OVERLAP(EPI_OVERLAP), .ROW_PINGPONG(ROW_PINGPONG)) u_dut (
    .clk(clk),
    .rst(rst),
    .clk_f(clk_f),
    .mxu_cmd(mxu_cmd),
    .mxu_start(mxu_start),
    .mxu_go(mxu_go),
    .mxu_rdy(mxu_rdy),
    .mxu_done(mxu_done),
    .mxu_err(mxu_err),
    .mxu_perf(mxu_perf),
    .mx_ren(mx_ren),
    .mx_raddr(mx_raddr),
    .mx_rben(mx_rben),
    .mx_rbad(mx_rbad),
    .mx_rdata(mx_rdata),
    .mx_wen(mx_wen),
    .mx_waddr(mx_waddr),
    .mx_wdata(mx_wdata),
    .mxu_gnt(mxu_gnt),
    .mx_lost(mx_lost),
    .act_ren(act_ren),
    .act_ruse(act_ruse),
    .act_rblk(act_rblk),
    .act_rblk2(act_rblk2),
    .act_rhi(act_rhi),
    .act_rgrp(act_rgrp),
    .act_rdata(act_rdata),
    .act_rscale(act_rscale),
    .mxu_b_req(mxu_b_req),
    .mxu_b_addr(mxu_b_addr),
    .mxu_b_gnt(mxu_b_gnt),
    .mxu_b_rvalid(mxu_b_rvalid),
    .mxu_b_rdata(mxu_b_rdata),
    .mxu_a_req(mxu_a_req),
    .mxu_a_addr(mxu_a_addr),
    .mxu_a_gnt(mxu_a_gnt),
    .mxu_a_rvalid(mxu_a_rvalid),
    .mxu_a_rdata(mxu_a_rdata),
    .pf_level(pf_level),
    .pf_starve(pf_starve),
    .pf_blocked(pf_blocked),
    .pf_req(pf_req),
    .pf_code_addr(pf_code_addr),
    .pf_scale_addr(pf_scale_addr),
    .pf_tag(pf_tag),
    .pf_credit(pf_credit),
    .pf_grant(pf_grant),
    .pf_return_tag(pf_return_tag),
    .mxu_fwd_valid(mxu_fwd_valid),
    .mxu_fwd_data(mxu_fwd_data),
    .mxu_fwd_mask(mxu_fwd_mask),
    .mxu_fwd_row(mxu_fwd_row),
    .mxu_fwd_blk(mxu_fwd_blk),
    .mxu_fwd_dst(mxu_fwd_dst),
    .mxu_fwd_first(mxu_fwd_first),
    .mxu_fwd_last(mxu_fwd_last),
    .mxu_fwd_tag(mxu_fwd_tag),
    .mxu_fwd_ready(mxu_fwd_ready)
  );

  hsa_mxu_sva u_sva (
    .clk(clk), .rst(rst), .start(mxu_start), .rdy(mxu_rdy), .go(mxu_go), .done(mxu_done),
    .a_req(mxu_a_req), .a_gnt(mxu_a_gnt), .b_req(mxu_b_req), .b_gnt(mxu_b_gnt),
    .a_addr(mxu_a_addr), .b_addr(mxu_b_addr), .ren(mx_ren), .wen(mx_wen),
    .raddr(mx_raddr), .waddr(mx_waddr), .wdata(mx_wdata),
    .t_gnt(mxu_gnt), .lost(mx_lost), .act_use(act_ruse),
    .starve(pf_starve), .perf(mxu_perf)
  );

  assign probe_r0 = 1'b0;
  assign probe_issue = u_dut.g_base.u_w8.issue;
  assign probe_state = u_dut.g_base.u_w8.state;
  assign probe_base_row = u_dut.g_base.u_w8.group_row;

  always #5 clk = ~clk;
  assign clk_f = clk;
  assign pf_grant = 0;
  assign pf_return_tag = '0;
  assign pf_credit = '0;
  assign mxu_fwd_ready = 0;

  int m,n,kb,k0,ab,flags,ors,rs,srs;
  logic [1023:0] act [2048], codes [MAX_BLOCKS];
  logic [63:0] sa [2048];
  logic [255:0] scales [MAX_LINES];
  logic [31:0] mem[32768], golden[32768];
  bit expected[32768];
  int cycle, commits, need, done_count, a_count, b_count, waits, losses;
  int seed, latency_a, latency_b, hold_writes, first_a, first_b;
  int a_due[$], b_due[$], a_lines[$], b_blocks[$];
  logic [255:0] t_ret;
  logic [4095:0] act_ret;
  logic [255:0] scale_ret;
  bit negative, random_stall, replay;
  int inject_reset;
  int fd;
  string filename;
  hsa_types_pkg::cmd_t command;

  // 每个事务一份互斥周期账。额外事件允许重叠，不参与周期和。
  // R0 用 run_r0.py 注入 pop/cg 探针。未观测的 R0 流水段统一列为 other。
  int ctl_ticks, load_ticks, act_ticks, issue_ticks, sum_ticks, epi_ticks, wb_ticks;
  int a_wait, b_wait, starved, blocked, act_rows, active_macs, bw_gap, debt;
  int pf_stall_a, pf_stall_b;
  bit measuring;
  task automatic account;
    int rows, width;
    width = (probe_r0 ? 128 : K_PAR);
    rows = m - int'(probe_base_row);
    if (rows>4) rows=4;
    if (!probe_r0 && FOLD_M1!=0 && m==1) rows=4;
    if (probe_issue) begin
      if (rows<=0) $fatal(1,"issue with no rows");
      active_macs+=rows*width;
      issue_ticks++;
    end else if (probe_r0) begin
      if (mxu_start || mxu_go || mxu_done) ctl_ticks++;
      else if (pf_starve) load_ticks++;
      else sum_ticks++; // R0: other，含并行排空、结果 FIFO 与非权重停顿
    end else begin
      // hsa_mxu_w8.state，从 IDLE=0 至 RETIRE=18。DOT 必须伴随 issue。
      case (probe_state)
        0,1,2,18: ctl_ticks++;              // 命令、等待 go、合法性和退休
        5,6: load_ticks++;                  // LOAD_ROW / FILL_ROW
        7,8: act_ticks++;                   // READ_BLOCK / CAPTURE
        10: sum_ticks++;                    // SUM_WAIT
        3,4,11,12,13,14,15: epi_ticks++;    // 系数、ACC、浮点和等待结果
        16,17: wb_ticks++;                  // DRAIN / WRITE_MAX，含拒写
        default: $fatal(1,"unknown/non-issuing state %0d",probe_state);
      endcase
    end
    // 额外事件：等待请求授权、待响应、全行等待和阻塞均可与其他操作重叠。
    if (mxu_a_req && !mxu_a_gnt) a_wait++;
    if (mxu_b_req && !mxu_b_gnt) b_wait++;
    if (a_due.size()>0) pf_stall_a++;
    if (b_due.size()>0) pf_stall_b++;
    if (pf_starve) starved++;
    if (pf_blocked) blocked++;
    for (int i=0;i<4;i++) if (act_ren[i]) act_rows++;
  endtask

  // 文件布局见测试向量生成脚本。每一项为一行十六进制，小端 lane0 位于最低位。
  task automatic read_vector;
    int unused;
    logic [31:0] maximum;
    fd = $fopen(filename, "r");
    if (fd == 0) $fatal(1, "cannot open %s",filename);
    if ($fscanf(fd,"%h %h %h %h %h %h %h %h %h",m,n,kb,k0,ab,flags,ors,rs,srs)!=9)
      $fatal(1,"bad header");
    if (m<1 || n<1 || kb<1 || kb>128 || m>16 || m*ors+OUT+m>32768 ||
        n*kb>MAX_BLOCKS || (n*srs+31)/32>MAX_LINES) $fatal(1,"fixture outside TB capacity");
    for (int j=0;j<m*kb;j++) if ($fscanf(fd,"%h",act[j])!=1) $fatal(1,"act");
    for (int j=0;j<m*kb;j++) if ($fscanf(fd,"%h",sa[j])!=1) $fatal(1,"sa");
    for (int j=0;j<n*kb;j++) if ($fscanf(fd,"%h",codes[j])!=1) $fatal(1,"codes");
    for (int j=0;j<(n*srs+31)/32;j++) if ($fscanf(fd,"%h",scales[j])!=1) $fatal(1,"scales");
    for (int j=0;j<m;j++) for (int i=0;i<n;i++)
      if ($fscanf(fd,"%h",mem[OUT+j*ors+i])!=1) $fatal(1,"old");
    for (int j=0;j<m;j++) if ($fscanf(fd,"%h",mem[ALPHA+j])!=1) $fatal(1,"alpha");
    for (int j=0;j<m;j++) for (int i=0;i<n;i++)
      if ($fscanf(fd,"%h",golden[OUT+j*ors+i])!=1) $fatal(1,"Y");
    for (int j=0;j<m;j++) begin
      if ($fscanf(fd,"%h",maximum)!=1) $fatal(1,"max");
      if (flags[2]) golden[OUT+m*ors+j] = maximum;
    end
    unused = $fscanf(fd,"%h",maximum);
    if (unused==1) $fatal(1,"trailing data");
    $fclose(fd);
  endtask

  // 用 1 × 1、零值、-128 × 127 得到可精确编码的整数参考。非连续 stride 留保护空位。
  task automatic directed(input int rows, cols, blocks, pattern);
    m=rows; n=cols; kb=blocks; k0=0; ab=1; flags=1; ors=n+3; rs=(kb+1)*128; srs=0;
    for(int j=0;j<m*kb;j++) begin
      act[j] = pattern==0 ? {128{8'h01}} : pattern==1 ? '0 : {128{8'h80}};
      sa[j] = 64'h00000000_3f800000;
    end
    for(int j=0;j<n*kb;j++) codes[j] = pattern==2 ? {128{8'h7f}} : {128{8'h01}};
    for(int j=0;j<m;j++) for(int i=0;i<n;i++)
      golden[OUT+j*ors+i] = pattern==2 ? 32'hc9fe0000 : pattern==1 ? 0 :
                            kb==1 ? 32'h43000000 : kb==2 ? 32'h43800000 : 32'h44000000;
  endtask

  // 下降沿准备下一次正沿输入。每次响应即消费该队首，不等待 MXU 的 ready。
  task automatic step;
    int idx, off, row, addr, blk;
    mxu_a_gnt = !random_stall || ($urandom_range(0,3)!=0);
    mxu_b_gnt = !random_stall || ($urandom_range(0,3)!=0);
    // MEM-B 共享带宽模型：32B 一份，A=1，B=4，每拍偿还 4/bw_gap 份。
    // 可提前授予一次 A+B，欠账拍两口统一阻塞。R0 可能要求同拍授权。
    // 只限制请求接受，不把模型近似误报成 AXI 的传输时序。
    if (debt>0) begin
      mxu_a_gnt=0;
      mxu_b_gnt=0;
    end
    mxu_gnt = !random_stall || ($urandom_range(0,3)!=0);
    mx_lost = 0;
    mxu_a_rvalid = 0; mxu_a_rdata='0;
    mxu_b_rvalid = 0; mxu_b_rdata='0;
    act_rdata=act_ret; act_rscale=scale_ret; mx_rdata=t_ret;
    if (!rst && a_due.size()>0 && a_due[0]<=cycle) begin
      idx=a_due.pop_front();
      idx=a_lines.pop_front();
      mxu_a_rvalid=1; mxu_a_rdata=scales[idx];
      if(first_a<0) first_a=cycle;
    end
    if (!rst && b_due.size()>0 && b_due[0]<=cycle) begin
      idx=b_due.pop_front();
      idx=b_blocks.pop_front();
      mxu_b_rvalid=1; mxu_b_rdata=codes[idx];
      if(first_b<0) first_b=cycle;
    end
    #1;
    // 零延迟模式用于覆盖首次请求与首次返回同拍，普通模式仍使用两条独立队列。
    if (!rst && latency_a==0 && mxu_a_req && mxu_a_gnt) begin
      off=mxu_a_addr*4-SCALE;
      mxu_a_rvalid=1; mxu_a_rdata=scales[off/32];
      if (first_a<0) first_a=cycle;
    end
    if (!rst && latency_b==0 && mxu_b_req && mxu_b_gnt) begin
      off=mxu_b_addr*4-CODE;
      mxu_b_rvalid=1; mxu_b_rdata=codes[(off/rs)*kb+(off%rs)/128];
      if (first_b<0) first_b=cycle;
    end
    if ((|mx_wen) && hold_writes>0) begin
      mxu_gnt=0; hold_writes--;
    end
    // 首次重放成功时刻意拉低写口授权，读返回只等待 !mx_lost。
    if ((|mx_ren) && replay) begin
      mxu_gnt=0;
      if (losses<3) mx_lost=1;
    end
    @(posedge clk);
    if (rst) begin
      debt=0;
      a_due.delete(); b_due.delete(); a_lines.delete(); b_blocks.delete();
      act_ret='0; scale_ret='0; t_ret='0;
    end else begin
      if (measuring) account();
      if (bw_gap>0) begin
        if (mxu_a_req && mxu_a_gnt) debt+=bw_gap;
        if (mxu_b_req && mxu_b_gnt) debt+=4*bw_gap;
        debt = (debt>4) ? debt-4 : 0;
      end
      if (negative && (mxu_a_req || mxu_b_req || act_ruse || (|mx_ren) || (|mx_wen)))
        $fatal(1,"illegal MM had side effects");
      if (mxu_a_req && mxu_a_gnt) begin
        off=mxu_a_addr*4-SCALE;
        if (off<0 || off/32 >= (n*srs+31)/32 || flags[0]) $fatal(1,"invalid A %h",mxu_a_addr);
        if (latency_a!=0) begin
          a_lines.push_back(off/32);
          a_due.push_back(cycle+latency_a);
        end
        a_count++;
      end
      if (mxu_b_req && mxu_b_gnt) begin
        off=mxu_b_addr*4-CODE;
        if (off<0 || off%128!=0 || off/rs>=n || (off%rs)/128>=kb)
          $fatal(1,"invalid B %h",mxu_b_addr);
        if (latency_b!=0) begin
          b_blocks.push_back((off/rs)*kb+(off%rs)/128);
          b_due.push_back(cycle+latency_b);
        end
        b_count++;
      end
      for(int i=0;i<4;i++) if (act_ren[i]) begin
        row=int'(act_rgrp)*4+i;
        blk=int'(act_rblk)-ab;
        if(row>=m || blk<0 || blk>=kb) $fatal(1,"ACT row=%0d block=%0d",row,blk);
        act_ret[i*1024+:1024]=act[row*kb+blk];
        scale_ret[i*64+:64]=sa[row*kb+blk];
      end
      if ((|mx_wen) && !mxu_gnt) waits++;
      if (mx_lost) losses++;
      for(int i=0;i<8;i++) begin
        if (mx_ren[i] && !mx_lost) begin
          addr=mx_raddr[i*32+:32];
          if (mx_rben !== (8'b1 << addr[2:0]) || mx_rbad[addr[2:0]*32+:32] !== addr)
            $fatal(1,"bad TMEM bank request");
          if (addr<0 || addr>=32768 || (!expected[addr] &&
              !(flags[3] && addr>=ALPHA && addr<ALPHA+m))) $fatal(1,"invalid read %0d",addr);
          t_ret[i*32+:32]=mem[addr];
        end
        if (mx_wen[i] && mxu_gnt) begin
          addr=mx_waddr[i*32+:32];
          if (addr<0 || addr>=32768 || !expected[addr]) $fatal(1,"extra TMEM write %0d",addr);
          if (golden[addr] !== mx_wdata[i*32+:32])
            $fatal(1,"cycle=%0d addr=%0d expected=%08h got=%08h",cycle,addr,golden[addr],mx_wdata[i*32+:32]);
          expected[addr]=0;
          mem[addr]=mx_wdata[i*32+:32];
          commits++;
        end
      end
      if (mxu_done) begin
        done_count++;
        if (done_count!=1 || commits!=need || a_due.size()!=0 || b_due.size()!=0)
          $fatal(1,"done with wrong commits=%0d expected=%0d outstanding A=%0d B=%0d",
                 commits,need,a_due.size(),b_due.size());
        if ((mxu_err!=hsa_types_pkg::ERR_NONE)!=negative)
          $fatal(1,"wrong status %0d negative=%0d",mxu_err,negative);
      end
    end
    cycle++;
    @(negedge clk);
  endtask

  // 统一执行一个时钟，避免模拟器内联重复生成大型记分板。
  event tick_req, tick_done;
  initial forever begin
    @tick_req;
    step();
    -> tick_done;
  end
  task automatic tick;
    -> tick_req;
    @tick_done;
  endtask

  // 按事务而非预估延迟检查完成。途中复位同时隔离 BFM 旧返回。
  task automatic launch(input int bad, delay_go);
    int start_cycle;
    command='0;
    command.op = OP_MM;
    command.flags=flags[7:0];
    command.w1=CODE;
    command.w2=flags[3] ? ALPHA : flags[0] ? 0 : SCALE;
    command.w3=OUT;
    command.w4={k0[7:0],kb[7:0],n[15:0]};
    command.w5=rs;
    command.w6={ab[7:0],m[7:0],ors[15:0]};
    command.w7=srs;
    case (bad)
      1: command.w4[15:0]=0;
      2: command.flags=F_PAIR;
      3: command.w3=32768;
      4: command.flags=8'h20;
      5: command.w1=32'h8000_0000;
      6: command.w1h=1;
      7: command.w6[31:24]=128;
      8: command.w4[23:16]=0;
      9: command.w6[23:16]=0;
      10: command.w5=1;
      11: command.flags=F_ASCALE;
      12: command.lg=1;
      13: command.w7[31]=1;
      14: begin command.w3=32767; command.flags=F_UNIT|F_RMAX; end
      15: begin command.w2=32'h7fff_fffc; command.flags=0; end
      16: begin command.w3=32'hffff_ffff; command.w4[15:0]=2; end
      17: begin command.w6[23:16]=2; command.w6[15:0]=0; end
      default: ;
    endcase
    negative=bad!=0;
    need=negative ? 0 : m*n+(flags[2] ? m : 0);
    for (int j=0;j<m;j++) begin
      for (int i=0;i<n;i++) expected[OUT+j*ors+i]=1;
      if (flags[2]) expected[OUT+m*ors+j]=1;
    end
    done_count=0; commits=0; a_count=0; b_count=0; waits=0; losses=0;
    first_a=-1; first_b=-1;
    repeat (20) begin
      if (mxu_rdy) break;
      tick();
    end
    if (!mxu_rdy) $fatal(1,"no rdy");
    ctl_ticks=0; load_ticks=0; act_ticks=0; issue_ticks=0; sum_ticks=0;
    epi_ticks=0; wb_ticks=0; a_wait=0; b_wait=0; starved=0; blocked=0;
    act_rows=0; active_macs=0; pf_stall_a=0; pf_stall_b=0; debt=0;
    measuring=!negative && inject_reset==0;
    start_cycle=cycle;
    mxu_start=1; mxu_cmd=command;
    tick();
    mxu_start=0; mxu_cmd='0;
    repeat (delay_go) tick();
    mxu_go=1;
    tick();
    mxu_go=0;
    if (inject_reset!=0) begin
      repeat (1000) begin
        if (inject_reset==1 && b_count!=0) break;
        if (inject_reset==2 && act_ruse) begin
          repeat (6) tick();
          break;
        end
        if (inject_reset==3 && (|mx_wen)) break;
        tick();
      end
      if (b_count==0 || (inject_reset==1 && b_due.size()==0))
        $fatal(1,"reset case needs pending response");
      if (inject_reset==3 && !(|mx_wen)) $fatal(1,"missing blocked write");
      rst=1; repeat (3) tick(); rst=0; repeat (8) tick();
      if (done_count!=0 || commits!=0) $fatal(1,"stale output");
    end else begin
      while (done_count==0 && cycle-start_cycle<5000+400*m*n*kb) tick();
      if (done_count==0) $fatal(1,"timeout at %0d, M/N/KB=%0d/%0d/%0d",cycle,m,n,kb);
      if (!negative && b_count!=n*kb) $fatal(1,"missing B");
      if (!negative && !flags[0]) begin
        if (first_a<0 || first_b<0) $fatal(1,"missing response");
        if (bw_gap==0 && latency_a>latency_b+10 && first_a<=first_b) $fatal(1,"B-first case not exercised");
        if (bw_gap==0 && latency_b>latency_a+10 && first_b<=first_a) $fatal(1,"A-first case not exercised");
      end
      if (replay && flags[1] && !negative && losses==0) $fatal(1,"no replay");
      if (measuring) begin
        measuring=0;
        if (active_macs!=m*n*kb*128) $fatal(1,"valid MAC mismatch %0d vs %0d",active_macs,m*n*kb*128);
        if (cycle-start_cycle!=ctl_ticks+load_ticks+act_ticks+issue_ticks+sum_ticks+epi_ticks+wb_ticks)
          $fatal(1,"incomplete cycle accounting");
        $display("ARRAY r0=%0d variant=%0d K_PAR=%0d fold=%0d stream=%0d fast=%0d async_out=%0d pingpong=%0d gap=%0d ctrl=%0d load=%0d act=%0d issue=%0d sum_other=%0d epi=%0d wb=%0d mac=%0d a_deny=%0d b_deny=%0d a_pending=%0d b_pending=%0d starve=%0d blocked=%0d act_rows=%0d",
                 probe_r0,VARIANT,K_PAR,FOLD_M1,STREAM_ROWS,FAST_K,EPI_OVERLAP,ROW_PINGPONG,bw_gap,ctl_ticks,load_ticks,
                 act_ticks,issue_ticks,sum_ticks,epi_ticks,wb_ticks,active_macs,a_wait,b_wait,
                 pf_stall_a,pf_stall_b,starved,blocked,act_rows);
      end
      $display("MM M=%0d N=%0d KB=%0d flags=%02h bad=%0d cycles=%0d writes=%0d A=%0d B=%0d deny=%0d replay=%0d",
               m,n,kb,flags[7:0],bad,cycle-start_cycle,commits,a_count,b_count,waits,losses);
    end
  endtask

  initial begin
    clk=0; rst=1; mxu_start=0; mxu_go=0; mxu_cmd='0;
    cycle=0; negative=0; replay=0; random_stall=0; inject_reset=0;
    latency_a=1; latency_b=1; hold_writes=0;
    measuring=0; bw_gap=0; debt=0;
    if (!$value$plusargs("seed=%d",seed)) seed=1;
    if (!$value$plusargs("bw_gap=%d",bw_gap)) bw_gap=0;
    if (bw_gap<0 || bw_gap>128) $fatal(1,"bw_gap must be 0..128");
    begin
      int init_seed;
      init_seed=seed;
      void'($urandom(init_seed));
    end
    @(negedge clk);
    repeat (4) tick();
    rst=0;
    if ($value$plusargs("vector=%s",filename)) begin
      read_vector();
      if ($test$plusargs("instant")) begin
        latency_a=0; latency_b=0;
        launch(0,0);
      end else if ($test$plusargs("clean")) begin
        launch(0,0);
      end else begin
        random_stall=1;
        replay=1;
        hold_writes=12;
        if (seed[0]) begin
          latency_a=20; latency_b=1;
        end else begin
          latency_a=1; latency_b=20;
        end
        launch(0,8);
        if (waits<12) $fatal(1,"no write stall");
      end
    end else begin
      directed(1,1,1,0);
      launch(0,12);
      for (int i=1;i<=17;i++) launch(i,2);
      directed(2,7,2,0);
      inject_reset=1; latency_b=20;
      launch(0,3);
      inject_reset=2; latency_b=1;
      launch(0,0);
      inject_reset=3; hold_writes=16;
      launch(0,0);
      inject_reset=0; hold_writes=0;
      launch(0,0);
      random_stall=1;
      hold_writes=32;
      directed(4,17,4,0);
      launch(0,3);
      if (waits<32) $fatal(1,"write pressure absent");
      directed(16,2,128,1);
      ab=0;
      launch(0,3);
      directed(5,9,1,1);
      launch(0,0);
      // 后台写槽仍被阻塞时复位，重启后禁止旧数据提交。
      if (EPI_OVERLAP!=0) begin
        directed(1,7,1,0);
        inject_reset=3; hold_writes=64;
        launch(0,0);
        inject_reset=0; hold_writes=64;
        launch(0,0);
        if (waits<64) $fatal(1,"insufficient async drain pressure");
      end
      directed(1,7,1,2);
      launch(0,1);
    end
    repeat (5) tick();
    $display("PASS MXU seed=%0d vector=%s",seed,filename);
    $finish;
  end
endmodule
