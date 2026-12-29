// One private, committed V cache, 4 heads x 128 dimensions x 256 positions.
// Local byte address = dimension * 256 + slot; 16 bytes per transfer.
// The owner serializes token capture, reads and fences. It must exclude other
// readers until idle, and may reset only after isolation/drain of the fabric.
// GROUP: 4, 8 or 16 slots. BANKS: 1, 2, 4, 8 or 16 dimensions captured/cycle.
module vcombine #(
 parameter integer GROUP=16, BANKS=4, HEAD_DRAIN=1
)(
 input wire clk,rst,
`ifdef WITH_STACK
 // Export the final byte-write phase to the private QST completion guard.
 output wire packing_busy,
`endif
`ifdef WITH_SCAN_FLUSH
 // Only the owner can finish an external scan. It must first wait for both
 // the last forwarded read and the 512th write response.
 input wire scan_complete,scan_failure,
`endif
`ifdef MULTI_CONTEXT
 // Five private layer slots for one session. AW address is local to active_id.
 // The system must use all_idle, not the selected slot's wr_idle, at a fence.
 input wire select_valid,input wire [2:0] select_id,output wire select_ready,
 output reg [2:0] active_id,output wire all_idle,
`endif
 // 32 consecutive 128-bit words per accepted token, gaps allowed.
 input wire fill_valid, output wire fill_ready,
 input wire [7:0] slot,input wire [127:0] fill_data,
 output reg filled, output wire boundary, output wire dirty,
 // DDR read return. r_word is the 16-byte word index within this V region.
 input wire ri_valid,output wire ri_ready,input wire [12:0] r_word,
 input wire [127:0] ri_data,output reg ro_valid,input wire ro_ready,
 output wire [127:0] ro_data,output wire [15:0] ro_mask,
 // Flush is a handshake, never a level indicating permission to lose data.
 input wire flush,output wire flush_ready,output reg draining,
 output wire wr_idle,output reg fault,output wire [15:0] dirty_mask,
 // Single-beat writes, independent address and data channels. In-order B.
 output wire aw_valid,input wire aw_ready,output wire [16:0] aw_addr,
 output reg w_valid,input wire w_ready,output wire [127:0] w_data,
 output wire [15:0] w_mask,input wire b_valid,output wire b_ready,
 input wire [1:0] b_resp
);
 localparam integer SG=$clog2(GROUP), SB=$clog2(BANKS), WIDTH=8*GROUP;
 localparam integer PHASES=16/BANKS;
 reg [7:0] token, last;
 reg [15:0] mask;
 reg capturing;
 reg [4:0] part;
 reg [3:0] phase;
