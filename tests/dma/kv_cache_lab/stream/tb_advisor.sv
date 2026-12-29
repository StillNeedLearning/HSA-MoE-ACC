// Sequential file-driven test. The first vectors replay measured durations.
// All other cases vary one threshold, feasibility flag or protocol condition.
module tb_advisor;
reg clk=0,rst=0,sample=0,assess=0;
always #5 clk=~clk;
reg [15:0] elapsed,remaining;
reg [7:0] options;
wire valid,try_b,complete;
wire [1:0] profile;
wire [8:0] minimum;
wire [19:0] observed;
integer n,fd,num,issues,total,cycle;
always @(posedge clk)cycle<=cycle+1;
layout_advisor dut(clk,rst,sample,elapsed,assess,remaining,options[7],options[6],
  options[5],options[4],options[3],options[2],options[1],options[0],
  valid,try_b,profile,minimum,observed,complete);
initial begin
  cycle=0;
  if(!$value$plusargs("vectors=%d",n) || n<1 || n>8000)$fatal(1,"vector count");
  fd=$fopen("advisor.txt","r");
  if(!fd)$fatal(1,"advisor input not found");
  for(integer j=0;j<n;j=j+1)begin
    rst=1;@(negedge clk);rst=0;
    if($fscanf(fd,"%d %d %d %d",remaining,options,num,issues)!=4)$fatal(1,"descriptor");
    if(observed || complete || valid || try_b || num>17)$fatal(1,"reset or length");
    total=0;
    for(integer i=0;i<num;i=i+1)begin
      if($fscanf(fd,"%d",elapsed)!=1)$fatal(1,"duration");
      sample=1;@(negedge clk);sample=0;
      total=total+elapsed;
      if(valid || try_b)$fatal(1,"early advice");
    end
    if(num==16 && issues!=1 && (observed!=total || !complete))$fatal(1,"duration sum");
    assess=1;sample=issues==2;@(negedge clk);assess=0;sample=0;
    $display("ADVICE id=%0d ticks=%0d valid=%0d profile=%0d minimum=%0d move=%0d",j,total,valid,profile,minimum,try_b);
    if(valid && (observed || complete))$fatal(1,"uncleared observation");
    if(!valid && try_b)$fatal(1,"invalid advice");
    @(negedge clk);
    if(valid || try_b)$fatal(1,"multi-cycle advice");
  end
  $fclose(fd);
  $display("ALL PASS");$finish;
end
endmodule
