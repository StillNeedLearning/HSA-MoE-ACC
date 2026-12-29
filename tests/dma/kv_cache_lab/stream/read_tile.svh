// Whole-MM read of B16. For each 16-dimensional tile, read the same
// group from halves 0 and 1. The oracle uses division, not the issuer's
// address permutation. A configurable gap stresses nonconsecutive access.
integer jump_cost,turn_left=0,jumps=0,gaps=0,wait_cycles=0;
reg [31:0] last_ar;
`ifdef CONTIGUOUS_GROUP
 localparam integer EXPECTED_JUMPS=0;
 wire [31:0] expected_ar=256*ag;
`else
 localparam integer EXPECTED_JUMPS=60;
 wire [31:0] expected_ar=(ag/128)*32768+((ag/8)%2)*16384+((ag/16)%8)*2048+(ag%8)*256;
`endif
wire tile_service=(turn_left==0);
initial begin
 if(!$value$plusargs("jump=%d",jump_cost))jump_cost=0;
 if(jump_cost<0 || jump_cost>64)$fatal(1,"jump penalty");
end
always @(posedge clk)begin
 if(rst || (read_on && start && seg==0))begin
   turn_left<=0;jumps<=0;gaps<=0;wait_cycles<=0;
 end else if(read_on)begin
   if(!grp || half_mm || !CHAIN || !TILE_MODE)$fatal(1,"wrong tile configuration");
   if(arvo && arok)begin
      if(ag!=0 && aro[31:0]!=last_ar+256)jumps<=jumps+1;
      last_ar<=aro[31:0];
   end
   if(turn_left>0)begin
      if(rs_v)$fatal(1,"turnaround overlap");
      turn_left<=turn_left-1;wait_cycles<=wait_cycles+1;
   end else if(EXPECTED_JUMPS && rs_v && rs_ready && rs%128==127 && rs%2048!=2047)begin
      turn_left<=jump_cost;gaps<=gaps+1;
   end
 end
end
task tile_report;begin
 if(jumps!=EXPECTED_JUMPS || gaps!=EXPECTED_JUMPS || wait_cycles!=jumps*jump_cost || turn_left || pathb.level || ov1)
    $fatal(1,"non-sequential access accounting");
 $display("WHOLE t=%0d roll=%0d early=%0d jump=%0d changes=%0d gaps=%0d reads=512",t,`TILE_ROLL,`TILE_EARLY,jump_cost,jumps,wait_cycles);
end endtask