`ifdef WITH_STACK
 assign packing_busy=phase!=0;
`endif
 reg [127:0] rest;
 wire [7:0] cur = capturing ? token : slot;
 wire [8:0] dim_in = {part,4'b0} + phase*BANKS;
 wire [127:0] incoming = phase==0 ? fill_data : rest;
 assign dirty_mask=mask;
 assign dirty=|mask;
 assign boundary=dirty && (&last[SG-1:0]);
 assign wr_idle=!draining && !dirty && !capturing && !fault;
 wire quiet=!capturing && !draining && !ro_valid && !fault;
`ifdef MULTI_CONTEXT
 reg [4:0][15:0] saved_mask;
 reg [4:0][7:0] saved_last;
 assign all_idle=wr_idle && !(|saved_mask);
 assign select_ready=quiet && !ri_valid && !fill_valid && !flush && select_id<5;
 wire change=select_valid && select_ready && (select_id!=active_id);
`endif
 assign flush_ready=quiet && dirty;
 assign ri_ready=!capturing && !draining && !fault && !flush && (!ro_valid || ro_ready);
 wire start_ok=(!dirty || (!boundary && slot==last+1'b1));
 // A fence asserted mid-token waits for the remaining input words.
 assign fill_ready=phase==0 && (capturing ? slot==token :
                      (quiet && !flush && !ri_valid && start_ok));
 wire take=(fill_valid && fill_ready) || phase!=0;
 wire push_read=ri_valid && ri_ready;
 wire start_flush=flush && flush_ready;
 reg [9:0] na,nw,nb;
 // Keep 8 outstanding single-beat writes at most. A head fence prevents
 // issuing any part of the next head until all current responses return.
 wire [9:0] stop_at=HEAD_DRAIN ? {nb[9:7],7'b0}+10'd128 : 10'd512;
 assign aw_valid=draining && na<512 && na<stop_at && (na-nb<8);
 assign aw_addr={na[8:0],last[7:4],4'b0};
 wire prefetch_w=draining && nw<512 && nw<stop_at && nw-nb<8 && (!w_valid || w_ready);
 assign b_ready=draining && nb<na && nb<nw;
 wire got_b=b_ready && b_valid;
 wire [8:0] dim_out=draining ? nw[8:0] : r_word[12:4];
 wire do_lookup=push_read || prefetch_w;
 reg [8:0] dim_q;
 reg [127:0] original;
 reg [15:0] forward_q;
`ifdef BANK_XOR
 // Four banks. Each dimension is spread over four different banks.
 // bank = low two dimension bits XOR the two high bits within the group.
 // Simultaneous writes to four consecutive aligned dimensions are disjoint.
 // A read uses one row in every bank, then reverses the permutation.
 localparam integer BANK_BYTES=GROUP/4, BW=8*BANK_BYTES;
 wire [1:0] stripe=cur[SG-1 -: 2];
 wire [WIDTH-1:0] rd_banks,selected;
`ifdef MULTI_CONTEXT
 localparam integer ROWS=5*512;
 wire [11:0] rd_row={active_id,dim_out};
`else
 localparam integer ROWS=512;
 wire [8:0] rd_row=dim_out;
`endif
`ifndef SYNTHESIS
 initial begin
   if(BANKS!=4 || (GROUP!=4 && GROUP!=8 && GROUP!=16)) $fatal(1,"BANK_XOR geometry");
   $display("BANK_XOR group=%0d rows=%0d width=%0d",GROUP,ROWS,BW);
`ifdef SEGMENT_FIVE
   $display("BANK_SPLIT common=2048 tail=512");
`ifdef PAIR_TAIL
   $display("TAIL_PAIR ports=2 rows=1024 pairs=2");
`endif
`endif
 end
`endif
`ifdef PAIR_TAIL
 // Two disjoint 512-row regions per true dual-port RAM for layer 4.
 // Each port has its own lane and its own enable. For GROUP=8, one
 // RAMB18 can serve both ports instead of spending a block on each.
 wire [8:0] tail_addr[0:3];
 wire [7:0] tail_byte[0:3];
 wire [BW-1:0] tail_out[0:3];
 for(genvar pair=0;pair<2;pair=pair+1)begin: tail_pairs
   localparam integer A=2*pair,B=A+1;
   (* ram_style="block" *) reg [BW-1:0] pair_mem[0:1023];
   reg [BW-1:0] a_q,b_q;
   // Capture and lookup are exclusive. Port A never aliases port B.
   wire [9:0] a_row={1'b0,take ? tail_addr[A] : rd_row[8:0]};
   wire [9:0] b_row={1'b1,take ? tail_addr[B] : rd_row[8:0]};
   always @(posedge clk)begin
     if(active_id[2] && (take || do_lookup))begin
       for(integer j=0;j<BANK_BYTES;j=j+1)
         if(take && (cur & (BANK_BYTES-1))==j)pair_mem[a_row][j*8+:8]<=tail_byte[A];
       a_q<=pair_mem[a_row];
     end
   end
   always @(posedge clk)begin
     if(active_id[2] && (take || do_lookup))begin
       for(integer j=0;j<BANK_BYTES;j=j+1)
         if(take && (cur & (BANK_BYTES-1))==j)pair_mem[b_row][j*8+:8]<=tail_byte[B];
       b_q<=pair_mem[b_row];
     end
   end
   assign tail_out[A]=a_q;
   assign tail_out[B]=b_q;
 end
`endif
 for(genvar bank=0;bank<4;bank=bank+1)begin: stripes
   localparam [1:0] ID=bank;
   wire [1:0] lane=ID ^ stripe;
   wire [7:0] wr_byte=incoming[lane*8+:8];
`ifdef MULTI_CONTEXT
   wire [11:0] wr_row={active_id,dim_in[8:2],lane};
`else
   wire [8:0] wr_row={dim_in[8:2],lane};
`endif
`ifdef SEGMENT_FIVE
   // Avoid rounding the depth of five layers up to eight. A separate
   // 512-row RAM holds layer slot 4. active_id is stable through lookup.
   (* ram_style="block" *) reg [BW-1:0] body[0:2047];
`ifdef PAIR_TAIL
   reg [BW-1:0] body_q;
   assign tail_addr[bank]=wr_row[8:0];
   assign tail_byte[bank]=wr_byte;
   always @(posedge clk)begin
     for(integer b=0;b<BANK_BYTES;b=b+1)
       if(take && !active_id[2] && (cur & (BANK_BYTES-1))==b)body[wr_row[10:0]][b*8+:8]<=wr_byte;
     if(do_lookup && !active_id[2])body_q<=body[rd_row[10:0]];
   end
   // Select a layer before the four-lane read permutation.
   (* keep="true" *) wire [BW-1:0] q;
   assign q=active_id[2] ? tail_out[bank] : body_q;
`else
   (* ram_style="block" *) reg [BW-1:0] tail_ram[0:511];
   reg [BW-1:0] body_q,tail_q;
   always @(posedge clk)begin
     for(integer b=0;b<BANK_BYTES;b=b+1)
       if(take && (cur & (BANK_BYTES-1))==b)begin
         if(!active_id[2])body[wr_row[10:0]][b*8+:8]<=wr_byte;
         else tail_ram[wr_row[8:0]][b*8+:8]<=wr_byte;
       end
     if(do_lookup && !active_id[2])body_q<=body[rd_row[10:0]];
     if(do_lookup && active_id[2])tail_q<=tail_ram[rd_row[8:0]];
   end
   wire [BW-1:0] q=active_id[2] ? tail_q : body_q;
`endif
`else
   (* ram_style="block" *) reg [BW-1:0] mem[0:ROWS-1];
   reg [BW-1:0] q;
   always @(posedge clk)begin
     for(integer b=0;b<BANK_BYTES;b=b+1)
       if(take && (cur & (BANK_BYTES-1))==b)mem[wr_row][b*8+:8]<=wr_byte;
     if(do_lookup)q<=mem[rd_row];
   end
`endif
   assign rd_banks[bank*BW+:BW]=q;
   assign selected[bank*BW+:BW]=rd_banks[(ID ^ dim_q[1:0])*BW+:BW];
 end
`else
 wire [BANKS*WIDTH-1:0] raw;
 // An input beat is striped across BANKS byte-enabled RAMs. No large reset.
`ifdef MULTI_CONTEXT
 localparam integer DEPTH=5*512/BANKS;
 wire [11:SB] write_index={active_id,dim_in[8:SB]};
 wire [11:SB] read_index={active_id,dim_out[8:SB]};
`else
 localparam integer DEPTH=512/BANKS;
 wire [8:SB] write_index=dim_in[8:SB];
 wire [8:SB] read_index=dim_out[8:SB];
`endif
 for(genvar k=0;k<BANKS;k=k+1) begin: banks
   (* ram_style="block" *) reg [WIDTH-1:0] mem[0:DEPTH-1];
   reg [WIDTH-1:0] q;
   always @(posedge clk) begin
     for(integer j=0;j<GROUP;j=j+1)
       if(take && cur[SG-1:0]==j) mem[write_index][j*8+:8]<=incoming[k*8+:8];
     if(do_lookup) q<=mem[read_index];
   end
   assign raw[WIDTH*k+:WIDTH]=q;
 end
 wire [WIDTH-1:0] selected=raw[(dim_q%BANKS)*WIDTH+:WIDTH];
`endif
 wire [127:0] packed_data={(16/GROUP){selected}};
 assign w_mask=mask;
 assign ro_mask=forward_q;
 for(genvar b=0;b<16;b=b+1) begin: lanes
   assign w_data[b*8+:8]=mask[b] ? packed_data[b*8+:8] : 8'b0;
   assign ro_data[b*8+:8]=forward_q[b] ? packed_data[b*8+:8] : original[b*8+:8];
 end
 always @(posedge clk) begin
  if(rst) begin
    mask<=0;last<=0;token<=0;capturing<=0;filled<=0;part<=0;phase<=0;
    ro_valid<=0;forward_q<=0;draining<=0;fault<=0;
    na<=0;nw<=0;nb<=0;w_valid<=0;
`ifdef MULTI_CONTEXT
    active_id<=0;saved_mask<=0;saved_last<=0;
`endif
  end else begin
    filled<=0;
`ifdef WITH_SCAN_FLUSH
    if(scan_complete)begin
      if(scan_failure || !quiet || !dirty || ri_valid || fill_valid || flush) fault<=1;
      else mask<=0;
    end
`endif
`ifdef MULTI_CONTEXT
    if(change)begin
      // The active tag is held in mask/last, never also in saved_mask.
      saved_mask[active_id]<=mask;saved_last[active_id]<=last;
      mask<=saved_mask[select_id];last<=saved_last[select_id];
      saved_mask[select_id]<=0;active_id<=select_id;
    end
`endif
    if(take) begin
      if(!capturing) token<=slot;
      capturing<=1;
      rest<=incoming>>(8*BANKS);
      if(phase==PHASES-1) begin
        phase<=0;
        part<=part+1'b1;
        if(part==31) begin
          last<=cur;
          mask<=mask | (16'b1<<cur[3:0]);
          filled<=1;capturing<=0;
        end
      end else phase<=phase+1'b1;
    end
    if(do_lookup) dim_q<=dim_out;
    if(ro_ready) ro_valid<=0;
    if(push_read) begin
      original<=ri_data;
      forward_q<=r_word[3:0]==last[7:4] ? mask : 16'b0;
      ro_valid<=1;
    end
    if(start_flush) begin
      draining<=1;
      na<=0;nw<=0;nb<=0;w_valid<=0;
    end
    if(aw_valid && aw_ready) na<=na+1'b1;
    if(w_valid && w_ready) w_valid<=0;
    if(prefetch_w) begin nw<=nw+1'b1;w_valid<=1;end
    if(got_b) begin
      if(b_resp!=0) fault<=1;
      nb<=nb+1'b1;
      if(nb==511) begin
        draining<=0;
        if(!fault && b_resp==0) mask<=0;
      end
    end
  end
 end
endmodule
