// Observation only. For the non-posted SW-only test, log every accepted
// input, adapter queue push and physical memory command outside the B scan.
// A missing event leaves an idle cycle in the independent gather replay.
integer gather_fd;
initial begin
  gather_fd=$fopen("transactions.csv","w");
  if(!gather_fd || (SWW!=1 && SWW!=4) || !FILL || !HASH ||
     (WQD!=4 && WQD!=8 && WQD!=16))$fatal(1,"gather setup");
  $fdisplay(gather_fd,"tick,t,accept,ready,word,be,push,q0,q1,cmd,we,a0,a1");
end
wire [1:0] tx_cmd=nc & nrdy;
wire tx_accept=sw_req && sw_ready;
always @(posedge clk)if(!rst)begin
 if(reading && (tx_accept || dut.qw_push!=0 || dut.qw_n[0]!=0 || dut.qw_n[1]!=0))
   $fatal(1,"gather path was not idle on physical V scan");
 if(!reading && (tx_accept || dut.qw_push!=0 || tx_cmd!=0))
    $fdisplay(gather_fd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d",
       tick,t,tx_accept,sw_ready,tx_accept ? sw_addr : 0,tx_accept ? sw_be : 0,
       dut.qw_push,dut.qw_n[0],dut.qw_n[1],tx_cmd,tx_cmd & nwe,
       tx_cmd[0] ? na[0] : 0,tx_cmd[1] ? na[1] : 0);
end
