// Continuous, ordered decode experiment. Cache state persists between tokens.
// Time ACT loading and post-run audits separately from update + P.V + fence.
// Variant 4: original + 1 KiB FIFO. 2: B16. 6: combiner + 1 KiB FIFO.
// Only the memory model and the control tasks generate addresses/schedules for
// the baseline and B. vcombine drives real independent AW / W / B handshakes.
module tb_stream #(parameter integer GROUP=16,BANKS=4);
import otpu_pkg::*;
reg clk=0,rst=1,start=0,go=0;
always #5 clk=~clk;
cmd_t cmd;
integer cyc=0;
always @(posedge clk) cyc<=cyc+1;

wire req,ready,done,comp,arq,starve,grant;
wire [31:0] addr;
reg rv=0;
reg [1023:0] data;
wire [7:0] wen,ren;
wire [7:0][31:0] wa,wd,ra;
wire [1:0][7:0][31:0] tdata;
wire [15:0] actblk,actblk2;
wire [1:0] actren,acthi;
wire [7:0] actgrp;
wire [2047:0] actdata;
wire [127:0] actscale;
`ifdef WITH_HANDOFF
localparam integer MAX_TOKENS=144;
integer start_cycle,dump_fd;
reg [127:0] handoff_words[0:8191];
`else
localparam integer MAX_TOKENS=33;
wire [31:0] start_cycle=0;
`endif
reg [1055:0] inputs[0:MAX_TOKENS*32-1];
reg [31:0] golden[0:MAX_TOKENS*6144-1];
reg [7:0] pauses[0:1048575];
integer sample_id;
reg [7:0] loading_lane;
reg aload=0;
reg [31:0] aindex=0;
wire [1055:0] arow=inputs[(sample_id+loading_lane)*8+aindex/128];
wire [127:0] piece=arow[(aindex%128)*8+:128];
otpu_actram #(.D(128),.MCOLS(2),.ROWS(4),.BLOCKS(16),.LANES(16)) actmem (
 .clk(clk),.rst(rst),.we({16{aload}}),.w_row(loading_lane),.w_idx(aindex),.w_data(piece),
 .w_dup(1'b0),.w_off(8'b0),.swe(aload && aindex%128==0),.s_row(loading_lane),.s_blk(aindex[22:7]),
 .s_data({32'b0,arow[1055:1024]}),
 .d_we(16'b0),.d_row(8'b0),.d_idx(32'b0),.d_data(128'b0),.d_swe(1'b0),
 .d_srow(8'b0),.d_sblk(16'b0),.d_sdata(64'b0),
 .ren(actren),.r_use(comp),.r_blk(actblk),.r_blk2(actblk2),.r_hi(acthi),
 .r_grp(actgrp),.r_data(actdata),.r_scale(actscale));

// The first read port belongs exclusively to the MXU. Port 1 audits the final
// 512 or 2048 words only after done. No external TMEM contention is injected here.
reg verify_on=0;
reg [31:0] audit_addr=0;
wire [7:0] audit_en={7'b0,verify_on};
otpu_tmem #(.WORDS(4096),.LANES(8),.NRP(2),.NWP(1),.IMPL(0)) tmem (
 .clk(clk),.clk_f(clk),.rst(rst),.r_en({audit_en,ren}),.r_req({audit_en,ren}),
 .r_addr({224'b0,audit_addr,ra}),.r_ben(16'b0),.r_bad(512'b0),.r_data(tdata),
 .w_en(wen),.w_req(wen),.w_gnt(1'b1),.w_addr(wa),.w_data(wd),.dump(1'b0));
otpu_mxu #(.D(128),.MCOLS(2),.ROWS(4),.DEPTH(16),.LANES(8),.WG(1)) dut(
 .clk(clk),.clk_f(clk),.rst(rst),.start(start),.go(go),.cmd(cmd),.rdy(ready),.done(done),
 .computing(comp),.pf_starve(starve),.act_data(actdata),.act_scale(actscale),
 .act_ren(actren),.act_blk(actblk),.act_blk2(actblk2),.act_grp(actgrp),.act_hi(acthi),
 .a_req(arq),.a_gnt(1'b0),.a_rvalid(1'b0),.a_rdata(256'b0),
 .b_req(req),.b_addr(addr),.b_gnt(grant),.b_rvalid(rv),.b_rdata(data),
 .w_gnt(1'b0),.w_bv(1'b0),.w_bd(1024'b0),
 .p_clk(clk),.p_we(1'b0),.p_q(2'b0),.p_slot(20'b0),.p_d(1024'b0),.p_cnt(6'b0),
 .t_rdata(tdata[0]),.t_ren(ren),.t_raddr(ra),.t_gnt(1'b1),.t_lost(1'b0),
 .t_wen(wen),.t_waddr(wa),.t_wdata(wd));


integer mode,variant,qcount,first_t,count,credit,cap,delay_b,delay_r,trace_count,fence_every;
integer since,rt0,offset,t,seg,phys,rows,bursts,per,slot;
integer t0,t1,t2,t3,head0,peakbuf,peakbus,totstall,totwait,totused,totfwd,totstale;
integer valid_scales,tmreads,tmwrites,acc_reads,audit_count;
reg [2047:0] seen,read_seen;
wire accumulate=cmd.flags[1];
reg write_on=0,read_on=0;
wire grp=variant==2;
wire wc=variant==6;
`ifdef SMALL_QUEUE
localparam integer SMALL_SLOTS=`SMALL_QUEUE;
`else
localparam integer SMALL_SLOTS=0;
`endif
`ifdef WITH_TILE
 localparam integer TILE_MODE=`TILE_LIMIT;
`ifdef SUB_DIMS
 localparam integer RESERVATION=TILE_MODE*16*`SUB_DIMS;
`else
 localparam integer RESERVATION=TILE_MODE*256;
