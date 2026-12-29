// Independent scoreboard for the ordered fixed-row adapter.  No internal
// metadata in the DUT is read.  The sole tag at the external port is the
// in-order burst number.  All transfers below use a 16-byte data bus.
module tb_read_pages;
 reg clk=0,rst=1;
 always #5 clk=~clk;
 reg sv=0,ar_ready=0,iv=0,last=0,ordy=0;
 reg [31:0] sa=0;
 reg [1:0] resp=0;
 wire sr,av,ir,ov,ll,idle,fault;
 wire [31:0] addr;
 wire [7:0] len;
 wire [1:0] lr;
 read_pages dut(clk,rst,sv,sr,sa,av,ar_ready,addr,len,iv,ir,last,resp,ov,ordy,ll,lr,idle,fault);
 reg bind_region=0;
 reg [31:0] base=0,off_r=0,off_w=0;
 wire [31:0] phys_r,phys_w;
 wire bad;
 head_map128 mapper(clk,rst,bind_region,base,bad,off_r,off_w,phys_r,phys_w);
 task automatic restart;
   begin
     rst=1;sv=0;iv=0;ar_ready=0;last=0;resp=0;ordy=0;
     @(negedge clk);rst=0;#1;
     if({av,ov,fault,idle}!==4'b0001)$fatal(1,"reset did not clear adapter");
   end
 endtask
 task automatic mapping(input [31:0] first);
   integer h,n,splits;
   reg [32:0] expected;
   begin
     @(negedge clk);base=first;bind_region=1;
     @(negedge clk);if(bad!==0)$fatal(1,"rejected good region");
     bind_region=0;base=32'hffffffff;splits=0;
     for(integer i=0;i<8448;i=i+1)begin
       off_w=i*16;off_r=(i%512)*256;
       #1;
       h=(i%512)/128;n=i%128;
       expected={1'b0,first}+h*67584+33792+n*256;
       if({1'b0,phys_r}!==expected)$fatal(1,"wrong host read");
       if(i<512 && phys_r[11:0]+256>4096)splits=splits+1;
       if(i<8192)begin h=i/2048;n=i%2048;expected={1'b0,first}+h*67584+33792+n*16;end
       else begin h=(i-8192)/64;n=(i-8192)%64;expected={1'b0,first}+h*67584+66560+n*16;end
       if({1'b0,phys_w}!==expected || phys_w[11:0]+16>4096)$fatal(1,"wrong host write");
     end
     if(splits!=(first[7]?32:0))$fatal(1,"number of splits");
     $display("MAPPING base=%0d reads=512 writes=8448 split=%0d",$unsigned(first),splits);
   end
 endtask
 reg [31:0] input_row[0:127],physical[0:255];
 integer words[0:255],plan=0;
 reg start_burst[0:255];
 task automatic initialize;
   integer before_page;
   begin
     for(integer r=0;r<128;r=r+1)begin
       if(r<64)input_row[r]=32'h00100000+r*128;
       else if(r<96)input_row[r]=32'h01000f80+(r-64)*4096;
       else input_row[r]=32'hffffe000+(r-96)*256;
       before_page=(4096-input_row[r][11:0])/16;
       physical[plan]=input_row[r];words[plan]=before_page<16?before_page:16;start_burst[plan]=1;
       plan=plan+1;
       if(before_page<16)begin
         physical[plan]=input_row[r]+16*before_page;words[plan]=16-before_page;start_burst[plan]=0;
         plan=plan+1;
       end
     end
   end
 endtask
 task automatic sequence_test(input integer mode);
   integer n,sent,got,retired,pushed,k,rows,peak,blocked,stall_r,stall_a,dual;
   reg hold_ar,hold_r,hold_s;
   reg [39:0] previous;
   reg post,take,ending,accept;
   begin
     @(negedge clk);restart();
     n=0;sent=0;got=0;retired=0;pushed=0;k=0;rows=0;peak=0;blocked=0;
     stall_r=0;stall_a=0;dual=0;hold_ar=0;hold_s=0;hold_r=0;
     while(got<2048)begin
       // Keep all data and controls stable on a stall. Do not return
       // a response on the cycle of its own request.
       sv=hold_s || (pushed<128 && (mode==4 ? n%16==0 : mode!=3 || n%39==0));
       if(sv)sa=input_row[pushed];else sa=32'hffffffc0;
       ar_ready=(mode==4 || mode==0 || (mode==1 && n%24==0) || (mode>1 && n%5!=3));
       iv=hold_r || (sent>retired && (mode==0 ? n>=12 : mode!=2 || n%5<3));
       ordy=mode==4 || mode==0 || (mode==2 ? n%13>=5 : n%7!=0);
       last=iv && k==words[retired]-1;
       #1;
       if(n>20000 || fault!==0)$fatal(1,"test stuck or faulted mode=%d cycle=%d",mode,n);
       if(hold_ar && (!av || previous!=={len,addr}))$fatal(1,"AR stalled");
       if(av && (sent>=plan || addr!==physical[sent] || len!==words[sent]-1 ||
          addr[11:0]+16*(len+1)>4096 || sent-retired>=8))$fatal(1,"illegal request");
       if(ov!==iv || (iv && (ir!==ordy || lr!==0 || ll!==(got%16==15))))$fatal(1,"wrong R marker");
       post=av && ar_ready;accept=sv && sr;take=iv && ir;ending=take && last;
       if(accept!==(post && start_burst[sent]))$fatal(1,"logical request accounting");
       if(post && ending)dual=dual+1;
       if(sent-retired==8)blocked=blocked+1;
       hold_ar=av && !ar_ready;previous={len,addr};hold_s=sv && !sr;hold_r=iv && !ir;
       if(hold_ar)stall_a=stall_a+1;
       if(hold_r)stall_r=stall_r+1;
       if(accept)pushed=pushed+1;
       if(post)sent=sent+1;
       if(take)begin
          got=got+1;
          if(ll)rows=rows+1;
          if(ending)begin k=0;retired=retired+1;end else k=k+1;
       end
       if(sent-retired>peak)peak=sent-retired;
       n=n+1;@(negedge clk);
     end
     sv=0;iv=0;#1;
     if(pushed!=128 || sent!=plan || retired!=plan || rows!=128 || idle!==1 || fault!==0)
       $fatal(1,"incomplete or idle early");
     $display("SWEEP mode=%0d rows=%0d ar=%0d words=%0d peak=%0d full=%0d addr_hold=%0d data_hold=%0d simultaneous=%0d",
        mode,rows,sent,got,peak,blocked,stall_a,stall_r,dual);
   end
 endtask
 // Verify the error forwarded on the accepted beat. A fault latches
 // until a reset and cannot be cleared by offering a new command.
 task automatic damaged(input integer id);
   integer position;
   reg [31:0] stalled;
   begin
     @(negedge clk);restart();
     ar_ready=1;ordy=1;
     if(id<=2)begin
        sv=1;sa=(id==1)?32'h00000040:32'hffffff80;
        #1;if(av!==0 || sr!==0)$fatal(1,"admitted illegal row");
        @(negedge clk);
     end else if(id==3)begin
        iv=1;#1;if(ir!==0 || ov!==0)$fatal(1,"orphan return accepted");
        @(negedge clk);
     end else begin
        // 4,5,6 = first half. 7,8,9 = second half. 10..12 = normal.
        // 13,14 = handle an error with a previously presented AR held
        // for the second half or for a separate next row, respectively.
        sv=1;sa=(id>=10 && id<=12)||id==14 ? 32'h00000f00:32'h00000f80;
        #1;if({av,sr}!==2'b11)$fatal(1,"request refused before injection");
        @(negedge clk);sv=0;
        if(id<=9)begin
           #1;if(av!==1 || len!==7 || addr!==4096)$fatal(1,"no second half");
           @(negedge clk);
        end
        if(id>=13)begin
           ar_ready=0;sv=id==14;sa=32'h01234500;
           #1;if(av!==1)$fatal(1,"no held request");
           stalled=addr;
        end
        case(id)
          4:position=2;5:position=7;6:position=0;
          7:position=9;8:position=15;9:position=11;
          10:position=7;11:position=15;12:position=1;
          default:position=0;
        endcase
        for(integer i=0;i<=position;i=i+1)begin
          iv=1;last=(id<=9 && i%8==7) || i==15;
          if(i==position)begin
             if(id==4 || id==5 || id==7 || id==8 || id==10 || id==11)last=!last;
             else resp=id==9?3:2;
             ordy=0;#1;
             if(ov!==1 || ir!==0 || lr==0)$fatal(1,"fault on stalled word lost");
             @(negedge clk);if(fault!==0)$fatal(1,"error prior to handshake");
             ordy=1;
          end
          #1;
          if(ov!==1 || ir!==1 || ll!==(i==15) || lr!==(i==position?(id==9?3:2):0))$fatal(1,"wrong fault response id=%d",id);
          @(negedge clk);
        end
        if(id>=13)begin
           iv=0;resp=0;ar_ready=1;#1;
           if(av!==1 || addr!==stalled || fault!==1)$fatal(1,"dropped outstanding AR on fault");
           @(negedge clk);
        end
     end
     iv=0;resp=0;sv=1;sa=32'd0;
     repeat(3)begin
        #1;if(fault!==1 || av!==0 || sr!==0 || idle!==0)$fatal(1,"fault lost %d",id);
        @(negedge clk);
     end
     $display("REJECT id=%0d sticky=1",id);
   end
 endtask
 initial begin
    @(negedge clk);rst=0;
    mapping(0);mapping(128);mapping(32'h23450080);mapping(32'hfffbe000);
    for(integer i=1;i<=128;i=i+1)begin
       @(negedge clk);bind_region=1;
       base=i==128 ? 32'hfffbe080 : 32'h23450080+i;
       @(negedge clk);
       if(bad!==1 || phys_w!==32'hfffffff0)$fatal(1,"bad region accepted");
    end
    bind_region=0;
    $display("INVALID low_bits=127 overflow=1 last_word=1");
    initialize();
    for(integer i=0;i<5;i=i+1)sequence_test(i);
    for(integer i=1;i<=14;i=i+1)damaged(i);
    // Abort a split following the first address. In hardware, the caller
    // must quarantine the upstream port and any outstanding responses.
    restart();sv=1;ar_ready=1;sa=32'h00000f80;
    @(negedge clk);sv=0;#1;
    if(av!==1 || addr!==4096)$fatal(1,"not holding second half");
    restart();sequence_test(0);
    $display("ALL PASS");$finish;
 end
endmodule
