// Experimental writeback controller for the *native* two-channel adapter.
// Exclusive, committed V window, D=128, CB=64, base in 32-bit words.
// Every ordered 128-byte read returns without backpressure. In each row
// only the 64-byte beat holding the dirty 16-byte lane needs to be rewritten.
// Reserve a queue slot BEFORE asking for that half-row. No second read.
// merge_valid/data must be the registered result of vcombine for each hit,
// one cycle after rvalid. A supervisor isolates old traffic after a fault.
// This is not a PS or Zynq AXI master.
module native_reuse #(parameter integer DEPTH=64)(
 input wire clk,rst,arm,exclusive,error,
`ifdef NATIVE_COMPUTE
 // The MXU produces a request only when granted. Advertise capacity
 // independently of that request to avoid a combinational handshake loop.
 input wire read_offer,output wire read_available,
`endif
 input wire [31:0] base_word,input wire [7:0] slot,
 output wire active,commit,output reg failed,
 output wire request,write_cmd,output wire [31:0] address,output wire [31:0] word_mask,
 output wire [1023:0] data,input wire ready,
 input wire rvalid,input wire [1023:0] rdata,input wire wr_idle,rd_idle,
 output wire lookup,output wire [12:0] index,output wire [127:0] old_word,
 input wire lookup_ready,merge_valid,input wire [127:0] merge_word,
 input wire mask_ok
);
 localparam integer L=$clog2(DEPTH);
 reg busy,hold_read,was_lookup;
 reg [31:0] base;
 reg [7:0] pos;
 reg [10:0] issued,received;
 reg [9:0] reserved,pushed,popped;
 reg [511:0] original;
 (* ram_style="distributed" *) reg [511:0] fifo[0:DEPTH-1];
 wire hit_addr=issued[0]==pos[7];
 wire hit_data=received[0]==pos[7];
 wire room=(reserved-popped)<DEPTH;
 wire pending=pushed!=popped;
 wire pointer_bad=issued>1024 || received>issued || reserved<pushed || pushed<popped ||
                  (reserved-popped)>DEPTH;
 wire bad=error || !exclusive || pointer_bad || (busy && arm) ||
          (rvalid && (!busy || received>=issued || (hit_data && !lookup_ready))) ||
          (merge_valid!=was_lookup) || (merge_valid && (!mask_ok || pushed>=reserved));
 wire start_ok=exclusive && !error && base_word[4:0]==0 && base_word<=32'h3fff8000 &&
               wr_idle && rd_idle && !rvalid && !merge_valid;
 assign active=busy;
 assign write_cmd=pending && !hold_read;
`ifdef NATIVE_COMPUTE
 assign read_available=busy && !failed && exclusive && !error && !write_cmd &&
                       issued<1024 && (!hit_addr || room);
 assign request=(busy && !failed && exclusive && !error && write_cmd) ||
                (read_available && read_offer);
`else
 assign request=busy && !failed && exclusive && !error &&
                (write_cmd || (issued<1024 && (!hit_addr || room)));
`endif
 wire take=request && ready;
 // Same beat index on both channels. Only the half selected by pos[6]
 // is written. CHASH is applied by the original adapter.
 wire [9:0] chunk=write_cmd ? {popped[8:0],pos[7]} : issued[9:0];
 assign address={base[31:5]+{17'b0,chunk},5'd0};
 assign word_mask=write_cmd ? (pos[6] ? 32'hffff0000 : 32'h0000ffff) : 32'd0;
 assign data={2{fifo[popped[L-1:0]]}};
 assign lookup=busy && !failed && rvalid && hit_data;
 assign index={received[9:1],pos[7:4]};
 assign old_word=rdata[pos[6:4]*128+:128];
 // The replacement comes one cycle later, aligned with this saved beat.
 wire [511:0] assembled;
 for(genvar i=0;i<4;i=i+1)
   assign assembled[128*i+:128]=(pos[5:4]==i) ? merge_word : original[128*i+:128];
 assign commit=busy && !failed && !bad && received==1024 && popped==512 &&
               !was_lookup && wr_idle && rd_idle;
 always @(posedge clk)begin
   if(rst)begin
     busy<=0;failed<=0;issued<=0;received<=0;reserved<=0;pushed<=0;popped<=0;
     base<=0;pos<=0;was_lookup<=0;hold_read<=0;
   end else if(!failed)begin
     if(arm && !busy)begin
       if(!start_ok)failed<=1;
       else begin
         busy<=1;issued<=0;received<=0;reserved<=0;pushed<=0;popped<=0;
         base<=base_word;pos<=slot;was_lookup<=0;hold_read<=0;
       end
     end
     if(busy)begin
       if(bad)failed<=1;
       hold_read<=request && !ready && !write_cmd;
       if(take)begin
         if(write_cmd)popped<=popped+1'b1;
         else begin
           issued<=issued+1'b1;
           if(hit_addr)reserved<=reserved+1'b1;
         end
       end
       if(rvalid)received<=received+1'b1;
       was_lookup<=lookup;
       if(lookup)original<=rdata[pos[6]*512+:512];
       if(merge_valid && !bad)begin
         fifo[pushed[L-1:0]]<=assembled;
         pushed<=pushed+1'b1;
       end
       if(commit)busy<=0;
     end
   end
 end
`ifndef SYNTHESIS
 initial if(DEPTH<2 || DEPTH>512 || (DEPTH&(DEPTH-1)))$fatal(1,"queue must be a power of two, 2..512");
`endif
endmodule