`endif
`else
 localparam integer TILE_MODE=0;
 wire [31:0] RESERVATION=grp?256:128;
`endif
// The B16 address layout and the MM command length are independent.
wire half_mm=grp && TILE_MODE==0;
wire [31:0] tick=start_cycle+offset+cyc-t0;
wire [19:0] wi_pause=mode>=4 ? tick : (cyc-since)%8192;
wire [19:0] ri_pause=mode>=4 ? tick : (cyc-rt0)%8192;
reg [127:0] mem[0:8191],src[0:16415],refv[0:8191];
reg [15:0] expected_mask;
integer aw,w,awgot,wgot,pairs,bout,ack,peak,split;
`ifdef ROW_AXI
// One four-head QST can send 4 scales plus 512 column writes.
integer ad[0:515],due[0:515];
reg [143:0] payload[0:515];
`else
integer ad[0:511],due[0:511];
reg [143:0] payload[0:511];
`endif
reg fill_valid=0,flush=0;
wire fill_ready,filled,boundary,dirty,flush_ready,draining,wr_idle,fault;
wire [15:0] dirty_mask;
integer sent;
wire [127:0] fill_data=src[t*32+(sent%32)];
wire wcav,wcwv,wcbr,ardi,wrdi;
wire [16:0] wcaddr;
wire [127:0] wcdata;
wire [15:0] wcmask;
wire [1:0] resp;
wire [1:0] sim_resp;
wire scan_accept,allow_w,allow_r;
`ifdef WITH_SCAN_FLUSH
 reg scan_active=0,scan_commit=0;
 wire s_av,s_wv,s_br;
 wire [16:0] s_wa;
 wire [127:0] s_wd;
 wire [15:0] s_mask;
 wire scan_fail;
`else
 wire scan_active=0,s_av=0,s_wv=0,s_br=0;
 wire [16:0] s_wa=0;
 wire [127:0] s_wd=0;
 wire [15:0] s_mask=0;
 assign sim_resp=0;
 assign scan_accept=1;
 assign allow_w=1;
 assign allow_r=1;
`endif
wire bvo;
`ifdef ROW_HOST
 `include "row_host.svh"
`endif
wire ri_valid,ri_ready,ro_valid,ro_ready;
wire [12:0] r_word;
wire [127:0] ri_data,ro_data;
wire [15:0] ro_mask;
wire bok=(mode>=2 ? pauses[wi_pause][2] : (mode==0 || (cyc-since)%6!=3));
`ifdef WITH_QST
 `include "qfront.svh"
`else
 wire q_active=0,q_fill=0,q_av=0,q_wv=0;
 wire [31:0] q_wa=0;
 wire [143:0] q_w=0;
 wire [127:0] q_data=0;
 wire [31:0] q_v_aw=0;
`endif
vcombine #(.GROUP(GROUP),.BANKS(BANKS)) combiner(
`ifdef WITH_SCAN_FLUSH
  .scan_complete(scan_commit),.scan_failure(scan_fail),
`endif
  .clk(clk),.rst(rst),.fill_valid(q_active ? q_fill : fill_valid),.fill_ready(fill_ready),.slot(slot[7:0]),
  .fill_data(q_active ? q_data : fill_data),.filled(filled),.boundary(boundary),.dirty(dirty),.dirty_mask(dirty_mask),
  .ri_valid(ri_valid),.ri_ready(ri_ready),.r_word(r_word),.ri_data(ri_data),
  .ro_valid(ro_valid),.ro_ready(ro_ready),.ro_data(ro_data),.ro_mask(ro_mask),
  .flush(flush),.flush_ready(flush_ready),.draining(draining),.wr_idle(wr_idle),.fault(fault),
  .aw_valid(wcav),.aw_ready(ardi),.aw_addr(wcaddr),
  .w_valid(wcwv),.w_ready(wrdi),.w_data(wcdata),.w_mask(wcmask),
  .b_valid(!q_active && !scan_active && wc && bvo && bok),.b_ready(wcbr),.b_resp(resp));

function automatic integer word_of(input integer idx);
`ifdef CONTIGUOUS_GROUP
  if(grp) word_of=idx*256+slot;
`else
  if(grp) word_of=idx/8*2048+slot/128*1024+(idx%8)*128+slot%128;
