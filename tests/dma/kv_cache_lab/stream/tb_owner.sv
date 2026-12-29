// Drive the handoff contract directly, including misleading completion
// indicators. AXI and the storage module are exercised in separate replays.
module tb_owner;
reg clk=0;
always #5 clk=~clk;
reg rst,request,allowed,visible,dirty,release_request,read_on,read_take,consume;
reg [12:0] word_index;
reg queue_done,queue_failed,transport_error,abort_scan,external_idle;
wire arm,scan,commit,publish,busy,failed;
scan_owner dut(.*);
integer kind,ni,no,commits,starts,delayed;
reg expected_commit;
always @(posedge clk)begin
 if(!rst)begin
   if(commit!==expected_commit || (publish && (failed || busy || dirty || request)))
       $fatal(1,"publication case=%d input=%d output=%d done=%b commit=%b",kind,ni,no,queue_done,commit);
   if(arm)starts<=starts+1;
   if(commit)commits<=commits+1;
   if(read_take)ni<=ni+1;
   if(consume)no<=no+1;
   if(busy && queue_done && !commit)delayed<=delayed+1;
 end
end
task tick;begin @(negedge clk);end endtask
task reset_case;begin
  rst=1;request=0;allowed=1;visible=1;dirty=1;release_request=0;read_on=0;
  read_take=0;consume=0;word_index=0;queue_done=0;queue_failed=0;
  transport_error=0;abort_scan=0;external_idle=1;expected_commit=0;
  ni=0;no=0;starts=0;commits=0;delayed=0;
  repeat(3)tick;rst=0;
end endtask
task row;begin
 read_take=1;consume=(ni>0);
 word_index=ni;
 if(kind==6 && ni==1023)word_index=1022;
 if(kind==7 && ni==12)allowed=0;
 if(kind==8 && ni==64)abort_scan=1;
 if(kind==11 && ni==100)transport_error=1;
 if(kind==13 && ni==8)request=1;
 if(kind==14 && ni==0)consume=1;
 tick;
 read_take=0;consume=0;allowed=1;abort_scan=0;transport_error=0;request=0;
end endtask
task exercise;begin
 reset_case;
 allowed=kind!=10;visible=kind!=12;dirty=kind!=15;
 request=1;read_on=1;release_request=kind!=2;
 tick;
 request=0;release_request=0;allowed=1;visible=1;
 if(kind==10 || kind==12 || kind==15)begin
   if(starts || !failed || busy)$fatal(1,"rejected scan armed");
 end else begin
   if(!busy || starts!=1 || failed)$fatal(1,"launch");
   repeat(8190)row;
   queue_done=(kind!=1 && kind!=4);
   // A completed write queue alone does not end the input scan.
   read_on=0;repeat(5)tick;
   read_on=1;row;
   if(kind==5)begin
     read_on=0;repeat(128)tick;
     if(failed || commits || !busy)$fatal(1,"missing last word");
     abort_scan=1;tick;abort_scan=0;
   end else begin
     row;
     if(kind==9)row;
     // Hold the last output while every input and response is in.
     read_on=0;repeat(7)tick;
     if(kind==3)repeat(90)tick;
     read_on=1;consume=1;tick;consume=0;
     if(kind==4)begin queue_failed=1;queue_done=1;tick;queue_failed=0;end
     read_on=0;
     if(kind<=3)begin
       if(kind==1)begin repeat(60)tick;queue_done=1;end
       if(kind==2)begin repeat(11)tick;release_request=1;end
       external_idle=0;expected_commit=1;tick;
       expected_commit=0;release_request=0;dirty=0;
       repeat(5)tick;
       if(publish || commits!=1 || failed || busy || scan || ni!=8192 || no!=8192)
          $fatal(1,"successful completion");
       external_idle=1;repeat(2)tick;
       if(!publish || commits!=1)$fatal(1,"publication lost");
     end
   end
 end
 if(kind>=4)begin
   queue_failed=0;queue_done=1;read_on=0;release_request=1;
   repeat(12)tick;
   if(!failed || publish || commits || (starts && (!busy || !scan)))
      $fatal(1,"failed scan released case=%d",kind);
 end
 $display("HANDOFF id=%0d starts=%0d inputs=%0d outputs=%0d delay=%0d commits=%0d failed=%0d publish=%0d",
  kind,starts,ni,no,delayed,commits,failed,publish);
end endtask
initial begin
 for(kind=0;kind<16;kind=kind+1)exercise;
 $display("ALL PASS");$finish;
end
endmodule
