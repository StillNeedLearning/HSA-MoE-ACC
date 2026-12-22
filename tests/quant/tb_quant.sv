`timescale 1ns/1ps
// Step 5 observes the raw QUANT outputs. Step 6 wires the same ports to ACT RAM.
module tb_quant;
  logic clk=0, rst=1, start=0;
  wire rdy, done, t_ren3, act_dup, asc_we, a_req, a_we, a_want;
  wire wr_idle, store;
`ifdef HSA_QUANT_TEST
  import hsa_isa_pkg::*;
  hsa_types_pkg::cmd_t cmd;
  localparam int WORDS=hsa_config_pkg::B_TMEM_WORDS;
  localparam int DRAIN=20;
`else
  import otpu_pkg::*;
  cmd_t cmd;
  localparam int WORDS=65536;
  localparam int DRAIN=4;
  logic directed_gnt=1;
`endif
  always #5 clk=~clk;
  wire [7:0] t_ren, t_ren2, act_we, act_row, act_off, asc_row;
  wire [7:0][31:0] t_raddr, t_raddr2;
  wire [31:0] t_raddr3, act_idx, a_addr, a_wdata;
  wire [3:0] a_be;
  wire [15:0] asc_blk;
  wire [63:0] act_data, asc_data;
  logic [7:0][31:0] t_rdata, t_rdata2;
  logic [31:0] t_rdata3;
  logic [31:0] tmem [0:WORDS-1];
  logic [31:0] program_words [0:1023];
  integer scenario=0, ticks=0, cf, wf, sf, rf, tf, p, l;
  logic stalls;
  logic [3:0] ren=0;
  logic [7:0] r_grp=0;
  logic [15:0] r_blk=0;
  wire r_use=|ren;
  wire [4095:0] r_data;
  wire [255:0] r_scale;
  // The last padding word is testbench metadata, never an ISA field.
  // Zero keeps the original directed tests, including their wave timings.
  wire [15:0] seed=program_words[1023][15:0];
  wire paired=(seed!=0 && scenario!=0);
  wire reading=|t_ren || |t_ren2 || t_ren3;
  logic [15:0] prng, ack_rng;
  function automatic [15:0] advance(input [15:0] v);
    advance={v[14:0],v[15]^v[13]^v[12]^v[10]};
  endfunction
  // Both designs get the same readiness by command-relative cycle. Delays
  // follow accepted write number, even when acceptance times differ.
  wire allow_read=|prng[1:0];
  wire allow_sw=prng[7];
`ifdef HSA_QUANT_TEST
  `include "hsa_quant_fixture.svh"
`else
  // The original core emits a write only on grant. Apply the same sink
  // readiness here, before granting, instead of dropping a blocked write.
  wire sw_rdy=!paired || allow_sw;
  wire gnt=paired ? ((!reading || allow_read) && (!a_want || sw_rdy)) : directed_gnt;
`endif
  assign store=a_req && a_we && sw_rdy;
  logic [5:0] pending=0;
  wire [5:0] delay_cycles=paired ? {1'b0,ack_rng[4:0]}+6'd1 : DRAIN;
  wire [5:0] remaining=pending==0 ? 0 : pending-1;
`ifdef HSA_QUANT_TEST
  assign wr_idle=(pending==0) && !store;
`else
  assign wr_idle=(pending==0) && !(paired && store);
`endif
  always @(posedge clk) begin
    if (rst || start) begin
      prng <= paired ? seed : 16'hace1;
      ack_rng <= seed;
    end else begin
      prng <= advance(prng);
      if (store) ack_rng <= advance(ack_rng);
    end
    // A later short delay cannot erase an older outstanding write.
    if (rst) pending<=0;
    else pending <= (store && delay_cycles>remaining) ? delay_cycles : remaining;
  end
`ifndef HSA_QUANT_TEST
  otpu_quant #(.D(128),.LANES(8),.TLANES(8),.GR(512),.XD(1024),.PW(1),
               .SWW(1),.WG(1),.QONCE(0)) quant (
    .clk,.rst,.start,.cmd,.rdy,.done,.gnt,
    .t_ren,.t_raddr,.t_rdata,.t_ren2,.t_raddr2,.t_rdata2,.t_ren3,.t_raddr3,.t_rdata3,
    .t_rben(),.t_rben2(),.t_rbad(),.t_rbad2(),.pf_u(),.pf_frz(),.act_wv(),.a_hold(),
    .act_we,.act_row,.act_idx,.act_data,.act_dup,.act_off,
    .asc_we,.asc_row,.asc_blk,.asc_data,
    .a_want,.a_rdy(gnt),.wr_idle,.a_req,.a_we,.a_addr,.a_wdata,.a_be);