`endif
  else word_of=idx*16+slot/16;
endfunction
wire [31:0] wa_in=q_active ? q_wa : scan_active ? {15'd0,s_wa} : wc ? {15'b0,wcaddr} : 16*word_of(aw);
wire [15:0] mask=q_active ? q_w[143:128] : scan_active ? s_mask : wc ? wcmask : (grp ? 16'hffff : 16'd1<<(slot%16));
wire [127:0] bytes_in=q_active ? q_w[127:0] : scan_active ? s_wd : wc ? wcdata :
   (grp ? src[t*32+w%32] : {16{src[t*32+(w%512)/16][(w%16)*8+:8]}});
wire av=q_active ? q_av : scan_active ? s_av : wc ? wcav : (write_on && aw<4*per && aw/per==ack/per && aw-ack<8);
wire wv=q_active ? q_wv : scan_active ? s_wv : wc ? wcwv : (write_on && w<4*per && w/per==ack/per && w-ack<8);
wire avo,wvo;
wire [39:0] a_out;
wire [144:0] w_out;
wire aok=(mode>=2 ? pauses[wi_pause][0] : (mode==0 || (cyc-since)%5!=1));
wire wok=allow_w && (mode>=2 ? pauses[wi_pause][1] : (mode==0 || (cyc-since)%7!=2));
`ifdef DIRECT_ENDPOINT
// Translate the bound physical address only at the DDR model boundary.
`ifdef PER_HEAD_LAYOUT
`ifndef HEAD_ADDR_REG
otpu_rs #(.W(40)) awch(clk,rst,e_aw,ardi,{8'd0,e_wa},avo,aok,phys_aw);
`endif
assign a_out={phys_aw[39:32],unpack_region(phys_aw[31:0])};
`else
otpu_rs #(.W(40)) awch(clk,rst,e_aw,ardi,{8'd0,e_wa-END_BASE},avo,aok,a_out);
`endif
otpu_rs #(.W(145)) wch(clk,rst,e_w,wrdi,{1'b1,e_mask,e_wdata},wvo,wok,w_out);
`elsif ROW_HOST
otpu_rs #(.W(40)) awch(clk,rst,av,ardi,{8'd0,host_wa},avo,aok,phys_aw);
assign a_out={phys_aw[39:32],unpack_host(phys_aw[31:0])};
otpu_rs #(.W(145)) wch(clk,rst,wv,wrdi,{1'b1,mask,bytes_in},wvo,wok,w_out);
`else
otpu_rs #(.W(40)) awch(clk,rst,av,ardi,{8'd0,wa_in},avo,aok,a_out);
otpu_rs #(.W(145)) wch(clk,rst,wv,wrdi,{1'b1,mask,bytes_in},wvo,wok,w_out);
`endif
`ifdef ROW_AXI
wire bv=write_on && bout<pairs && cyc>=due[bout%516];
`else
wire bv=write_on && bout<pairs && cyc>=due[bout%512];
`endif
wire bready;
wire accept_b=bok && (q_active || !wc || (scan_active ? s_br : wcbr));
`ifdef WITH_GUARD
 `include "guard_bind.svh"
`endif
`ifdef DIRECT_ENDPOINT
otpu_rs #(.W(2)) bch(clk,rst,bv,bready,sim_resp,bvo,e_b && bok,resp);
`else
otpu_rs #(.W(2)) bch(clk,rst,bv,bready,sim_resp,bvo,accept_b,resp);
`endif
always @(posedge clk) if(!rst && write_on) begin
 if(av && ardi) aw<=aw+1;
 if(wv && wrdi) w<=w+1;
 if(avo && aok) begin
`ifdef WITH_QST
  if(q_active) begin
`ifdef ROW_AXI
   if(awgot>=q_external || a_out!=={8'd0,q_target(awgot)})$fatal(1,"QST AXI address");
`else
   if(awgot>=q_external || a_out[39:32]!==0 || a_out[3:0]!==0 ||
      a_out[31:4]!==(awgot==0 ? q_scale_addr/16 : word_of(qh*per+awgot-1)))
       $fatal(1,"QST AW h=%d idx=%d got %h",qh,awgot,a_out);
`endif
  end else
`endif
  if(awgot>=4*per || a_out[31:4]!==word_of(awgot) || a_out[39:32]!==0 || a_out[3:0]!==0 ||
     a_out[31:4]>=8192) $fatal(1,"AW index=%d got %h",awgot,a_out);
  ad[awgot]<=a_out[31:4];awgot<=awgot+1;
 end
 if(wvo && wok) begin
`ifdef WITH_QST
  if(q_active) begin
`ifdef ROW_AXI
   if(wgot>=q_external || w_out[144]!==1 || w_out[143:128]!==q_strobe(wgot))
      $fatal(1,"QST AXI strobe");
`else
   if(wgot>=q_external || w_out[144]!==1 ||
      w_out[143:128]!==(wgot==0 ? (16'hf<<(q_scale_addr%16)) : expected_mask)) $fatal(1,"QST W");
`endif
  end else
`endif
  if(wgot>=4*per || w_out[144]!==1 || w_out[143:128]!==expected_mask) $fatal(1,"W");
  payload[wgot]<=w_out[143:0];wgot<=wgot+1;
 end
 if((avo && aok)!=(wvo && wok)) split<=split+1;
 if(pairs<awgot && pairs<wgot) begin
`ifdef WITH_QST
`ifdef ROW_AXI
  if(q_active && pairs%q_per==0) begin
    if(payload[pairs][(slot%4)*32+:32]!==q_rows[4*t+qh+pairs/q_per][4127:4096])$fatal(1,"AXI scale");
    q_published[(ad[pairs]-8192)*4+slot%4]<=payload[pairs][(slot%4)*32+:32];
  end else if(q_active && grp) begin
`ifdef SUB_DIMS
    for(integer b=0;b<16;b=b+1)if(payload[pairs][128+b])begin
       if(payload[pairs][b*8+:8]!==refv[((qh+pairs/q_per)*128+(pairs%q_per-1)*`SUB_DIMS+b%`SUB_DIMS)*16+slot/16][(slot%16)*8+:8])
          $fatal(1,"fragment data at pair %0d lane %0d",pairs,b);
       mem[ad[pairs]][8*b+:8]<=payload[pairs][8*b+:8];
    end
