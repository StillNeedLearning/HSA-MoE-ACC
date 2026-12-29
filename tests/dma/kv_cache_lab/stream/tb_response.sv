// Handshake-level checks for the observer. Whole V runs are separate.
module tb_response;
 reg clk=0,rst=1,a=0,w=0,b=0,bad=0,step=0,back=0;
 always #5 clk=!clk;
 reg [15:0] duration,left;
 reg [7:0] flags;
 wire valid,invalid;
 wire [1:0] action;
 wire [6:0] minimum;
 wire [19:0] observed;
 wire [2:0] responses;
 wire [7:0] low,high;
 response_advisor uut(clk,rst,a,w,b,bad,step,duration,left,back,flags[7],flags[6],
     flags[5],flags[4],flags[3],flags[2],flags[1],flags[0],
     valid,action,minimum,observed,responses,low,high,invalid);
 integer fd,n,fee[0:3],cost,k,err,nt;
 initial begin
   if(!$value$plusargs("count=%d",n) || n<1 || n>4096)$fatal(1,"test size");
   fd=$fopen("vectors.txt","r");
   if(!fd)$fatal(1,"vector file");
   @(negedge clk);
   for(integer j=0;j<n;j=j+1)begin
     rst=1;@(negedge clk);rst=0;
     if(observed!==0 || responses!==0 || valid || invalid || action)$fatal(1,"reset");
     if($fscanf(fd,"%d%d%d%d%d%d%d%d%d%d",cost,left,back,flags,fee[0],fee[1],fee[2],fee[3],err,nt)!=10)
        $fatal(1,"bad vector");
     for(integer h=0;h<4;h=h+1)begin
       // A then W, W then A, A/W together and a longer split.
       k=(h==0 ? 1 : h==1 ? 3 : h==2 ? 0 : 7);
       for(integer i=0;i<=k+fee[h];i=i+1)begin
         a=i==(h==1 ? k : 0);w=i==(h==1 ? 0 : k);b=i==k+fee[h];bad=0;
         if(h==3)begin
           if(err==1 && i==2)a=1;
           if(err==2 && i==k+1)w=1;
           if(err==3 && i==1)b=1;
           if(err==4)b=0;
           if(err==5 && b)bad=1;
           if(err==6)a=0;
           if(err==7)w=0;
         end
         @(negedge clk);
         if(valid || action)$fatal(1,"early advice");
       end
     end
     a=err==8;b=0;w=0;bad=0;@(negedge clk);a=0;
     for(integer s=0;s<nt;s=s+1)begin
       duration=cost/16+(s<(cost%16));
       if(s==3 && err==9)duration=0;
       if(s==10 && err==10)b=1;
       step=1;@(negedge clk);step=0;b=0;
       if(s<15 && (valid || action))$fatal(1,"early step");
     end
     $display("RESPONSE id=%0d invalid=%0d valid=%0d action=%0d price=%0d low=%0d high=%0d observed=%0d count=%0d",
         j,invalid,valid,action,minimum,low,high,observed,responses);
     @(negedge clk);
     if(valid || minimum || action)$fatal(1,"multi-cycle response");
   end
   $fclose(fd);$display("ALL PASS");$finish;
 end
endmodule