`endif

  // Synchronous word-addressed TMEM. A denied group holds its last response.
  always @(posedge clk) begin
`ifdef HSA_QUANT_TEST
    // No guarantee that a response survives the following edge.
    t_rdata <= 'x; t_rdata2 <= 'x; t_rdata3 <= 'x;
`endif
    if (!rst && gnt) begin
    for (l=0;l<8;l=l+1) begin
      if (t_ren[l]) t_rdata[l] <= tmem[t_raddr[l]];
      if (t_ren2[l]) t_rdata2[l] <= tmem[t_raddr2[l]];
    end
    if (t_ren3) t_rdata3 <= tmem[t_raddr3];
    end
  end

  wire [63:0] first8=r_data[63:0], scale0=r_scale[63:0];
  wire [7:0] we_i, we_h;
  wire commit_col0;
`ifdef WITH_ACT
`ifdef HSA_QUANT_TEST
  assign we_i=joint.u_actram.g_base.u_ram.we_i;
  assign we_h=joint.u_actram.g_base.u_ram.we_h;
  assign commit_col0=joint.u_actram.g_base.u_ram.g_row[0].g_pc[0].wsel;
  logic [3:0] sampled_ren=0;
  logic [7:0] sampled_grp;
  logic [15:0] sampled_blk;
  always @(posedge clk) begin : sample_read
    integer j;
    sampled_ren <= rst ? 0 : ren;
    sampled_grp <= r_grp;
    sampled_blk <= r_blk;
    for (j=0;j<4;j=j+1) if (sampled_ren[j])
      $fdisplay(rf,"%0d,%0d,%0d,%0d,%h,%h",scenario,$time,4*sampled_grp+j,sampled_blk,
                r_data[1024*j +: 1024],r_scale[64*j +: 64]);
  end
`else
  otpu_actram #(.D(128),.MCOLS(4),.ROWS(16),.BLOCKS(128),.LANES(8),
                .UCOLS(0),.ASK(0),.DPORT(0)) ram (
    .clk,.rst,.we(act_we),.w_row(act_row),.w_idx(act_idx),.w_data(act_data),
    .w_dup(act_dup),.w_off(act_off),.swe(asc_we),.s_row(asc_row),.s_blk(asc_blk),.s_data(asc_data),
    .d_we(8'b0),.d_row(8'b0),.d_idx(32'b0),.d_data(64'b0),.d_swe(1'b0),
    .d_srow(8'b0),.d_sblk(16'b0),.d_sdata(64'b0),
    .ren,.r_use,.r_grp,.r_blk,.r_blk2(16'b0),.r_hi(4'b0),.r_data,.r_scale);
  assign we_i=ram.we_i;
  assign we_h=ram.we_h;
  assign commit_col0=ram.g_row[0].g_pc[0].wsel;
`endif
`else
  assign we_i=0;
  assign we_h=0;
  assign commit_col0=0;
`endif

  // Record input/output handshakes before the rising edge updates the registers.
  always @(posedge clk) if (!rst && scenario!=0) begin
    $fdisplay(cf,"%0d,%0d,%b,%b,%b,%b,%h,%0d,%h,%b,%h,%h,%b,%h,%b,%b,%b,%b,%b,%b,%b,%0d,%b",
      scenario,$time,start,rdy,gnt,done,t_ren,t_raddr[0],act_we,asc_we,we_i,we_h,
      commit_col0,ren,r_use,a_want,a_req,wr_idle,allow_read,allow_sw,store,store ? delay_cycles : 0,reading);
    if (paired && reading && gnt)
      $fdisplay(tf,"%0d,%0d,%h,%h,%h,%h,%b,%h",scenario,$time,
                t_ren,t_raddr,t_ren2,t_raddr2,t_ren3,t_raddr3);
    if ((^act_we===1'bx) || (asc_we===1'bx) || (a_req===1'bx))
      $fatal(1,"Unknown write enable");
`ifndef HSA_QUANT_TEST
    if (!gnt && (|act_we || asc_we || a_req)) $fatal(1,"Write without grant");
`endif
    if (|act_we || asc_we)
      $fdisplay(wf,"%0d,%0d,%0d,%0d,%h,%h,%b,%0d,%b,%0d,%0d,%h",
        scenario,$time,act_row,act_idx,act_we,act_data,act_dup,act_off,asc_we,asc_row,asc_blk,asc_data);
    if (a_req && sw_rdy) begin
      if (a_we!==1) $fatal(1,"Expected a write request");
      $fdisplay(sf,"%0d,%0d,%0d,%h,%h",scenario,$time,a_addr,a_be,a_wdata);
    end
    if (done && cmd.op==OP_QST && !wr_idle) $fatal(1,"Early QST completion");
  end

  task automatic consume;
    integer b, group_id, rows, j;
    begin
      rows=cmd.w2[7:0]*(cmd.flags[3]?2:1);
      // done is seen at the falling edge after E1. Wait E2 and E3, consume at E4.
      repeat(2) @(posedge clk);
      for (group_id=0;group_id*4<rows;group_id=group_id+1)
        for (b=0;b<cmd.w2[31:16];b=b+1) begin
          @(negedge clk);
          r_blk=cmd.w2[15:8]+b; r_grp=group_id;
          for (j=0;j<4;j=j+1) ren[j]=(group_id*4+j<rows);
          @(posedge clk); #1;
`ifndef HSA_QUANT_TEST
          for (j=0;j<4;j=j+1) if (ren[j])
            $fdisplay(rf,"%0d,%0d,%0d,%0d,%h,%h",scenario,$time,4*group_id+j,r_blk,
                      r_data[1024*j +: 1024],r_scale[64*j +: 64]);
`endif
        end
      @(negedge clk); ren=0;
    end
  endtask

  initial begin
    cf=$fopen("cycles.csv","w"); wf=$fopen("writes.csv","w");
    sf=$fopen("qst.csv","w"); rf=$fopen("readback.csv","w");
    if (!cf || !wf || !rf || !sf) $fatal(1,"Log open failed");
    $fdisplay(cf,"case,ns,start,rdy,gnt,done,t_ren,t_addr0,act_we,asc_we,we_i,we_h,commit_col0,ren,r_use,a_want,a_req,wr_idle,allow_read,allow_sw,accepted,ack_delay,reading");
    $fdisplay(wf,"case,ns,row,idx,mask,data,dup,off,swe,srow,block,scale");
    $fdisplay(sf,"case,ns,word_addr,mask,data");
    $fdisplay(rf,"case,sample_ns,row,block,data,scale");
    $readmemh("commands.mem",program_words);
    if (program_words[1023]!=0) begin
      $readmemh("inputs.mem",tmem,0,32767);
      tf=$fopen("tmem.csv","w");
      if (!tf) $fatal(1,"Cannot open tmem.csv");
      $fdisplay(tf,"case,ns,q_mask,q_addr,q2_mask,q2_addr,q3_mask,q3_addr");
      $display("PAIRED seed=%0d",program_words[1023]);
    end else $readmemh("inputs.mem",tmem);
    cmd='0;
    repeat(4) @(posedge clk);
    @(negedge clk); rst=0;
    for(p=1;p<=program_words[0]*9;p=p+9) begin
      repeat(2) @(negedge clk);
      if (rdy!==1) $fatal(1,"Unexpected busy");
      scenario=scenario+1;
      cmd.op=program_words[p][7:0]; cmd.flags=program_words[p][15:8];
      cmd.w1=program_words[p+1]; cmd.w2=program_words[p+2]; cmd.w3=program_words[p+3];
      cmd.w4=program_words[p+4]; cmd.w5=program_words[p+5]; cmd.w6=program_words[p+6];
      cmd.w7=program_words[p+7]; stalls=program_words[p+8][0];
      start=1; ticks=0;
      @(negedge clk); start=0;
      while(done!==1) begin
        ticks=ticks+1;
        if (ticks>10000) $fatal(1,"Timeout case %0d",scenario);
`ifndef HSA_QUANT_TEST
        directed_gnt=!stalls || ((ticks%11)!=4 && (ticks%11)!=5);
`endif
        @(negedge clk);
      end
`ifndef HSA_QUANT_TEST
      directed_gnt=1;
`endif
`ifdef WITH_ACT
      if (cmd.op==OP_QACT) consume();
`endif
      $display("FINISHED case=%0d ticks=%0d",scenario,ticks);
    end
    repeat(3) @(negedge clk);
`ifdef HSA_QUANT_TEST
    // The restart tests require the hand-computed vector at TMEM[0].
    // Captured single-command inputs instead contain their original TMEM.
    if (program_words[0]==26) begin
      protocol_checks();
      scenario=program_words[0];
    end else $fclose(hf);
`endif
    if (seed!=0) $fclose(tf);
    $fclose(cf); $fclose(wf); $fclose(sf); $fclose(rf);
    $display("QUANT_COMPLETE cases=%0d",scenario);
    $finish;
  end
  initial #2000000 $fatal(1,"Timeout");
endmodule