`else
    if(payload[pairs][127:0]!==src[t*32+(qh+pairs/q_per)*8+pairs%q_per-1])$fatal(1,"AXI grouped V payload");
    mem[ad[pairs]]<=payload[pairs][127:0];
`endif
  end else
`else
  if(q_active && pairs==0) begin
    if(payload[pairs][(slot%4)*32+:32]!==q_source[4127:4096]) $fatal(1,"QST scale payload");
  end else if(q_active && grp) begin
    if(payload[pairs][127:0]!==src[t*32+qh*8+pairs-1]) $fatal(1,"QST packed payload");
    mem[ad[pairs]]<=payload[pairs][127:0];
  end else
`endif
`endif
  for(integer b=0;b<16;b=b+1) if(payload[pairs][128+b]) begin
    if(payload[pairs][8*b+:8]!==(grp ? src[t*32+pairs][8*b+:8] : refv[ad[pairs]][8*b+:8]))
       $fatal(1,"W data");
    mem[ad[pairs]][b*8+:8]<=payload[pairs][b*8+:8];
  end
  due[pairs]<=cyc+delay_b;pairs<=pairs+1;
 end
 if(bv && bready) bout<=bout+1;
 if(bvo && accept_b) begin
   if((!scan_active && resp!==0) || ack>=pairs) $fatal(1,"B");
   ack<=ack+1;
   if(!q_active && ack%per==per-1) since<=cyc+1;
 end
 if(aw-ack>8 || w-ack>8 || ack>pairs) $fatal(1,"write credits");
 if(aw-ack>peak) peak<=aw-ack;
end

// One AXI read burst = 16 beats = two chunks. The default stops at each MM.
integer nret,nreq,ar,ag,rs,rg,outp,tw,waits,used,stall,first,fwd,stale;
`ifdef WITH_CHAIN
 localparam bit CHAIN=1;
`else
 localparam bit CHAIN=0;
`endif
wire [31:0] begin_byte=CHAIN ? 0 : phys;
wire [31:0] read_limit=CHAIN ? 512 : bursts;
wire [31:0] shipped=CHAIN ? phys/16+outp : outp;
wire last_command=!CHAIN || seg==(half_mm?7:6);
assign grant=read_on && (nreq-nret<cap);
wire [31:0] permitted=grp ? (nreq==0 ? 0 : (outp/128+2)*16) : nreq;
wire demand_ar=read_on && (ar+1)*2<=permitted && ar<bursts && (ar-rg/16<credit);
wire arv;
wire [31:0] ara;
`ifndef WITH_CHAIN
 assign ara=phys+ar*256;
`endif
wire arr,arvo;
wire [39:0] aro;
wire ar_slot=(mode>=2 ? pauses[ri_pause][3] : (mode==0 || (cyc-rt0)%4!=2));
`ifdef WINDOW_POLICY
wire peer_accepts_ar,peer_accepts_r,peer_transfer;
wire [2:0] endpoint_lead,assembled_lead,issuer_lead;
integer window_policy,pacing;
`elsif WITH_PEER
wire peer_accepts_ar,peer_accepts_r;
`ifdef SHARING_HINT
wire peer_transfer;
`endif
`else
wire peer_accepts_ar=1,peer_accepts_r=1;
`endif
`ifdef READ_PAGES
// Before the read phase t1 has not yet been sampled. Drive READY low.
wire arok=page_spacing==0 ? ar_slot : (read_on && (cyc-t1)%24==0);
`else
wire arok=ar_slot && peer_accepts_ar;
`endif
`ifdef PER_HEAD_LAYOUT
`ifndef HEAD_ADDR_REG
otpu_rs #(.W(40)) arch(clk,rst,e_ar,arr,{8'd15,e_addr},arvo,arok,phys_ar);
`endif
assign aro={phys_ar[39:32],unpack_region(phys_ar[31:0])};
`elsif DIRECT_ENDPOINT
otpu_rs #(.W(40)) arch(clk,rst,e_ar,arr,{8'd15,e_addr-END_BASE},arvo,arok,aro);
`elsif ROW_HOST
otpu_rs #(.W(40)) arch(clk,rst,arv,arr,{8'd15,host_ra},arvo,arok,phys_ar);
assign aro={phys_ar[39:32],unpack_host(phys_ar[31:0])};
`else
otpu_rs #(.W(40)) arch(clk,rst,arv,arr,{8'd15,ara},arvo,arok,aro);
`endif
integer raddr[0:127],rdue[0:127];
wire rs_v,rs_ready,rvalid,rready;
`ifdef WITH_TILE
 `include "read_tile.svh"
`else
 wire tile_service=1;
 wire [31:0] expected_ar=begin_byte+256*ag;
`endif
wire [130:0] rdata;
`ifdef READ_PAGES
 `include "page_memory.svh"
