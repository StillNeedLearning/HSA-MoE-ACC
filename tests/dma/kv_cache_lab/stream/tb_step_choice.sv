// Directed independent tap test. The two endpoint data paths are
// exercised separately in tb_stream. Angled AW/W arrivals and extra
// FIFO transfers occur during the same head as the first scale.
module tb_step_choice;
 reg clk=0,rst=0,use_fifo=0,q_start=0,q_active=0,a=0,w=0,b=0;
 reg [1:0] rule,head,response;
 reg [7:0] slot;
 reg [31:0] offset;
 reg [15:0] mask,duration;
 reg single_aw=1,last_w=1,bad_tap=0,end_step=0,more=1,permission=1;
 wire valid,invalid,applied,take_a,take_w,take_b;
 wire [1:0] action;
 wire [19:0] observed;
 wire [7:0] shortest,longest;
 wire [2:0] samples;
 step_choice dut(.*);
 always #5 clk=~clk;
 integer fd,count,j,cfg,fifo,s,elapsed,lag,skew,err,perm,chain,rep,at,delta;
 integer seen_a,seen_w,seen_b;
 always @(posedge clk)if(!rst)begin
    if(take_a)seen_a<=seen_a+1;
    if(take_w)seen_w<=seen_w+1;
    if(take_b)seen_b<=seen_b+1;
 end
 task tick;
   begin @(negedge clk);end
 endtask
 task run_head(input integer h);
   begin
     head=h;delta=lag;
     if(h==2 && err==1)head=1;
     if(h==2 && err==2)delta=lag+1;
     if(h==2 && err==3)delta=256;
     q_start=1;q_active=1;
     tick;q_start=0;
     offset=32'h20000+1024*h+(slot>>2)*16;
     mask=16'h000f<<(4*(slot%4));
     if(h==2 && err==4)offset=offset+16;
     if(h==2 && err==5)mask=~mask;
     if(h==2 && err==6)last_w=0;
     if(h==2 && err==7)single_aw=0;
     if(h==2 && err==8)bad_tap=1;
     // Split arrival. Extra traffic on the earlier channel is harmless.
     if(skew!=0)begin
        a=skew>0;w=skew<0;tick;a=0;w=0;
        repeat(skew>0 ? skew-1 : -skew-1)tick;
     end
     a=skew<=0;w=skew>=0;
     if(h==2 && err==9)b=1;
     tick;a=0;w=0;b=0;last_w=1;single_aw=1;bad_tap=0;
     // Several data requests may enter the write channel before the
     // scale B comes back. These are deliberately not valid scale masks.
     offset=32'h00d00;mask=16'h0040;
     for(integer k=1;k<delta;k=k+1)begin
        a=use_fifo && k<7;w=use_fifo && k<7;tick;
     end
     a=0;w=0;
     if(h==2 && err==10)response=2;
     if(!(h==2 && err==11))b=1;
     tick;b=0;response=0;
     if(use_fifo && !err)begin
        for(integer g=0;g<6;g=g+1)begin b=1;tick;end
        b=0;
     end
     q_active=0;tick;
   end
 endtask
 initial begin
   if(!$value$plusargs("count=%d",count))$fatal(1,"no vector count");
   fd=$fopen("vectors.txt","r");
   if(!fd)$fatal(1,"missing cases");
   rst=1;tick;
   for(j=0;j<count;j=j+1)begin
      if($fscanf(fd,"%d %d %d %d %d %d %d %d %d\n",cfg,fifo,s,elapsed,lag,skew,err,perm,chain)!=9)
          $fatal(1,"bad case");
      rst=1;tick;rst=0;
      rule=cfg;use_fifo=fifo;slot=s;duration=elapsed;response=0;
      for(rep=0;rep<chain;rep=rep+1)begin
         seen_a=0;seen_w=0;seen_b=0;permission=1;more=1;
         for(integer h=0;h<4;h=h+1)if(err!=12 || h<3)run_head(h);
         if(valid || applied)$fatal(1,"premature decision");
         permission=perm[0];more=perm[2];end_step=1;tick;end_step=0;
         permission=perm[1];more=perm[3];#1;
         if($isunknown({valid,action,applied,invalid,observed,shortest,longest,samples}))
             $fatal(1,"unknown control");
         $display("TAP_CASE id=%0d rep=%0d active=%0d low=%0d high=%0d count=%0d action=%0d change=%0d malformed=%0d seen=%0d a=%0d w=%0d b=%0d",
            j,rep,valid,shortest,longest,samples,action,applied,invalid,observed,seen_a,seen_w,seen_b);
         tick;
         if(valid || applied)$fatal(1,"sticky result");
      end
   end
   $fclose(fd);$display("ALL PASS");$finish;
 end
endmodule
