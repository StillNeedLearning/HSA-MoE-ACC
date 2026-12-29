task update;
 integer a,g,at_launch;
 begin
    if((!wc && !direct) || !wr_idle || q_ready!==1)$fatal(1,"wrong batch setup");
    row_id=0;nq=0;nscale=0;issued_rows=0;scale_count=0;private_count=0;
    for(h=0;h<4;h=h+bundle)begin
       #1;
       if(!q_ready || !wr_idle || packed_busy || !head_done)$fatal(1,"QST start while busy");
       cmd='0;cmd.op=OP_QST;cmd.flags=1;cmd.w1=h*128;cmd.w2=base;
       cmd.w3=32'h22000+4*h;cmd.w4=32'h10000+bundle;
       cmd.w5=128;cmd.w6=direct?32768:128;cmd.w7=direct?256:1;
       ustart=tick;at_launch=tick-start_tick;q_on=1;q_start=1;
       @(negedge clk);q_start=0;
       while(!q_done && tick-ustart<100000 && !expected_fault)@(negedge clk);
       if(expected_fault || invalid_event || row_reject)begin
          repeat(3)@(negedge clk);
          $fatal(1,"missing rejection");
       end
       if(q_done!==1 || nq!=0 || nscale!=0 || row_id!=h+bundle || !head_done || !wr_idle ||
          row_cmd_ok!==1 || row_ready!==(row_id==4))$fatal(1,"QST completion before pending writes");
       q_on=0;issued_rows=issued_rows+1;
       for(g=h;g<h+bundle;g=g+1)begin
          a=131072+g*1024+4*slot;
          wanted[a/64][(a%64)*8+:32]=q_rows[4*t+g][4127:4096];
          published[a/64]=wanted[a/64];
          for(integer i=0;i<128;i=i+1)begin
            a=g*32768+i*256+slot;
            wanted[a/64][(a%64)*8+:8]=src[32*t+8*g+i/16][(i%16)*8+:8];
            if(!wc)published[a/64]=wanted[a/64];
          end
          $display("ROW_TIME t=%0d h=%0d cmd=%0d first=%0d tag=%0d addr=%0d scale=%0d code=%0d tail=%0d busy=%0d end_tick=%0d",
             t,g,issued_rows,at_launch,139264+4*g,131072+1024*g+4*slot,scale_at[g],first_at[g],code_at[g],out_before[g],tick-start_tick);
       end
       // Every externally completed SW write is now visible in the image.
       // The unpublished WC column is verified after capture below.
       for(integer k=0;k<SZ;k=k+1)if(mem[k]!==published[k])$fatal(1,"QST acknowledged too early");
    end
    if(scale_count!=4 || private_count!=(wc?128:0) || !row_ready || !rd_idle)$fatal(1,"row traffic");
    if(wc)begin
       mask_now=mask_now | (1<<(slot%16));
       if(!dirty || wc_idle || local_mask!==mask_now[15:0] || boundary!==((slot%16)==15))
          $fatal(1,"incomplete batched capture");
    end
    compare_all();
 end
endtask