`else
assign rs_v=allow_r && tile_service && peer_accepts_r && read_on && rs<ag*16 && cyc>=rdue[(rs/16)%128];
wire [127:0] sendword=mem[raddr[(rs/16)%128]+rs%16];
wire end_physical=rs%16==15;
`endif
wire permit=(mode>=2 ? pauses[ri_pause][4] : (mode==0 || (cyc-rt0)%7!=3));
`ifdef READ_PAGES
otpu_rs #(.W(131)) rch(clk,rst,rs_v,rs_ready,{2'b0,end_physical,sendword},rvalid,e_ir && permit && read_on,
                        {rdata[130:129],raw_rlast,rdata[127:0]});
assign rdata[128]=restored_last;
`elsif DIRECT_ENDPOINT
otpu_rs #(.W(131)) rch(clk,rst,rs_v,rs_ready,{2'b0,rs%16==15,sendword},rvalid,e_ir && permit && read_on,rdata);
`else
otpu_rs #(.W(131)) rch(clk,rst,rs_v,rs_ready,{2'b0,rs%16==15,sendword},rvalid,rready,rdata);
`endif
wire ir1,ov1,irf,ovf;
wire [127:0] od1,odf;
wire consumer_ok;
wire ordy=read_on && nret<nreq && consumer_ok && (mode>=2 ? pauses[ri_pause][5] : (mode==0 || (cyc-rt0)%5!=2));
wire ov=grp ? ov1 : ovf;
wire [127:0] od=grp ? od1 : odf;
`ifdef WITH_SCAN_FLUSH
 `include "scan.svh"
`endif
`ifdef WITH_LOOKAHEAD
 `include "read_policy.svh"
`else
`ifdef WINDOW_POLICY
 assign consumer_ok=(pacing==1) ? ((cyc-t1)%2==0) :
                    (pacing==4) ? ((cyc-t1)%160<104) :
                    (pacing==8) ? ((cyc-t1)%5<3) :
                    (pacing==3) ? (shipped>=4096 || (cyc-t1)%2==0) : 1'b1;
`else
 assign consumer_ok=1;
`endif
 wire [31:0] ret_delay=delay_r;
`ifdef WITH_CHAIN
  `include "read_chain.svh"
`else
 assign arv=demand_ar;
`endif
`endif
`ifdef WINDOW_POLICY
 `include "window_peer.svh"
`elsif WITH_PEER
 `include "peer.svh"
`endif
assign r_word=begin_byte/16+rg;
assign ri_valid=wc && rvalid && permit && read_on;
assign ri_data=rdata[127:0];
assign ro_ready=wc && irf && read_on && scan_accept;
assign rready=(wc ? ri_ready : (grp ? ir1 : irf)) && permit && read_on;
fifo4k pathf(clk,rst,wc ? ro_valid && read_on && scan_accept : (rvalid && permit && read_on && !grp),
             irf,wc ? ro_data : rdata[127:0],ovf,ordy && !grp,odf);
`ifdef WITH_TILE
`ifdef SUB_DIMS
small_transpose #(.DIMS(`SUB_DIMS)) pathb(
`else
tile_transpose #(.ROLL(`TILE_ROLL),.EARLY(`TILE_EARLY),.INGRESS(SMALL_SLOTS)) pathb(
`endif
             clk,rst,rvalid && permit && read_on && grp,ir1,rdata[127:0],ov1,ordy && grp,od1);
`ifdef WITH_READER
 `include "reader_bind.svh"
`endif
`else
vpath #(.GROUPED(1)) pathb(clk,rst,rvalid && permit && read_on && grp,ir1,
             rdata[127:0],ov1,ordy && grp,od1);
`endif
function automatic integer gold_index(input integer address,input integer section);
    gold_index=(sample_id+address/512)*1536+(address%512)/128*384+section*128+address%128;
endfunction
wire [31:0] target=half_mm ? (seg/2)*2048+(outp/8)*16+(seg%2)*8+outp%8 : phys/16+outp;
wire [31:0] target_scale=inputs[sample_id*8+seg][1055:1024];
wire [31:0] replay_scale=inputs[(sample_id+2)*8+seg][1055:1024];
always @(posedge clk) begin
 rv<=0;
 if(!rst && fault) $fatal(1,"WC fault");
 if(!rst && read_on) begin
 if(ar-rg/16>credit || rg<shipped || rg-shipped>(grp?(RESERVATION+SMALL_SLOTS+1):65) || rg>read_limit*16 || ar>read_limit ||
    ar<ag || nret>nreq || nreq-nret>cap) $fatal(1,"bounds");
 if(!grp && pathf.level+(wc && ro_valid)!==rg-shipped) $fatal(1,"FIFO accounting");
 if(rg-shipped>peakbuf)peakbuf<=rg-shipped;
 if(ar-rg/16>peakbus)peakbus<=ar-rg/16;
`ifndef READ_PAGES
 if(arvo && (ag>=read_limit || aro[31:0]<begin_byte || aro[31:0]+256>begin_byte+read_limit*256))$fatal(1,"range");
`endif
 if(dut.m0.v) begin
   if(dut.wk!==5'd16 || (^actscale[31:0])===1'bx ||
      (actscale[31:0]!==target_scale && (qcount==1 || actscale[31:0]!==replay_scale)))
       $fatal(1,"invalid scale seg=%d wk=%d",seg,dut.wk);
   valid_scales<=valid_scales+1;
 end
 if(arq) $fatal(1,"scale request");
 if(req) begin
  if(addr!==phys/4+nreq*32 || nreq>=rows || !grant) $fatal(1,"MXU address %h %d",addr,nreq);
  nreq<=nreq+1;
 end
 if(arv && arr) ar<=ar+1;
`ifndef READ_PAGES
 if(arvo && arok) begin
  if(aro[39:32]!==15 || aro[11:0]+256>4096 || aro[31:0]!==expected_ar) $fatal(1,"AR");
  raddr[ag%128]<=aro[31:4];rdue[ag%128]<=cyc+ret_delay;ag<=ag+1;
 end
