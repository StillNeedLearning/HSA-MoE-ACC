// Experimental QST ROW egress for a reserved four-head window, SWW=4.
// 4=column, 6=WC16 (private), 2=contiguous groups of 16 dimensions.
// A command may cover 1, 2 or 4 consecutive heads. A scale tag is a word
// in [0x22000,0x22010), not an externally accessible memory allocation.
// Real scale location is selected by slot and head. Internal counters
// protect the handshake; the caller still owns the memory hazard table,
// the four row sources and all public release and dirty-flush conditions.
module axi_rows #(parameter integer MODE=6,DIMS=16)(
 input wire clk,rst,authorized,start,done,input wire [2:0] num,input wire [1:0] first,
 input wire [7:0] slot,
 input wire want,req,we,input wire [31:0] word_addr,input wire [127:0] data,
 input wire [15:0] be,output wire grant,output wire cmd_idle,
 input wire local_ready,stored,dirty,boundary,cache_error,output wire put,
 output wire av,input wire ar,output wire [31:0] addr,output wire wv,input wire wr,
 output wire [143:0] payload,input wire reply,input wire [1:0] status,
 output wire admissible,private_ready,output wire invalid,output reg fault
);
 localparam bit WC=MODE==6, COL=MODE==4, TILE=MODE==2;
 reg [2:0] head,limit;
 reg [7:0] fixed_slot;
 reg [6:0] code;
 reg active,scale,has_token,prior;
 reg [1:0] packing;
 reg [3:0] pending,addresses,words;
 wire [1:0] h=head[1:0];
 wire [3:0] bound={1'b0,first}+num;
 wire [31:0] expected_scale=32'h8800+h;
 wire [31:0] expected_code=COL ? {17'd0,h,code,fixed_slot[7:2]} :
                      (WC ? 32'h10000 : 32'h18000)+{h,code[2:0],2'b00};
 wire [15:0] tag_mask=16'hf<<{h,2'b00};
 wire [15:0] code_mask=COL ? (16'd1<<fixed_slot[3:0]) : 16'hffff;
 wire [15:0] base_mask=scale ? (16'hf<<{fixed_slot[1:0],2'b00}) : be;
 wire [31:0] base_addr=scale ? {14'b0,6'b100000,h,fixed_slot[7:2],4'b0} :
                     (TILE ? {15'd0,h,code[2:0],fixed_slot,4'b0} : {word_addr[29:2],4'b0});
 wire [31:0] scale_data=data[32*h+:32];
 // The scale may move to a different byte lane. Never rely on inactive
 // lanes having copies of the active data.
 wire [127:0] base_data=scale ? {4{scale_data}} : data;
 wire room_a,room_w,part_pending;
 wire [15:0] mapped_mask;
 wire [31:0] mapped_addr;
 wire [127:0] mapped_data;
 wire push;
 // For narrow contiguous groups the first write is simultaneous
 // with accepting the original 16 B. Subsequent masked writes use
 // saved data. They consume real physical credits and responses.
 if(TILE && DIMS<16)begin:narrow
   localparam integer L=$clog2(DIMS),F=4-L,P=16/DIMS;
   reg [F-1:0] part;
   reg [4:0] previous;
   reg [127:0] saved;
   assign part_pending=part!=0;
   wire [4:0] index=part_pending ? previous : {h,code[2:0]};
   wire [8*DIMS-1:0] fragment=part_pending ? saved[8*DIMS*part+:8*DIMS] : data[0+:8*DIMS];
   wire [16:0] aligned={index,part,fixed_slot[7:F],4'b0};
   wire [15:0] submask=((16'd1<<DIMS)-1'b1)<<(fixed_slot[F-1:0]*DIMS);
   wire send_scale=scale && !part_pending;
   assign mapped_addr=send_scale ? base_addr : {15'd0,aligned};
   assign mapped_data=send_scale ? base_data : {P{fragment}};
   assign mapped_mask=send_scale ? base_mask : submask;
   always @(posedge clk)begin
     if(rst)part<=0;
     else if(push && !send_scale)begin
       if(!part_pending)begin saved<=data;previous<={h,code[2:0]};end
       part<=part+1'b1;
     end
   end
 end else begin:ordinary
   assign part_pending=0;
   assign mapped_addr=base_addr;
   assign mapped_data=base_data;
   assign mapped_mask=base_mask;
 end
 wire all_rows=active && head==limit && scale;
 wire clear=all_rows && !part_pending && !pending && !packing && (!WC || head!=4 || has_token || stored);
 wire step_done=done && clear && head==4;
 wire trusted=!fault && authorized && (!WC || !cache_error);
 wire starting_new=!active || (done && clear);
 wire continues=first!=0 && head=={1'b0,first} && slot==fixed_slot;
 wire same_session=!WC || !dirty || (prior && !boundary && slot==fixed_slot+1'b1);
 assign admissible=trusted && starting_new && !pending && !packing &&
            (num==1 || num==2 || num==4) && bound<=4 &&
            (first==0 ? head==0 && same_session : continues);
 wire local_word=WC && !scale;
 assign grant=!want || (trusted && active && !part_pending && !all_rows &&
           (local_word ? local_ready && !packing : room_a && room_w && pending<8));
 wire mismatch=scale ? (word_addr!=expected_scale || be!=tag_mask) :
                          (word_addr!=expected_code || be!=code_mask);
 wire fail_req=req && (!active || !grant || !want || !we || all_rows || mismatch || done);
 wire fail_end=done && !clear;
 wire fail_b=reply && (!active || pending==0 || addresses==0 || words==0 || status!=0);
 wire violation=(active && (!authorized || slot!=fixed_slot)) ||
          (start && !admissible) || fail_req || fail_end || fail_b || (WC && cache_error) ||
          (WC && stored && (!active || head!=4 || has_token));
 assign invalid=fault || violation;
 assign cmd_idle=trusted && (!active || clear);
 assign private_ready=trusted && step_done && !invalid && !start;
 assign put=req && local_word && !invalid;
 assign push=!invalid && ((req && !local_word) ||
                      (part_pending && room_a && room_w && pending<8));
 otpu_rs #(.W(32)) buf_a(clk,rst,push,room_a,mapped_addr,av,ar,addr);
 otpu_rs #(.W(144)) buf_w(clk,rst,push,room_w,{mapped_mask,mapped_data},wv,wr,payload);
 always @(posedge clk)begin
   if(rst)begin
      active<=0;fault<=0;scale<=1;head<=0;limit<=0;code<=0;packing<=0;prior<=0;
      pending<=0;fixed_slot<=0;has_token<=0;addresses<=0;words<=0;
   end else if(invalid)fault<=1;
   else begin
      if(packing!=0)packing<=packing-1'b1;
      if(put)packing<=3; // 16 bytes to 4 byte-wide banks
      if(stored)has_token<=1;
      if(done)begin
         active<=0;
         if(head==4)begin head<=0;prior<=1;end
      end
      if(start)begin
         fixed_slot<=slot;active<=1;limit<=bound[2:0];
         if(first==0)begin has_token<=0;prior<=0;end
      end
      if(req)begin
         if(scale)scale<=0;
         else if(code==(COL ? 127 : 7))begin head<=head+1'b1;code<=0;scale<=1;end
         else code<=code+1'b1;
      end
      pending<=pending+push-reply;
      addresses<=addresses+(av && ar)-reply;
      words<=words+(wv && wr)-reply;
   end
 end
endmodule
