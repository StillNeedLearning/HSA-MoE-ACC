// Drive wc_window directly. No mirror drives AR, AW, W or the consumer.
// Legal resets here occur only when the test slave has no live traffic.
module tb_port #(parameter integer GROUP=16, ROUTE=3);
 reg clk=0,rst=1;
 always #5 clk=~clk;
 integer ticks=0;
 reg [31:0] random_state=32'h59127453;
 always @(posedge clk)begin
   ticks<=ticks+1;
   if(ticks>=500000)$fatal(1,"port timeout");
   random_state<={random_state[30:0],random_state[31]^random_state[27]^random_state[2]^random_state[1]};
 end
 reg authorized=1,other_idle=1;
 reg [31:0] base_addr=0;
 reg [2:0] layer=0;
 reg [1:0] head=0;
 reg [7:0] slot=0;
 reg q_start=0,scale_posted=0,scale_reply=0;
 wire [1:0] scale_resp=0;
 reg fill_valid=0;
 reg [127:0] fill_data;
 wire fill_ready,admit,head_idle,visible,public_idle,dirty,boundary,fault;
 reg start_window=0,read_on=0,fence_at_end=0,abort_window=0;
 reg [3:0] credit=8;
 reg serial_flush=0;
 wire serial_ready;
 wire ar_valid,ir,ov,aw_valid,w_valid,b_ready,active,scan,commit;
 wire [31:0] ar_addr,aw_addr;
 wire [127:0] odata,w_data;
 wire [15:0] w_mask;
 integer nreq=0,ar=0,ri=0,sent=0,aw=0,w=0,paired=0,b=0;
 integer last_out=-1,ar_high=0,ncommit=0,split=0,backpress=0;
 integer last_ack=-1;
 reg [127:0] mem[0:8191],oracle[0:8191],write_data[0:511];
 reg [15:0] write_mask[0:511];
 integer due[0:511];
 reg [31:0] owner_base;
 reg [7:0] owner_slot;
 integer scenario=0;
 wire row_req=active && nreq<1024 && random_state[1];
 wire ar_ready=random_state[4] || random_state[6];
 wire aw_ready=random_state[7];
 wire w_ready=random_state[5] || random_state[10];
 wire ordy=random_state[13] && (sent!=8191 || random_state[15:14]==2'b00);
 wire iv=ri<ar*16;
 wire [127:0] idata=mem[ri%8192];
 wire last=ri%16==15;
 wire [1:0] read_resp=0,b_resp=0;
 wire b_valid=b<paired && ticks>=due[b%512] &&
              (b!=511 || (last_out>=0 && ticks>=last_out+23));
 wc_window #(.GROUP(GROUP),.REGISTER_ROUTE(ROUTE)) target(.*);
 reg [3:0] stalled=0;
 reg [31:0] prev_ar,prev_aw;
 reg [143:0] prev_write;
 reg [127:0] prev_out;
 reg monitoring=0;
 always @(posedge clk)begin
   if(!rst && monitoring)begin
     if(stalled[3] && (!ar_valid || ar_addr!==prev_ar))$fatal(1,"unstable AR");
     if(stalled[2] && (!aw_valid || aw_addr!==prev_aw))$fatal(1,"unstable AW");
     if(stalled[1] && (!w_valid || {w_mask,w_data}!==prev_write))$fatal(1,"unstable W");
     if(stalled[0] && (!ov || odata!==prev_out))$fatal(1,"unstable output");
     if(ar-ri/16>credit || aw-b>8 || w-b>8 || b>paired || ri<sent || ri-sent>65)
        $fatal(1,"in-flight counts");
     if(ar-ri/16>ar_high)ar_high<=ar-ri/16;
     if(public_idle && (!other_idle || dirty || active || fault || b!=512 || sent!=8192))
        $fatal(1,"premature publication");
     if(commit)begin
       if(read_on || !dirty || b!=512 || ri!=8192 || sent!=8192 || fault)
          $fatal(1,"bad commit edge");
       ncommit<=ncommit+1;
     end
     if(row_req)nreq<=nreq+1;
     if(ar_valid && ar_ready)begin
       if(ar>=512 || ar_addr!==owner_base+ar*256 || ar_addr[7:0]!=0)$fatal(1,"read address");
       ar<=ar+1;
     end
     if(iv && ir)ri<=ri+1;
     if(ov && !ordy)backpress<=backpress+1;
     if(ov && ordy)begin
       if(sent>=8192 || odata!==oracle[sent])$fatal(1,"wrong output at %0d",sent);
       if(sent==8191)last_out<=ticks;
       sent<=sent+1;
     end
     if((aw_valid && aw_ready)!=(w_valid && w_ready))split<=split+1;
     if(aw_valid && aw_ready)begin
       if(aw>=512 || aw_addr!==owner_base+aw*256+(owner_slot/16)*16)
          $fatal(1,"physical AW");
       aw<=aw+1;
     end
     if(w_valid && w_ready)begin
       if(w>=512 || w_mask!==(16'b1<<owner_slot[3:0]) || (^w_data)===1'bx)
          $fatal(1,"write mask");
       write_data[w]<=w_data;write_mask[w]<=w_mask;
       w<=w+1;
     end
     if(paired<aw && paired<w)begin
       for(integer m=0;m<16;m=m+1)if(write_mask[paired][m])begin
         if(write_data[paired][m*8+:8]!==oracle[paired*16+owner_slot/16][m*8+:8])
            $fatal(1,"write payload");
         mem[paired*16+owner_slot/16][m*8+:8]<=write_data[paired][m*8+:8];
       end
       due[paired]<=ticks+3+random_state[24:20];
       paired<=paired+1;
     end
     if(b_valid && b_ready)begin
       if(!dirty || public_idle || commit)$fatal(1,"dirty flag lost before response");
       if(b==511)last_ack<=ticks;
       b<=b+1;
     end
   end
   stalled<=rst || !monitoring ? 0 : {ar_valid && !ar_ready,aw_valid && !aw_ready,w_valid && !w_ready,ov && !ordy};
   prev_ar<=ar_addr;prev_aw<=aw_addr;prev_write<={w_mask,w_data};prev_out<=odata;
 end
 integer compared=0;
 task reject_changes;
   reg [31:0] kept;
   begin
     // Combinational probes only, all restored before the next sampling edge.
     kept=base_addr;
     for(integer bitno=0;bitno<32;bitno=bitno+1)begin
       base_addr=kept^(32'd1<<bitno);#0.02;
       if(admit!==0)$fatal(1,"changed base was admitted bit=%0d",bitno);
       compared=compared+1;
     end
     base_addr=kept;#0.02;
     if(!admit)$fatal(1,"base not restored");
   end
 endtask
 task initialize;
   begin
     monitoring=0;rst=1;abort_window=0;authorized=1;other_idle=1;
     read_on=0;start_window=0;fence_at_end=0;serial_flush=0;head=0;layer=0;slot=0;
     repeat(4)@(negedge clk);rst=0;@(negedge clk);
     if(fault || !public_idle || dirty || active || scan || commit)$fatal(1,"idle after reset");
   end
 endtask
 task fill;
   begin
     for(integer h=0;h<4;h=h+1)begin
       head=h;@(negedge clk);
       if(h==1)reject_changes;
       if(!admit || fault)$fatal(1,"head denied h=%0d",h);
       q_start=1;@(negedge clk);q_start=0;
       scale_posted=1;@(negedge clk);scale_posted=0;
       for(integer j=0;j<8;j=j+1)begin
         for(integer k=0;k<16;k=k+1)begin
           fill_data[k*8+:8]=(h*137+j*31+k*7+scenario*73+slot+39)%256;
           oracle[(h*128+j*16+k)*16+slot/16][(slot%16)*8+:8]=fill_data[k*8+:8];
         end
         fill_valid=1;
         @(posedge clk);while(!fill_ready)@(posedge clk);
         @(negedge clk);fill_valid=0;
       end
       repeat(6)@(negedge clk);
       if(head_idle || visible || public_idle)$fatal(1,"did not await scale response");
       scale_reply=1;@(negedge clk);scale_reply=0;
       while(!head_idle)@(negedge clk);
       @(negedge clk);
     end
     if(!visible || !dirty || public_idle || fault)$fatal(1,"not ready after QST");
   end
 endtask
 task episode(input [31:0] address,input [7:0] position,input integer cap,input integer serial,input integer cancel);
   begin
     scenario=scenario+1;
     nreq=0;ar=0;ri=0;sent=0;aw=0;w=0;paired=0;b=0;split=0;backpress=0;
     last_out=-1;last_ack=-1;ar_high=0;ncommit=0;
     owner_base=address;base_addr=address;owner_slot=position;slot=position;
     layer=scenario%5;credit=cap;other_idle=0;
     for(integer i=0;i<8192;i=i+1)begin
       mem[i]={4{32'h59a731b4 ^ (i*511+scenario*43)}};oracle[i]=mem[i];
     end
     monitoring=1;
     fill;
     if(serial && boundary)$fatal(1,"serial test requires interior slot");
     read_on=1;start_window=1;fence_at_end=!serial;
     @(negedge clk);start_window=0;fence_at_end=0;
     while(sent!=8192 && !fault)@(negedge clk);
     if(ri!=8192 || ar!=512 || active || !dirty || fault || public_idle || !backpress)
        $fatal(1,"delivery counts");
     if(serial)begin
       if(b || aw || w || scan)$fatal(1,"unexpected writeback");
       read_on=0;@(negedge clk);
       if(!serial_ready)$fatal(1,"serial not ready");
       serial_flush=1;@(negedge clk);serial_flush=0;
     end else if(!cancel)read_on=0;
     while(b!=512 && !fault)@(negedge clk);
     if(fault || last_ack-last_out<23 || !split || aw!=512 || w!=512 || paired!=512 || public_idle)
        $fatal(1,"missing final response");
     for(integer i=0;i<8192;i=i+1)if(mem[i]!==oracle[i])$fatal(1,"bad final DDR word");
     if(cancel)begin
       // All replies succeeded. Cancel at the exact edge that could commit.
       if(!dirty || !scan)$fatal(1,"scan not held");
       read_on=0;
       case(cancel)
         1:authorized=0;
         2:abort_window=1;
         3:base_addr=address^32'h01000000;
       endcase
       #1;if(commit || public_idle)$fatal(1,"failure bypassed commit gate");
       @(negedge clk);other_idle=1;authorized=1;abort_window=0;base_addr=address;
       repeat(9)begin
         @(negedge clk);
         if(!fault || !dirty || public_idle || admit || visible || commit || ncommit)
            $fatal(1,"fault not contained");
       end
     end else begin
       repeat(5)begin
         @(negedge clk);if(public_idle || fault)$fatal(1,"other master outstanding");
       end
       if(dirty || scan || ncommit!=1-serial)$fatal(1,"no local completion");
       other_idle=1;@(negedge clk);
       if(!public_idle || fault || commit)$fatal(1,"external idle missing");
     end
     $display("PORT id=%0d group=%0d route=%0d base=%0d slot=%0d cap=%0d serial=%0d cancel=%0d ar=%0d words=%0d sent=%0d receipts=%0d late=%0d peak=%0d split=%0d pauses=%0d commits=%0d dirty=%0d fault=%0d published=%0d",
       scenario,GROUP,ROUTE,address,position,cap,serial,cancel,ar,ri,sent,b,last_ack-last_out,ar_high,split,backpress,ncommit,dirty,fault,public_idle);
     monitoring=0;
   end
 endtask
 initial begin
   initialize;
   for(integer i=1;i<256;i=i+1)begin
     base_addr=32'h00150000+i;#0.01;
     if(admit!==0)$fatal(1,"unaligned start accepted");
   end
   base_addr=32'hfffe0100;#0.1;if(admit!==0)$fatal(1,"past end");
   base_addr=0;@(negedge clk);
   episode(32'h00000000,0,1,0,0);
   episode(32'hfffe0000,255,8,0,0);
   episode(32'h00000f00,6,2,1,0);
   episode(32'h7fffff00,128,4,0,0);
   episode(32'h00ffff00,15,8,0,1);
   initialize;episode(32'h33333300,127,4,0,2);
   initialize;episode(32'hfffe0000,255,8,0,3);
   initialize;episode(32'hfffe0000,1,8,1,0);
   if(compared!=256)$fatal(1,"base coverage");
   $display("BASE rejected_changes=%0d low_bytes=255 overflow=1",compared);
   $display("ALL PASS");$finish;
 end
endmodule