`endif
 if(rs_v && rs_ready) rs<=rs+1;
 if(rvalid && rready) begin
  if(rdata[130:128]!=={2'b0,rg%16==15}) $fatal(1,"R");
  if(wc && rdata[127:0]!==refv[r_word]) stale<=stale+1;
  rg<=rg+1;
 end
 if(ro_valid && ro_ready && ro_mask!=0) fwd<=fwd+1;
 if(rvalid && !rready)stall<=stall+1;
`ifdef DIRECT_ENDPOINT
 if(e_ov && ordy) begin
  if(e_out!==refv[target]) $fatal(1,"endpoint data seg=%d pos=%d target=%d",seg,outp,target);
  data[128*(outp%8)+:128]<=e_out;
`else
 if(ov && ordy) begin
  if(od!==refv[target]) $fatal(1,"bad data seg=%d pos=%d target=%d",seg,outp,target);
  data[128*(outp%8)+:128]<=od;
`endif
  if(outp%8==7)begin
   rv<=1;nret<=nret+1;if(!nret)first<=cyc+1-rt0;
  end
  outp<=outp+1;
 end
 if(starve)waits<=waits+1;
 if(comp)used<=used+1;
 // A single epilogue lane, tagged by address. Each output word exactly once.
 for(integer c=0;c<8;c=c+1) begin
  if(ren[c]) begin
   if(!accumulate || ra[c]>=qcount*512 || (ra[c]%512)/128!=seg/2 || read_seen[ra[c]]!==0)
    $fatal(1,"unexpected TMEM read seg=%d addr=%d",seg,ra[c]);
   read_seen[ra[c]]<=1;
   tmreads<=tmreads+1;
  end
  if(wen[c]) begin
   if(wa[c]>=qcount*512 || (wa[c]%512)/128!=seg/2 || seen[wa[c]]!==0 ||
      wd[c]!==golden[gold_index(wa[c],half_mm?seg%2:2)] || (^wd[c])===1'bx)
    $fatal(1,"bad TMEM result variant=%d seg=%d addr=%d got=%h ref=%h",
     variant,seg,wa[c],wd[c],golden[gold_index(wa[c],half_mm?seg%2:2)]);
   seen[wa[c]]<=1;
   if(accumulate && read_seen[wa[c]]!==1) $fatal(1,"ACC wrote before read");
   tw<=tw+1;
  end
 end
 end
end
reg [6:0] hold=0;
wire [6:0] vv={ro_valid,avo,wvo,bvo,arvo,rvalid,ov};
wire [6:0] rr={ro_ready,aok,wok,accept_b,arok,rready,ordy};
wire [144:0] bus[0:6];
reg [144:0] prev[0:6];
assign bus[6]={ro_mask,ro_data};assign bus[5]=a_out;assign bus[4]=w_out;assign bus[3]=resp;
assign bus[2]=aro;assign bus[1]=rdata;assign bus[0]=od;
always @(posedge clk)begin
 hold<=rst?0:vv & ~rr;
 for(integer k=0;k<7;k=k+1)begin
  if(!rst && hold[k] && (!vv[k] || bus[k]!==prev[k]))$fatal(1,"lost valid/data %d",k);
  prev[k]<=bus[k];
 end
end

task preload;
begin
 rst=1;repeat(6)@(negedge clk);rst=0; @(negedge clk);
 // ARREADY is already observable during the first QST, before any read.
 // The first MM restarts the per-command pause sequence at its own rt0.
 expected_mask=0;offset=0;rt0=0;
 for(integer a=0;a<8192;a=a+1) begin mem[a]=0;refv[a]=0;end
 // Only the first token of a session has a history preload.
 for(integer i=(first_t<256?0:first_t-256);i<first_t;i=i+1)begin
  slot=i%256;
  for(integer j=0;j<32;j=j+1)begin
`ifdef SUB_DIMS
    for(integer ix=0;ix<16;ix=ix+1)begin
       mem[(((16*j+ix)/`SUB_DIMS)*256+slot)*`SUB_DIMS/16]
          [8*((slot*`SUB_DIMS+ix%`SUB_DIMS)%16)+:8]=src[i*32+j][8*ix+:8];
    end
`else
    if(grp)mem[word_of(j)]=src[i*32+j];
