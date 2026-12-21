`timescale 1ns/1ps
`default_nettype none
module tb_hsa_zcu102_shell;
  import hsa_config_pkg::*;
  import hsa_types_pkg::*;
  parameter int PROFILE = PROFILE_A;
  parameter int VARIANT = 1;
  parameter bit BENCH = 0;
  parameter int MEM_LATENCY = 30;
  localparam config_t C = preset(PROFILE);
  logic clk;
  logic rst;
  logic run;
  logic stop_req;
  logic clear_req;
  logic [8*32-1:0] rinit;
  logic ic_inv;
  logic [32-1:0] ic_base;
  logic [32-1:0] ic_n;
  logic halted;
  hsa_types_pkg::error_t seq_error;
  logic [32-1:0] icount;
  logic chain_req;
  logic [C.AW-1:0] chain_addr;
  logic [32-1:0] chain_n;
  logic ic_busy;
  hsa_types_pkg::perf_t seq_perf;
  hsa_types_pkg::perf_t dma_perf;
  hsa_types_pkg::perf_t mxu_perf;
  hsa_types_pkg::perf_t quant_perf;
  hsa_types_pkg::perf_t vpu_perf;
  hsa_types_pkg::perf_t tmem_perf;
  hsa_types_pkg::perf_t actram_perf;
  hsa_types_pkg::perf_t mem_frontend_perf;
  logic [C.NCH-1:0] n_cvalid;
  logic [C.NCH-1:0] n_cwe;
  logic [25*C.NCH-1:0] n_caddr;
  logic [C.NCH-1:0] n_wvalid;
  logic [C.NCH*C.CB*8-1:0] n_wdata;
  logic [C.NCH*C.CB-1:0] n_wmask;
  logic [C.NCH-1:0] n_cready;
  logic [C.NCH-1:0] n_wready;
  logic [C.NCH-1:0] n_rvalid;
  logic [C.NCH*C.CB*8-1:0] n_rdata;
  logic [16*C.NCH-1:0] n_wdone;
  logic [C.NCH-1:0] n_err;
  logic load_req;
  logic [32-1:0] prog_addr;
  logic [32-1:0] prog_n;
  logic loading;
  logic rd_idle;
  logic wr_idle;
  logic frontend_idle;
  hsa_types_pkg::error_t frontend_error;
  logic ctrl_clk;
  logic ctrl_rst_n;
  logic hp_clk;
  logic hp_rst_n;
  logic s_axil_arvalid;
  logic [12-1:0] s_axil_araddr;
  logic [3-1:0] s_axil_arprot;
  logic s_axil_arready;
  logic s_axil_awvalid;
  logic [12-1:0] s_axil_awaddr;
  logic [3-1:0] s_axil_awprot;
  logic s_axil_awready;
  logic s_axil_wvalid;
  logic [32-1:0] s_axil_wdata;
  logic [32/8-1:0] s_axil_wstrb;
  logic s_axil_bready;
  logic s_axil_rready;
  logic s_axil_wready;
  logic s_axil_bvalid;
  logic [2-1:0] s_axil_bresp;
  logic s_axil_rvalid;
  logic [32-1:0] s_axil_rdata;
  logic [2-1:0] s_axil_rresp;
  logic m_hp0_arvalid;
  logic [C.AXI_AW-1:0] m_hp0_araddr;
  logic [3-1:0] m_hp0_arprot;
  logic [8-1:0] m_hp0_arlen;
  logic [3-1:0] m_hp0_arsize;
  logic [2-1:0] m_hp0_arburst;
  logic [4-1:0] m_hp0_arcache;
  logic m_hp0_arlock;
  logic [4-1:0] m_hp0_arqos;
  logic [6-1:0] m_hp0_arid;
  logic m_hp0_arready;
  logic m_hp0_awvalid;
  logic [C.AXI_AW-1:0] m_hp0_awaddr;
  logic [3-1:0] m_hp0_awprot;
  logic [8-1:0] m_hp0_awlen;
  logic [3-1:0] m_hp0_awsize;
  logic [2-1:0] m_hp0_awburst;
  logic [4-1:0] m_hp0_awcache;
  logic m_hp0_awlock;
  logic [4-1:0] m_hp0_awqos;
  logic [6-1:0] m_hp0_awid;
  logic m_hp0_awready;
  logic m_hp0_wvalid;
  logic [C.HP_BITS-1:0] m_hp0_wdata;
  logic [C.HP_BITS/8-1:0] m_hp0_wstrb;
  logic m_hp0_bready;
  logic m_hp0_rready;
  logic m_hp0_wlast;
  logic m_hp0_wready;
  logic m_hp0_bvalid;
  logic [2-1:0] m_hp0_bresp;
  logic m_hp0_rvalid;
  logic [C.HP_BITS-1:0] m_hp0_rdata;
  logic [2-1:0] m_hp0_rresp;
  logic [6-1:0] m_hp0_bid;
  logic [6-1:0] m_hp0_rid;
  logic m_hp0_rlast;
  logic m_hp1_arvalid;
  logic [C.AXI_AW-1:0] m_hp1_araddr;
  logic [3-1:0] m_hp1_arprot;
  logic [8-1:0] m_hp1_arlen;
  logic [3-1:0] m_hp1_arsize;
  logic [2-1:0] m_hp1_arburst;
  logic [4-1:0] m_hp1_arcache;
  logic m_hp1_arlock;
  logic [4-1:0] m_hp1_arqos;
  logic [6-1:0] m_hp1_arid;
  logic m_hp1_arready;
  logic m_hp1_awvalid;
  logic [C.AXI_AW-1:0] m_hp1_awaddr;
  logic [3-1:0] m_hp1_awprot;
  logic [8-1:0] m_hp1_awlen;
  logic [3-1:0] m_hp1_awsize;
  logic [2-1:0] m_hp1_awburst;
  logic [4-1:0] m_hp1_awcache;
  logic m_hp1_awlock;
  logic [4-1:0] m_hp1_awqos;
  logic [6-1:0] m_hp1_awid;
  logic m_hp1_awready;
  logic m_hp1_wvalid;
  logic [C.HP_BITS-1:0] m_hp1_wdata;
  logic [C.HP_BITS/8-1:0] m_hp1_wstrb;
  logic m_hp1_bready;
  logic m_hp1_rready;
  logic m_hp1_wlast;
  logic m_hp1_wready;
  logic m_hp1_bvalid;
  logic [2-1:0] m_hp1_bresp;
  logic m_hp1_rvalid;
  logic [C.HP_BITS-1:0] m_hp1_rdata;
  logic [2-1:0] m_hp1_rresp;
  logic [6-1:0] m_hp1_bid;
  logic [6-1:0] m_hp1_rid;
  logic m_hp1_rlast;
  hsa_zcu102_shell #(.PROFILE(PROFILE), .HSA_SCAFFOLD(0), .VARIANT(VARIANT)) dut (.*);
  assign ctrl_clk = clk;
  assign hp_clk = clk;
  initial clk = 0;
  always #5 clk <= ~clk;
  initial begin #1000000; $fatal(1, "watchdog"); end
  logic [1:0] arready, awready, wready, bvalid, rvalid, rlast;
  logic [1:0] arvalid, awvalid, wvalid, bready, rready, wlast;
  logic [1:0][39:0] araddr, awaddr;
  logic [1:0][127:0] wdata, rdata;
  logic [1:0][15:0] wstrb;
  logic [1:0][1:0] bresp, rresp;
  logic [1:0] hold_b = 0, hold_r = 0, bad_b = 0, bad_r = 0;
  logic [1:0] hold_w = 0;
  logic [31:0] random_bits = 32'h12345678;
  logic [127:0] memory_words [0:127];
  int read_count [0:1];
  logic [511:0] last_read [0:1];
  int loads = 0, runs = 0, clears = 0;
  int cycles=0;
  int bench_count=64;
  int r_debts[2],w_debts[2],r_peak[2],w_peak[2];
  logic check_reads=0;
  logic [511:0] expected_reads[2][128];
  int checked[2];
  always @(posedge clk) begin
    cycles<=cycles+1;
    for(int p=0;p<2;p++) begin
      case({arvalid[p]&&arready[p],rvalid[p]&&rready[p]&&rlast[p]})
        2'b10:r_debts[p]<=r_debts[p]+1;2'b01:r_debts[p]<=r_debts[p]-1;default:;
      endcase
      case({awvalid[p]&&awready[p],bvalid[p]&&bready[p]})
        2'b10:w_debts[p]<=w_debts[p]+1;2'b01:w_debts[p]<=w_debts[p]-1;default:;
      endcase
      if(r_debts[p]>r_peak[p]) r_peak[p]<=r_debts[p];
      if(w_debts[p]>w_peak[p]) w_peak[p]<=w_debts[p];
      assert(r_debts[p]>=0 && r_debts[p]<=(VARIANT==2?4:1));
      assert(w_debts[p]>=0 && w_debts[p]<=(VARIANT==2?4:1));
      if(check_reads && n_rvalid[p]) begin
        assert(n_rdata[p*512+:512]===expected_reads[p][checked[p]]) else $fatal(1,"ordered native data mismatch");
        checked[p]<=checked[p]+1;
      end
    end
  end
  int ar_count [0:1], aw_count [0:1];
  always @(posedge clk) begin
    random_bits <= {random_bits[30:0],random_bits[31]^random_bits[21]^random_bits[1]^random_bits[0]};
    if (load_req) loads <= loads + 1;
    if (run) runs <= runs + 1;
    if (clear_req) clears <= clears + 1;
    for (int i = 0; i < 2; i++) if (n_rvalid[i]) begin
      read_count[i] <= read_count[i]+1;
      last_read[i] <= n_rdata[i*512 +: 512];
    end
    if (C.HP_COUNT == 1)
      assert (!(m_hp1_arvalid || m_hp1_awvalid || m_hp1_wvalid || m_hp1_bready || m_hp1_rready))
        else $fatal(1, "PROFILE_B HP1 emitted a transaction");
  end
  function automatic int word_index(input logic [39:0] address);
    assert (address >= 40'h0020000000 && address < 40'h0060000000)
      else $fatal(1,"physical address outside reserved aperture");
    return (address[30] ? 64 : 0) + int'(address[9:4]);
  endfunction
  for (genvar p = 0; p < 2; p++) begin : slave
    if (VARIANT == 1 && !BENCH) begin : reference_slave
    logic have_aw = 0, pending_b = 0, have_ar = 0;
    int write_index = 0, read_index = 0;
    int wb = 0, rb = 0;
    assign arready[p] = !have_ar && !rvalid[p] && random_bits[p+2];
    assign awready[p] = !have_aw && !pending_b && !bvalid[p] && random_bits[p+4];
    assign wready[p] = have_aw && random_bits[p+6];
    initial begin bvalid[p]=0; rvalid[p]=0; rlast[p]=0; rdata[p]=0; bresp[p]=0; rresp[p]=0; end
    always @(posedge clk) begin
      if (arvalid[p] && arready[p]) begin
        assert ((p == 0 ? m_hp0_arlen : m_hp1_arlen) == 3);
        assert ((p == 0 ? m_hp0_arsize : m_hp1_arsize) == 4);
        assert ((p == 0 ? m_hp0_arburst : m_hp1_arburst) == 1);
        ar_count[p] <= ar_count[p]+1;
        have_ar <= 1; read_index <= word_index(araddr[p]); rb <= 0;
      end
      if (awvalid[p] && awready[p]) begin
        assert ((p == 0 ? m_hp0_awlen : m_hp1_awlen) == 3);
        assert ((p == 0 ? m_hp0_awsize : m_hp1_awsize) == 4);
        assert ((p == 0 ? m_hp0_awburst : m_hp1_awburst) == 1);
        aw_count[p] <= aw_count[p]+1;
        have_aw <= 1; write_index <= word_index(awaddr[p]); wb <= 0;
      end
      if (wvalid[p] && wready[p]) begin
        assert (wlast[p] == (wb == 3)) else $fatal(1,"WLAST mismatch");
        for (int b = 0; b < 16; b++)
          if (wstrb[p][b]) memory_words[write_index+wb][b*8 +: 8] <= wdata[p][b*8 +: 8];
        if (wb == 3) begin have_aw <= 0; pending_b <= 1; end
        else wb <= wb+1;
      end
      if (pending_b && !hold_b[p] && !bvalid[p] && random_bits[p+8]) begin
        pending_b <= 0; bvalid[p] <= 1; bresp[p] <= bad_b[p] ? 2 : 0;
      end
      if (bvalid[p] && bready[p]) bvalid[p] <= 0;
      if (have_ar && !hold_r[p] && !rvalid[p] && random_bits[p+10]) begin
        rvalid[p] <= 1; rdata[p] <= memory_words[read_index+rb];
        rlast[p] <= rb == 3; rresp[p] <= bad_r[p] ? 2 : 0;
      end
      if (rvalid[p] && rready[p]) begin
        rvalid[p] <= 0;
        if (rb == 3) have_ar <= 0;
        else rb <= rb+1;
      end
    end

    end else begin : queued_slave
      int aq[16], rq[16], rt[16], bt[16];
      int ah=0,at=0,an=0,rh=0,rtail=0,rn=0,bh=0,btail=0,bn=0;
      int wb=0,rb=0;
      wire apush=awvalid[p] && awready[p];
      wire apop=wvalid[p] && wready[p] && wlast[p];
      wire rpush=arvalid[p] && arready[p];
      wire rpop=rvalid[p] && rready[p] && rlast[p];
      wire bpop=bvalid[p] && bready[p];
      assign arready[p]=rn<16 && (BENCH || random_bits[p+2]);
      assign awready[p]=an<16 && (BENCH || random_bits[p+4]);
      assign wready[p]=an!=0 && !hold_w[p] && (BENCH || random_bits[p+6]);
      initial begin bvalid[p]=0;rvalid[p]=0;rlast[p]=0;rdata[p]=0;bresp[p]=0;rresp[p]=0;end
      always @(posedge clk) begin
        case({apush,apop}) 2'b10:an<=an+1;2'b01:an<=an-1;default:;endcase
        case({rpush,rpop}) 2'b10:rn<=rn+1;2'b01:rn<=rn-1;default:;endcase
        case({apop,bpop}) 2'b10:bn<=bn+1;2'b01:bn<=bn-1;default:;endcase
        if(rpush) begin
          assert((p==0?m_hp0_arlen:m_hp1_arlen)==3 && (p==0?m_hp0_arsize:m_hp1_arsize)==4);
          assert((p==0?m_hp0_arburst:m_hp1_arburst)==1);
          rq[rtail]<=word_index(araddr[p]);rt[rtail]<=cycles+(BENCH?MEM_LATENCY:0);
          rtail<=(rtail+1)%16;ar_count[p]<=ar_count[p]+1;
        end
        if(apush) begin
          assert((p==0?m_hp0_awlen:m_hp1_awlen)==3 && (p==0?m_hp0_awsize:m_hp1_awsize)==4);
          assert((p==0?m_hp0_awburst:m_hp1_awburst)==1);
          aq[at]<=word_index(awaddr[p]);at<=(at+1)%16;aw_count[p]<=aw_count[p]+1;
        end
        if(wvalid[p] && wready[p]) begin
          assert(wlast[p]==(wb==3));
          for(int b=0;b<16;b++) if(wstrb[p][b]) memory_words[aq[ah]+wb][b*8+:8]<=wdata[p][b*8+:8];
          if(wlast[p]) begin
            wb<=0;ah<=(ah+1)%16;bt[btail]<=cycles+(BENCH?MEM_LATENCY:0);btail<=(btail+1)%16;
          end else wb<=wb+1;
        end
        if(bn!=0 && cycles>=bt[bh] && !hold_b[p] && !bvalid[p] && (BENCH || random_bits[p+8])) begin
          bvalid[p]<=1;bresp[p]<=bad_b[p]?2:0;
        end
        if(bpop) begin bvalid[p]<=0;bh<=(bh+1)%16;end
        if(rn!=0 && cycles>=rt[rh] && !hold_r[p] && !rvalid[p] && (BENCH || random_bits[p+10])) begin
          rvalid[p]<=1;rdata[p]<=memory_words[rq[rh]+rb];rlast[p]<=rb==3;rresp[p]<=bad_r[p]?2:0;
        end
        if(rvalid[p] && rready[p]) begin
          rvalid[p]<=0;
          if(rlast[p]) begin rb<=0;rh<=(rh+1)%16;end else rb<=rb+1;
        end
      end
    end
    assert property (@(posedge clk) disable iff (!hp_rst_n)
      arvalid[p] && !arready[p] |=> $stable(araddr[p]) && arvalid[p]);
    assert property (@(posedge clk) disable iff (!hp_rst_n)
      awvalid[p] && !awready[p] |=> $stable(awaddr[p]) && awvalid[p]);
    assert property (@(posedge clk) disable iff (!hp_rst_n)
      wvalid[p] && !wready[p] |=> $stable({wdata[p],wstrb[p],wlast[p]}) && wvalid[p]);

  end
  assign arvalid[0] = m_hp0_arvalid;
  assign awvalid[0] = m_hp0_awvalid;
  assign wvalid[0] = m_hp0_wvalid;
  assign bready[0] = m_hp0_bready;
  assign rready[0] = m_hp0_rready;
  assign wlast[0] = m_hp0_wlast;
  assign araddr[0] = m_hp0_araddr;
  assign awaddr[0] = m_hp0_awaddr;
  assign wdata[0] = m_hp0_wdata;
  assign wstrb[0] = m_hp0_wstrb;
  assign m_hp0_arready = arready[0];
  assign m_hp0_awready = awready[0];
  assign m_hp0_wready = wready[0];
  assign m_hp0_bvalid = bvalid[0];
  assign m_hp0_rvalid = rvalid[0];
  assign m_hp0_rlast = rlast[0];
  assign m_hp0_rdata = rdata[0];
  assign m_hp0_rresp = rresp[0];
  assign m_hp0_bresp = bresp[0];
  assign m_hp0_bid = 0;
  assign m_hp0_rid = 0;
  assign arvalid[1] = m_hp1_arvalid;
  assign awvalid[1] = m_hp1_awvalid;
  assign wvalid[1] = m_hp1_wvalid;
  assign bready[1] = m_hp1_bready;
  assign rready[1] = m_hp1_rready;
  assign wlast[1] = m_hp1_wlast;
  assign araddr[1] = m_hp1_araddr;
  assign awaddr[1] = m_hp1_awaddr;
  assign wdata[1] = m_hp1_wdata;
  assign wstrb[1] = m_hp1_wstrb;
  assign m_hp1_arready = arready[1];
  assign m_hp1_awready = awready[1];
  assign m_hp1_wready = wready[1];
  assign m_hp1_bvalid = bvalid[1];
  assign m_hp1_rvalid = rvalid[1];
  assign m_hp1_rlast = rlast[1];
  assign m_hp1_rdata = rdata[1];
  assign m_hp1_rresp = rresp[1];
  assign m_hp1_bresp = bresp[1];
  assign m_hp1_bid = 0;
  assign m_hp1_rid = 0;
  task automatic ticks(input int n);
    repeat (n) @(negedge clk);
  endtask
  task automatic csr_write(input logic [11:0] address, input logic [31:0] value,
                           input int order=0, input int stall=0, input logic [1:0] response=0,
                           input logic [3:0] strobes=15);
    s_axil_bready=0;
    fork
      begin
        ticks(order == 1 ? 4 : 1);
        s_axil_awaddr=address; s_axil_awvalid=1;
        do @(posedge clk); while (!s_axil_awready);
        @(negedge clk); s_axil_awvalid=0;
      end
      begin
        ticks(order == 0 ? 4 : 1);
        s_axil_wdata=value; s_axil_wstrb=strobes; s_axil_wvalid=1;
        do @(posedge clk); while (!s_axil_wready);
        @(negedge clk); s_axil_wvalid=0;
      end
    join
    while (!s_axil_bvalid) @(negedge clk);
    assert (s_axil_bresp == response) else $fatal(1,"CSR B response at %h: %d",address,s_axil_bresp);
    ticks(stall);
    assert (s_axil_bvalid && s_axil_bresp == response);
    s_axil_bready=1; ticks(1); s_axil_bready=0;
  endtask
  task automatic csr_read(input logic [11:0] address, output logic [31:0] value,
                          input logic [1:0] response=0);
    @(negedge clk); s_axil_araddr=address; s_axil_arvalid=1;
    do @(posedge clk); while (!s_axil_arready);
    @(negedge clk); s_axil_arvalid=0;
    while (!s_axil_rvalid) @(negedge clk);
    value=s_axil_rdata;
    assert (s_axil_rresp == response) else $fatal(1,"CSR R response mismatch");
    ticks(3);
    assert (s_axil_rvalid && s_axil_rdata == value) else $fatal(1,"R backpressure instability");
    s_axil_rready=1; ticks(1); s_axil_rready=0;
  endtask
  task automatic configure;
    csr_write('h010,'h1000);
    csr_write('h014,4);
    for (int i=0;i<8;i++) csr_write(12'('h060+4*i),32'('haa000000+i),i%2);
  endtask
  task automatic command(input int ch, input bit wr, input logic [24:0] row);
    @(negedge clk); n_caddr[ch*25 +: 25]=row; n_cwe[ch]=wr; n_cvalid[ch]=1;
    do @(posedge clk); while (!n_cready[ch]);
    @(negedge clk); n_cvalid[ch]=0;
  endtask
  task automatic payload(input int ch, input logic [511:0] value, input logic [63:0] mask);
    @(negedge clk); n_wdata[ch*512 +: 512]=value; n_wmask[ch*64 +: 64]=mask; n_wvalid[ch]=1;
    do @(posedge clk); while (!n_wready[ch]);
    @(negedge clk); n_wvalid[ch]=0;
  endtask
  task automatic write_line(input int ch, input logic [24:0] row, input logic [511:0] value,
                            input logic [63:0] mask, input bit reverse_order);
    if (reverse_order) begin payload(ch,value,mask); command(ch,1,row); end
    else begin command(ch,1,row); payload(ch,value,mask); end
  endtask
  task automatic read_line(input int ch, input logic [24:0] row, input logic [511:0] expected_data);
    int before_count;
    before_count=read_count[ch]; command(ch,0,row);
    while (read_count[ch]==before_count) ticks(1);
    assert (last_read[ch] == expected_data) else $fatal(1,"Read data mismatch channel %0d",ch);
  endtask
  task automatic core_reset;
    @(negedge clk); rst=1;
    ticks(3); rst=0;
    ticks(10);
  endtask
  logic [31:0] value;
  function automatic logic [511:0] bench_line(input int ch,input int index);
    return {16{32'(ch*1000+index)}};
  endfunction
  task automatic bench_run;
    int start_cycle,read_cycles,write_cycles,index,handle;
    string report_path;
    // Keep the producer loops runtime loops in Verilator 5.020. Large static
    // fork expansion can generate a split coroutine with no co_return.
    if($value$plusargs("TRANSACTIONS=%d",bench_count)) assert(bench_count==64);
    configure();csr_write('h008,1);
    for(int ch=0;ch<2;ch++) for(int i=0;i<bench_count;i++) begin
      index=ch*64+(i%16)*4;
      expected_reads[ch][i]={memory_words[index+3],memory_words[index+2],memory_words[index+1],memory_words[index]};
    end
    check_reads=1;
    start_cycle=cycles;
    fork
      begin for(int i=0;i<bench_count;i++) command(0,0,25'(i%16));end
      begin for(int i=0;i<bench_count;i++) command(1,0,25'(i%16));end
    join
    while(checked[0]!=bench_count || checked[1]!=bench_count) ticks(1);
    read_cycles=cycles-start_cycle;check_reads=0;
    start_cycle=cycles;
    fork
      begin for(int i=0;i<bench_count;i++) write_line(0,25'(i%16),bench_line(0,i),'1,1'(i%2));end
      begin for(int i=0;i<bench_count;i++) write_line(1,25'(i%16),bench_line(1,i),'1,1'(i%2));end
    join
    while(n_wdone[15:0]!=64 || n_wdone[31:16]!=64) ticks(1);
    write_cycles=cycles-start_cycle;
    for(int ch=0;ch<2;ch++) for(int i=0;i<16;i++) begin
      index=ch*64+i*4;
      assert({memory_words[index+3],memory_words[index+2],memory_words[index+1],memory_words[index]}==bench_line(ch,48+i));
    end
    for(int p=0;p<C.HP_COUNT;p++) begin
      assert(r_peak[p]==(VARIANT==2?4:1)) else $fatal(1,"read concurrency not exercised");
      assert(w_peak[p]==(VARIANT==2?4:1)) else $fatal(1,"write concurrency not exercised");
    end
    $display("BENCH VARIANT=%0d PROFILE=%0d LATENCY=%0d READ_CYCLES=%0d WRITE_CYCLES=%0d BYTES=8192",VARIANT,PROFILE,MEM_LATENCY,read_cycles,write_cycles);
    if($value$plusargs("REPORT=%s",report_path)) begin
      handle=$fopen(report_path,"w");assert(handle!=0);
      $fdisplay(handle,"{\"evidence\":\"rtl-simulation\",\"variant\":%0d,\"profile\":%0d,\"latency\":%0d,\"read_cycles\":%0d,\"write_cycles\":%0d,\"bytes_per_direction\":8192}",VARIANT,PROFILE,MEM_LATENCY,read_cycles,write_cycles);
      $fclose(handle);
    end
    $display("PASS BENCH ordered data, masks, concurrency and fixed latency");
  endtask
  task automatic queue_checks;
    int count,index,d0,d1,r0,r1;
    count=C.HP_COUNT==1?2:4;
    check_reads=1;checked[0]=0;checked[1]=0;
    for(int ch=0;ch<2;ch++) for(int i=0;i<count;i++) begin
      index=ch*64+(i+2)*4;
      expected_reads[ch][i]={memory_words[index+3],memory_words[index+2],memory_words[index+1],memory_words[index]};
    end
    hold_r='1;
    fork
      begin for(int i=0;i<count;i++) command(0,0,25'(i+2));end
      begin for(int i=0;i<count;i++) command(1,0,25'(i+2));end
    join
    ticks(70);
    for(int p=0;p<C.HP_COUNT;p++) assert(r_debts[p]==4);
    hold_r=0;
    while(checked[0]!=count || checked[1]!=count) ticks(1);
    check_reads=0;
    d0=int'(n_wdone[15:0]);d1=int'(n_wdone[31:16]);hold_b='1;hold_w='1;hold_r='1;
    r0=read_count[0];r1=read_count[1];
    fork
      begin for(int i=0;i<count;i++) begin
        write_line(0,25'(i+8),bench_line(0,i),'1,1'(i%2));command(0,0,25'(i+2));
      end end
      begin for(int i=0;i<count;i++) begin
        write_line(1,25'(i+8),bench_line(1,i),'1,1'(i%2));command(1,0,25'(i+2));
      end end
    join
    ticks(70);
    for(int p=0;p<C.HP_COUNT;p++) assert(w_debts[p]==4 && r_debts[p]==4);
    // AW must advance four entries even while W is independently blocked.
    hold_w=0;ticks(150);
    for(int p=0;p<C.HP_COUNT;p++) assert(w_debts[p]==4);
    assert(int'(n_wdone[15:0])==d0 && int'(n_wdone[31:16])==d1);
    bad_b[0]=1;hold_b=0;
    while(int'(n_wdone[15:0])!=d0+count || int'(n_wdone[31:16])!=d1+count) ticks(1);
    ticks(10);assert(n_err[0] && n_cready==0);
    csr_read('h00c,value);assert(value[4] && value[1] && value[3]);
    hold_r=0;ticks(200);assert(read_count[0]==r0 && read_count[1]==r1);
    bad_b=0;core_reset();configure();csr_write('h008,1);
    hold_r='1;r0=read_count[0];r1=read_count[1];
    fork
      begin for(int i=0;i<count;i++) command(0,0,25'(i+2));end
      begin for(int i=0;i<count;i++) command(1,0,25'(i+2));end
    join
    ticks(70);
    @(negedge clk);rst=1;ctrl_rst_n=0;hp_rst_n=0;
    ticks(3);rst=0;ctrl_rst_n=1;hp_rst_n=1;ticks(5);
    csr_read('h00c,value);assert(value[6:5]==0);
    hold_r=0;ticks(200);assert(read_count[0]==r0 && read_count[1]==r1);
    configure();csr_write('h008,1);
    $display("PASS V2 four-debt ordered queues, blocked B error drain and reset generation isolation PROFILE=%0d",PROFILE);
  endtask

  logic [511:0] pattern, expected_line;
  logic [63:0] mask;
  perf_t [7:0] samples;
  int before_count, before_aw;
  logic [15:0] before_done;
  initial begin
    rst=1; ctrl_rst_n=0; hp_rst_n=0;
    halted=1; seq_error=ERR_NONE; frontend_error=ERR_NONE; icount=7;
    chain_req=0; chain_addr=0; chain_n=0; ic_busy=0;
    seq_perf='0; dma_perf='0; mxu_perf='0; quant_perf='0;
    vpu_perf='0; tmem_perf='0; actram_perf='0; mem_frontend_perf='0;
    n_cvalid=0; n_cwe=0; n_caddr=0; n_wvalid=0; n_wdata=0; n_wmask=0;
    loading=0; rd_idle=1; wr_idle=1; frontend_idle=1;
    s_axil_arvalid=0; s_axil_araddr=0; s_axil_arprot=0;
    s_axil_awvalid=0; s_axil_awaddr=0; s_axil_awprot=0;
    s_axil_wvalid=0; s_axil_wdata=0; s_axil_wstrb=0; s_axil_bready=0; s_axil_rready=0;
    for (int i=0;i<128;i++) memory_words[i]=0;
    for (int i=0;i<2;i++) begin checked[i]=0;r_debts[i]=0;w_debts[i]=0;r_peak[i]=0;w_peak[i]=0;read_count[i]=0; last_read[i]=0; ar_count[i]=0; aw_count[i]=0; end
    ticks(4); rst=0; ctrl_rst_n=1; hp_rst_n=1; ticks(10);
    if(BENCH) begin
      for(int i=0;i<128;i++) memory_words[i]={4{32'(i*12345+7)}};
      bench_run();$finish;
    end
    csr_read('h000,value); assert (value==32'h48534131);
    configure();
    csr_write('h008,2,0,12); ticks(8); assert (loads==1) else $fatal(1,"LOAD repeated under B stall");
    csr_write('h008,2,1,12); ticks(8); assert (loads==2);
    for (int i=0;i<8;i++) begin
      assert (rinit[i*32 +:32]==32'('haa000000+i));
      csr_read(12'('h060+4*i),value); assert(value==32'('haa000000+i));
    end
    csr_write('h060,'h00005500,0,0,0,2);
    csr_read('h060,value); assert(value==32'haa005500);
    csr_write('h060,'haa000000);
    seq_perf='{valid:1,busy_cycles:64'h12345678abcdef01,stall_cycles:64'h2222333344445555,commits:64'h6666777788889999};
    csr_write('h080,1); seq_perf='0;
    csr_read('h104,value); assert(value==32'habcdef01);
    csr_read('h108,value); assert(value==32'h12345678);
    csr_read('h118,value); assert(value==32'h66667777);
    for (int i=0;i<8;i++)
      samples[i]='{valid:1,busy_cycles:64'd100+64'(i),
                   stall_cycles:64'd200+64'(i),commits:64'd300+64'(i)};
    {mem_frontend_perf,actram_perf,tmem_perf,vpu_perf,quant_perf,mxu_perf,dma_perf,seq_perf}=samples;
    csr_write('h080,1);
    {mem_frontend_perf,actram_perf,tmem_perf,vpu_perf,quant_perf,mxu_perf,dma_perf,seq_perf}='0;
    for (int i=0;i<8;i++) begin
      csr_read(12'('h104+32*i),value); assert(value==32'(100+i));
      csr_read(12'('h10c+32*i),value); assert(value==32'(200+i));
      csr_read(12'('h114+32*i),value); assert(value==32'(300+i));
    end
    csr_read('hfff,value,2);
    csr_write('h008,8,0,0,2);
    csr_write('h008,1); ticks(3); assert(runs==1);
    csr_write('h008,1); ticks(3); assert(runs==1);
    csr_write('h008,2,0,0,2); assert(loads==2);
    $display("PASS scenario1 CSR AW/W order, backpressure, LOAD pulse, ARG and snapshot PROFILE=%0d",PROFILE);

    hold_b[0]=1;
    write_line(0,1,512'h1234,64'hffffffffffffffff,0);
    ticks(25); csr_read('h00c,value);
    assert(value[0] && !value[3]) else $fatal(1,"HALTED confused with write completion");
    assert(n_wdone[15:0]==0);
    hold_b[0]=0;
    while(n_wdone[15:0]!=1) ticks(1);
    csr_read('h00c,value); assert(value[3] && !value[4]);
    $display("PASS scenario2 HALTED does not imply WR_IDLE PROFILE=%0d",PROFILE);

    for (int iter=0;iter<16;iter++) begin
      int ch, index;
      ch=iter%2; index=ch*64+8;
      for (int b=0;b<64;b++) pattern[b*8 +:8]=8'(iter*17+b);
      mask=64'ha55a0ff0f00f55aa ^ {32'd0,random_bits};
      expected_line={memory_words[index+3],memory_words[index+2],memory_words[index+1],memory_words[index]};
      for (int b=0;b<64;b++) if(mask[b]) expected_line[b*8 +:8]=pattern[b*8 +:8];
      before_done=n_wdone[ch*16 +:16];
      write_line(ch,2,pattern,mask,1'(iter%2));
      while(n_wdone[ch*16 +:16]!=before_done+16'd1) ticks(1);
      read_line(ch,2,expected_line);
    end
    fork command(0,0,2); command(1,0,2); join
    ticks(100); assert(read_count[0]>=9 && read_count[1]>=9);
    assert(aw_count[0]>0 && (C.HP_COUNT==1 ? aw_count[1]==0 : aw_count[1]>0));
    $display("PASS scenario3 512/128 burst, masks, both channels, randomized stalls PROFILE=%0d",PROFILE);

    before_done=n_wdone[15:0]; bad_b[0]=1;
    write_line(0,3,512'hdeadbeef,'1,1);
    while(n_wdone[15:0]!=before_done+16'd1) ticks(1);
    ticks(5); csr_read('h00c,value); assert(value[1] && value[4] && n_err[0]);
    csr_write('h008,4,0,10); ticks(3); assert(clears==1);
    csr_read('h00c,value); assert(value[4]);
    assert(n_cready==0 && n_wready==0);
    bad_b[0]=0; core_reset(); assert(n_err==0);
    configure(); csr_write('h008,1);
    before_aw=aw_count[0];
    write_line(0,25'h0800000,'0,'1,0);
    ticks(10); assert(n_err[0] && aw_count[0]==before_aw);
    core_reset(); configure(); csr_write('h008,1);
    bad_r[0]=1; before_count=read_count[0]; command(0,0,2);
    ticks(60); assert(n_err[0] && read_count[0]==before_count);
    bad_r[0]=0; core_reset(); configure(); csr_write('h008,1);
    $display("PASS scenario4 sticky B/R errors and range fail-closed PROFILE=%0d",PROFILE);

    hold_r[0]=1; before_count=read_count[0]; command(0,0,2); ticks(20);
    csr_write('h008,0); csr_write('h008,1,0,0,2);
    hold_r[0]=0; ticks(60); assert(read_count[0]==before_count);
    csr_write('h008,1);
    expected_line={memory_words[11],memory_words[10],memory_words[9],memory_words[8]};
    read_line(0,2,expected_line);
    hold_r[0]=1; before_count=read_count[0]; command(0,0,2); ticks(20);
    @(negedge clk); rst=1; ctrl_rst_n=0; hp_rst_n=0;
    ticks(3); rst=0; ctrl_rst_n=1; hp_rst_n=1; ticks(5);
    csr_read('h00c,value); assert(value[6:5]==0 && !s_axil_awvalid);
    csr_write('h008,1,0,0,2);
    hold_r[0]=0; ticks(60); assert(read_count[0]==before_count);
    assert(rinit==0 && prog_n==0 && n_wdone==0);
    configure(); csr_write('h008,1); read_line(0,2,expected_line);
    $display("PASS scenario5 stop/reset old-response isolation PROFILE=%0d",PROFILE);
    $display("PASS ALL FIVE SCENARIOS PROFILE=%0d",PROFILE);
    if(VARIANT==2) queue_checks();
    $finish;
  end
endmodule
`default_nettype wire
