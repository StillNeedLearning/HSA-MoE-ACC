// Exhaust all aligned read starts and write words at representative bases.
// Check all invalid low bytes and the first aligned overflowing allocation.
module tb_head_map;
 reg clk=0,rst=1,bind_region=0;
 always #5 clk=~clk;
 reg [31:0] base,off_r,off_w;
 wire [31:0] phys_r,phys_w;
 wire bad_base;
 head_map dut(clk,rst,bind_region,base,bad_base,off_r,off_w,phys_r,phys_w);
 integer probes=0,invalid=0,sets=0,pages=0;
 task automatic exercise(input [31:0] first);
   integer i,h,n;
   reg [32:0] expected;
   begin
     @(negedge clk);base=first;bind_region=1;
     @(negedge clk);
     if(bad_base!==0)$fatal(1,"rejected safe base");
     // A live change of the cfg input with no rebind must have no effect.
     bind_region=0;base=32'hffff_ffff;
     for(i=0;i<8448;i=i+1)begin
       off_w=i*16;off_r=(i%512)*256;
       #1;
       h=(i%512)/128;n=i%128;
       expected={1'b0,first}+h*67584+33792+n*256;
       if({1'b0,phys_r}!==expected || phys_r[11:0]+256>4096)$fatal(1,"bad AR");
       if(i<512 && phys_r[11:0]==3840)pages=pages+1;
       if(i<8192)begin h=i/2048;n=i%2048;expected={1'b0,first}+h*67584+33792+n*16;end
       else begin h=(i-8192)/64;n=(i-8192)%64;expected={1'b0,first}+h*67584+66560+n*16;end
       if({1'b0,phys_w}!==expected || phys_w[11:0]+16>4096)$fatal(1,"bad AW");
       probes=probes+1;
     end
     sets=sets+1;
   end
 endtask
 initial begin
   @(negedge clk);rst=0;
   exercise(0);exercise(32'h23450100);exercise(32'hfffbe000);
   for(integer i=1;i<256;i=i+1)begin
     base=32'h23450100+i;#1;if(bad_base!==1)$fatal(1,"bad alignment accepted");
     invalid=invalid+1;
   end
   base=32'hfffbe100;#1;if(bad_base!==1)$fatal(1,"overflow accepted");
   invalid=invalid+1;
   if(phys_w!==32'hfffffff0)$fatal(1,"last scale word");
   $display("MAP regions=%0d writes=%0d reads=%0d page_ends=%0d rejected=%0d",sets,probes,sets*512,pages,invalid);
   $display("ALL PASS");$finish;
 end
endmodule