`endif
   for(integer d=0;d<16;d=d+1)begin
    if(!grp)mem[word_of(j*16+d)][8*(slot%16)+:8]=src[i*32+j][8*d+:8];
    refv[(j*16+d)*16+slot/16][8*(slot%16)+:8]=src[i*32+j][8*d+:8];
   end
  end
 end
`ifdef WITH_HANDOFF
 // Import the layout mover's actual bytes or the same original snapshot.
 // Check the complete image (including the slot about to be overwritten).
 $readmemh("before.hex",handoff_words);
 for(integer a=0;a<8192;a=a+1)begin
   if((^handoff_words[a])===1'bx || handoff_words[a]!==mem[a])
       $fatal(1,"SNAPSHOT_MISMATCH word=%0d",a);
   mem[a]=handoff_words[a];
 end
 $display("IMPORTED words=8192 first=%0d phase=%0d b=%0d",first_t,start_cycle,grp);
`endif
end endtask
task prepare_token;
begin
 sample_id=(t-first_t)*qcount;
 aload=1;
 for(integer l=0;l<qcount;l=l+1)begin
  loading_lane=l;
  for(integer i=0;i<64;i=i+1)begin aindex=i*16;@(negedge clk);end
 end
 aload=0;repeat(4)@(negedge clk);
 slot=t%256;
 for(integer d=0;d<512;d=d+1)
    refv[d*16+slot/16][8*(slot%16)+:8]=src[t*32+d/16][8*(d%16)+:8];
 expected_mask=grp ? 16'hffff : (expected_mask | (16'd1<<(slot%16)));
 aw=0;w=0;ack=0;awgot=0;wgot=0;pairs=0;bout=0;peak=0;split=0;sent=0;
end endtask
task write_ddr;begin
 since=cyc;write_on=1;
 if(wc)begin
   if(!flush_ready || !dirty || wr_idle)$fatal(1,"fence state");
   flush=1;@(negedge clk);flush=0;
 end
 while(ack<4*per && cyc-since<16000) @(negedge clk);
 if(ack!=4*per || awgot!=ack || wgot!=ack || bout!=ack || bvo || avo || wvo ||
     (wc && (!wr_idle || draining || dirty)))$fatal(1,"drain");
 write_on=0;expected_mask=0;
 if(!grp) begin
   for(integer i=0;i<8192;i=i+1)
      if(mem[i]!==refv[i]) $fatal(1,"post-drain DDR %d",i);
 end else begin
   for(integer i=0;i<32;i=i+1)
      if(mem[word_of(i)]!==src[t*32+i]) $fatal(1,"post-drain B %d",i);
 end
end endtask
task update_v;begin
 t0=cyc;
`ifdef WITH_QST
 qst_updates;
`else
 if(wc)begin
   fill_valid=1;
   while(!filled && cyc-t0<2000) begin
     @(posedge clk);
     if(fill_ready && fill_valid) begin
       @(negedge clk);sent=sent+1;
       if(sent==32)fill_valid=0;
     end else @(negedge clk);
   end
   if(!filled || sent!=32 || !dirty || dirty_mask!==expected_mask || wr_idle ||
      boundary!==(t%GROUP==GROUP-1)) $fatal(1,"WC capture");
 end else write_ddr;
`endif
 t1=cyc;
end endtask

wire need_fence=wc && (boundary || t==first_t+count-1 ||
                      (fence_every>0 && (t-first_t+1)%fence_every==0));
task compute_v;
begin
`ifdef WITH_SCAN_FLUSH
 if(need_fence && scan_enabled)scan_begin;
`endif
`ifdef WITH_CHAIN
 chain_reset;
`endif
`ifdef WITH_LOOKAHEAD
 reset_policy_counts;
`endif
 peakbuf=0;peakbus=0;totstall=0;totwait=0;totused=0;totfwd=0;totstale=0;
 valid_scales=0;tmwrites=0;acc_reads=0;
 for(seg=0;seg<8;seg=seg+(half_mm?1:2))begin
  nret=0;nreq=0;outp=0;tw=0;waits=0;used=0;
  if(!CHAIN || !seg)begin ar=0;ag=0;rs=0;rg=0;end
  stall=0;seen=0;read_seen=0;tmreads=0;fwd=0;stale=0;
  phys=16384*seg;
  cmd='0;cmd.op=OP_MM;
  cmd.flags=(half_mm && seg%2==1) ? 3:1;
  cmd.w1=phys;cmd.w3=(seg/2)*128;
  cmd.w4=half_mm?'h10080:'h20080;
  cmd.w5=half_mm?128:256;
  cmd.w6={seg[7:0],qcount[7:0],16'd512};
  if(ready!==1)$fatal(1,"MXU not ready");
  rt0=cyc;read_on=1;start=1;@(negedge clk);start=0;go=1;@(negedge clk);go=0;
  while(!done && cyc-rt0<45000) @(negedge clk);
  if(done!==1 || nret!=rows || nreq!=rows || outp!=rows*8 || tw!=128*qcount ||
     used!=rows*(qcount==4?2:1) || rv ||
     (last_command && (ar!=read_limit || ag!=read_limit || rs!=read_limit*16 ||
                      rg!=read_limit*16 || ov || rvalid || arvo || ro_valid)) ||
     tmreads!=(accumulate?128*qcount:0))
    $fatal(1,"incomplete seg=%d req=%d ret=%d ar=%d ag=%d rs=%d rg=%d out=%d tw=%d used=%d done=%d tmreads=%d",
     seg,nreq,nret,ar,ag,rs,rg,outp,tw,used,done,tmreads);
  if(!seg)head0=first;
`ifdef WITH_PEER
  peer_report;
`endif
`ifdef WITH_CHAIN
  first_sum=first_sum+first;
`endif
  tmwrites=tmwrites+tw;acc_reads=acc_reads+tmreads;
  totstall=totstall+stall;totwait=totwait+waits;totused=totused+used;
  totfwd=totfwd+fwd;totstale=totstale+stale;
  read_on=0;
 end
 t2=cyc;
`ifdef WINDOW_POLICY
 report_window_clients;
`endif
`ifdef WITH_CHAIN
 chain_report;
`endif
`ifdef WITH_TILE
 tile_report;
`ifdef WITH_READER
 reader_report;
`endif
`endif
`ifdef WITH_LOOKAHEAD
 show_policy;
`endif
end endtask

`ifdef WITH_STACK
 `include "stack_bind.svh"
`endif
task audit;
begin
`ifdef WITH_SCAN_FLUSH
 if(scan_active)scan_finish;
 else if(need_fence)write_ddr;
`else
 if(need_fence)write_ddr;
`endif
 t3=cyc;
`ifdef WITH_GUARD
 if(wc)guard_check;
`endif
`ifdef WITH_STACK
 if(wc)stack_check;
`endif
 offset=offset+t3-t0;
 if(mode>=4 && start_cycle+offset>trace_count)$fatal(1,"not enough trace");
 audit_count=0;verify_on=1;
 for(integer i=0;i<qcount*512;i=i+1) begin
  audit_addr=i;
  @(negedge clk);
  if(tdata[1][0]!==golden[gold_index(i,half_mm?1:2)] || (^tdata[1][0])===1'bx)
   $fatal(1,"audit address=%0d got=%h",i,tdata[1][0]);
  audit_count=audit_count+1;
 end
 verify_on=0;
 if(valid_scales!=totused || totused!=(qcount==1?1024:2048) ||
    tmwrites!=(half_mm?1024:512)*qcount || acc_reads!=(half_mm?512:0)*qcount ||
    totfwd!=(wc?512:0)) $fatal(1,"count scales=%d uses=%d fwd=%d",valid_scales,totused,totfwd);
 $display("STEP t=%0d variant=%0d q=%0d group=%0d banks=%0d mode=%0d delay=%0d rd=%0d credit=%0d update=%0d read=%0d drain=%0d total=%0d aw=%0d ack=%0d split=%0d final=%0d acc=%0d compute=%0d peakbuf=%0d peakbus=%0d stall=%0d starve=%0d first=%0d forwarded=%0d stale=%0d idle=%0d",t,variant,qcount,GROUP,BANKS,mode,delay_b,delay_r,credit,t1-t0,t2-t1,t3-t2,t3-t0,awgot+q_v_aw,ack+q_v_aw,split,audit_count,acc_reads,totused,peakbuf,peakbus,totstall,totwait,head0,totfwd,totstale,wr_idle);
end endtask

integer lastvar;
`ifdef ROW_HOST
 `include "row_link.svh"
`endif
initial begin
 cmd='0;per=128;sent=0;
 if(!$value$plusargs("first=%d",first_t))first_t=256;
 if(!$value$plusargs("n=%d",count))count=1;
 if(!$value$plusargs("q=%d",qcount))qcount=1;
 if(!$value$plusargs("mode=%d",mode))mode=1;
 if(!$value$plusargs("variant=%d",variant))variant=6;
 if(!$value$plusargs("credit=%d",credit))credit=8;
 if(!$value$plusargs("delay=%d",delay_b))delay_b=8;
 if(!$value$plusargs("rd=%d",delay_r))delay_r=4;
 if(!$value$plusargs("fence=%d",fence_every))fence_every=0;
 if(!$value$plusargs("tape=%d",trace_count))trace_count=32768;
`ifdef WITH_HANDOFF
 if(!$value$plusargs("phase=%d",start_cycle) || start_cycle<0)$fatal(1,"invalid phase");
`endif
 if(count<1 || count>MAX_TOKENS || first_t+count>513 || first_t<0 || (qcount!=1 && qcount!=4) ||
    credit<1 || credit>8 || trace_count>1048576 || trace_count<1 ||
    (variant!=2 && variant!=4 && variant!=6))$fatal(1,"invalid case");
 $readmemh("incoming.hex",src);
 $readmemh("act.hex",inputs,0,count*qcount*8-1);
 $readmemh("gold.hex",golden,0,count*qcount*1536-1);
 if(mode>=2) $readmemh("pause.hex",pauses,0,trace_count-1);
 if((^src[16415])===1'bx || (^inputs[count*qcount*8-1])===1'bx ||
    (^golden[count*qcount*1536-1])===1'bx ||
    (mode>=2 && (^pauses[trace_count-1])===1'bx))$fatal(1,"incomplete input");
 cap=8;
 @(negedge clk);
 per=grp?8:128;bursts=half_mm?64:128;rows=half_mm?128:256;
 preload;
`ifdef ROW_HOST
 host_open;
`endif
 for(t=first_t;t<first_t+count;t=t+1)begin
`ifdef ROW_HOST
   if(t==257 && misuse==3)inject_b=1;
`endif
   prepare_token;update_v;compute_v;audit;
`ifdef RUNTIME_FIFO
   reissue_owner;
`endif
 end
 if(dirty || !wr_idle || fault || expected_mask!==0)$fatal(1,"session not drained");
`ifdef ROW_HOST
 host_final;
`endif
`ifdef WITH_HANDOFF
 dump_fd=$fopen("after.hex","w");
 if(!dump_fd)$fatal(1,"cannot save final V memory");
 for(integer a=0;a<8192;a=a+1)$fdisplay(dump_fd,"%h",mem[a]);
 $fclose(dump_fd);
 $display("EXPORTED words=8192 next=%0d phase=%0d b=%0d",first_t+count,start_cycle+offset,grp);
`endif
 $display("SESSION cycles=%0d tokens=%0d",offset,count);
 $display("ALL PASS");$finish;
end
endmodule
