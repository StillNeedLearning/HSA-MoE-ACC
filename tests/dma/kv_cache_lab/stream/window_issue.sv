// Prefetch across completed or pending MM commands only for one explicitly
// authorized, immutable 128 KiB V window. No guesses about the next token.
// All reads are ordered. A burst is 16 beats, a requested MXU row is 8 beats.
// The caller owns the range until all 8192 output handshakes (or isolation).
module window_issue #(parameter integer TILE=0, LINEAR=0, EXTRA_BURSTS=0, BURSTS=16)(
 input wire clk,rst,arm,authorized,grouped,
`ifdef WINDOW_POLICY
 input wire [2:0] policy,input wire other_transfer,have,can_take,r_present,
 output wire [2:0] extra_ahead,
`endif
 input wire [31:0] base_addr,input wire [3:0] credit,
 input wire row_req,in_beat,out_beat,ar_ready,
 output wire ar_valid,output wire [31:0] ar_addr,
 output reg active,output reg denied
);
 reg b16;
 reg [31:0] base;
 reg [3:0] cap;
 reg [10:0] requested;
 reg [9:0] issued;
 reg [13:0] received,sent;
 wire [9:0] completed=received[13:4];
 wire [9:0] completed_out=sent[13:4];
 // Reserve TILE tiles of BURSTS 256-byte bursts each. Default B16: 4 KiB per tile.
 // Optional address lookahead. It cannot increase physical storage or the
 // credit limit. Nonzero values require a return channel with RREADY stalls.
 wire [9:0] limit=(TILE!=0) ? completed_out+(TILE==1 ? BURSTS : 2*BURSTS)+EXTRA_BURSTS :
                  b16 ? ({3'b0,sent[13:7]}+10'd2)*8 : requested[10:1]+10'd4;
`ifdef WINDOW_POLICY
 if(TILE==0)begin: adaptive
   // One immutable window, 1024 requested rows / 512 bursts. The level
   // includes the forwarded word waiting for FIFO space (maximum 65).
   wire [13:0] buffered=received-sent;
`ifdef LIGHT_WINDOW
   light_lookahead #(.COUNT_W(10)) control(
`else
   lookahead #(.BUDGET(5),.COUNT_W(10)) control(
`endif
     .clk(clk),.rst(rst),.launch(arm && !active),.active(active),
     .peer_transfer(other_transfer),.mode(policy),.credit(cap),
     .requests(requested),.issued(issued),.limit(10'd512),.complete(completed),
     .level(buffered[6:0]),.have(have),.consumer_ready(can_take),.r_valid(r_present),
     .ar_ready(ar_ready),.issue(ar_valid),.ahead(extra_ahead));
 end else begin: ordinary
   assign extra_ahead=0;
`endif
 assign ar_valid=active && requested!=0 && issued<512 && issued<limit && (issued-completed<cap);
`ifdef WINDOW_POLICY
 end
`endif
 // Original B16: fetch halves 0,1 of each group, eight bursts per half.
 // With LINEAR, the two halves were already stored together at capture.
 wire [9:0] physical=(TILE!=0 && !LINEAR) ? {issued[9:7],issued[3],issued[6:4],issued[2:0]} : issued;
 assign ar_addr=base+{14'b0,physical,8'd0};
 always @(posedge clk)begin
   if(rst)begin
     active<=0;denied<=0;base<=0;cap<=0;b16<=0;
     requested<=0;issued<=0;received<=0;sent<=0;
   end else begin
     if(arm && !active)begin
       if(authorized && base_addr[7:0]==0 && base_addr<=32'hfffe0000 &&
          credit>0 && credit<=8)begin
         active<=1;denied<=0;base<=base_addr;cap<=credit;b16<=grouped;
         requested<=0;issued<=0;received<=0;sent<=0;
       end else denied<=1;
     end
     if(active)begin
       if(row_req)requested<=requested+1'b1;
       if(ar_valid && ar_ready)issued<=issued+1'b1;
       if(in_beat)received<=received+1'b1;
       if(out_beat)begin
         sent<=sent+1'b1;
         if(sent==8191)active<=0;
       end
     end
   end
 end
endmodule
