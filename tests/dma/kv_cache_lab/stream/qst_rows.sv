// Accept the output of one or more authorized QST ROW commands. A step
// always contains four *committed* 128-value heads in ascending order.
// Fixed laboratory word map (SWW=1): packed V -> private 0x40000,
// direct V -> column positions, scale tag -> 0x22000+4*h. Externally
// the scale still occupies 0x20000+1024*h+4*slot. Only the tags are
// virtual. Check the actual emitted writes, not speculative requests.
// This block does not replace the system scoreboard or authorize QST.
// ready_for_mm is private. Public release requires the separate V fence.
module qst_rows(
 input wire clk,rst,authorized,
 input wire start,done,input wire [2:0] rows,input wire [7:0] slot,input wire merge,
 input wire issue,we,granted,input wire [31:0] word_addr,input wire [3:0] be,
 input wire wr_idle,packing_busy,
 output wire to_sw,to_private,output wire [31:0] mapped_word,
 output wire command_ok,ready_for_mm,output wire rejected,output reg fault
);
 reg running,need_scale,is_merge;
 reg [7:0] pinned;
 reg [2:0] head,stop;
 reg [6:0] index;
 wire [3:0] next_stop={1'b0,head}+rows;
 wire bound=running || head!=0;
 wire bad_config=bound && (slot!=pinned || is_merge!=merge);
 wire at_end=running && head==stop && need_scale;
 wire sealed=at_end && wr_idle && !packing_busy && !issue;
 // The next command may be issued on the preceding command's DONE edge.
 // A new window is allowed only after the previous four-head transaction.
 wire bad_start=start && ((running && !done) || head==4 || next_stop>4 ||
           !(rows==1 || rows==2 || rows==4) || !wr_idle || packing_busy);
 wire [31:0] tag=32'h8800+head;
 wire [31:0] target={16'd0,6'b100000,head[1:0],pinned};
 wire [31:0] packed_address={16'd1,9'd0,head[1:0],index[6:2]};
 wire [31:0] column_address={17'd0,head[1:0],index,pinned[7:2]};
 wire [3:0] code_be=is_merge ? 4'hf : 4'b1<<pinned[1:0];
 wire good_address=need_scale ? (word_addr==tag && be==4'hf) :
              (word_addr==(is_merge ? packed_address : column_address) && be==code_be);
 wire bad_write=issue && (!we || !granted || !running || at_end || done || !good_address);
 wire violation=((bound || start || issue || done) && !authorized) || bad_config ||
                bad_start || (done && !sealed) || bad_write;
 assign rejected=fault || violation;
 assign to_sw=issue && (need_scale || !is_merge) && !rejected;
 assign to_private=issue && !need_scale && is_merge && !rejected;
 assign mapped_word=need_scale ? target : word_addr;
 assign command_ok=done && sealed && !rejected;
 assign ready_for_mm=command_ok && head==4;
 always @(posedge clk)begin
    if(rst)begin
       fault<=0;running<=0;need_scale<=1;pinned<=0;is_merge<=0;
       head<=0;stop<=0;index<=0;
    end else if(rejected)fault<=1;
    else begin
       if(done)begin
          running<=0;
          if(head==4)head<=0;
       end
       if(start)begin
          running<=1;stop<=next_stop[2:0];is_merge<=merge;pinned<=slot;
       end
       if(issue)begin
          if(need_scale)need_scale<=0;
          else if((is_merge && index==124) || (!is_merge && index==127))begin
             head<=head+1'b1;need_scale<=1;index<=0;
          end else index<=index+(is_merge ? 7'd4 : 7'd1);
       end
    end
 end
endmodule
