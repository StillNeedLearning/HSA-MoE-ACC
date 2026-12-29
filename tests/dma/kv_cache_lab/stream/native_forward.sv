// Align a non-stallable native 128-byte response with vcombine's single
// registered 16-byte result. Hits and misses preserve the original order.
// The original route may bypass this entire stage at the owner's boundary.
// A protocol fault invalidates the operation; recovery is the caller's job.
module native_forward(
 input wire clk,rst,
 input wire valid,hit,
 input wire [2:0] lane,
 input wire [1023:0] chunk,
 input wire merged_valid,
 input wire [127:0] merged_word,
 output wire out_valid,
 output wire [1023:0] out_chunk,
 output wire fault
);
 reg holds,replace_word,failed;
 reg [2:0] index;
 reg [1023:0] saved;
 wire bad=(replace_word!=merged_valid) || (hit && !valid);
 assign fault=failed || bad;
 assign out_valid=holds && !fault;
 for(genvar i=0;i<8;i=i+1)
   assign out_chunk[i*128+:128]=(replace_word && index==i) ? merged_word : saved[i*128+:128];
 always @(posedge clk)begin
   if(rst)begin
     holds<=0;replace_word<=0;failed<=0;
   end else begin
     holds<=valid;replace_word<=hit;
     if(valid)begin saved<=chunk;index<=lane;end
     if(bad)failed<=1;
   end
 end
endmodule
