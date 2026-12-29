// Use the actual upstream footprint and conflict functions, not a mock
// scoreboard. The tested V lock is an additional veto at physical issue.
module tb_v_region;
 import otpu_pkg::*;
 localparam [31:0] P=32'h23450100;
 localparam integer COUNT=256*4*8;
 reg clk=0,rst,restore,acquire,quiescent,authorized,failure;
 reg [31:0] base,first,last;
 reg begin_step,end_step,retire,dirty,idle,overflow;
 wire [1:0] safe,owned,public_ready,fault;
 for(genvar g=0;g<2;g=g+1)begin:mode
   v_region #(.SPLIT(g)) guard_inst(
    .safe(safe[g]),.owned(owned[g]),.public_ready(public_ready[g]),.fault(fault[g]),.*);
 end
 task automatic tick;
   begin #2;clk=1;#2;clk=0;#2;end
 endtask
 task automatic init;
   begin
    rst=1;restore=0;acquire=0;quiescent=1;authorized=1;failure=0;
    first=P;last=P+3;overflow=0;begin_step=0;end_step=0;retire=0;dirty=0;idle=1;
    base=P;tick();rst=0;#1;
    if({safe,owned,public_ready,fault}!==8'd0)$fatal(1,"cold reset exposed memory");
    restore=1;tick();restore=0;#1;
    if(safe!==3 || public_ready!==3 || fault!==0)$fatal(1,"initial restore");
   end
 endtask
 task automatic bind_ok(input [31:0] p);
   begin
    base=p;first=p+33792;last=p+33795;acquire=1;#1;
    if(safe!==0 || public_ready!==0)$fatal(1,"acquisition race");
    tick();acquire=0;base=32'hffff_ffff;#1;
    if(safe!==0 || owned!==3 || public_ready!==0 || fault!==0)$fatal(1,"bind");
   end
 endtask
 task automatic begin_ok;
   begin begin_step=1;tick();begin_step=0;dirty=1;idle=0;end
 endtask
 task automatic end_ok;
   begin
    end_step=1;tick();end_step=0;#1;
    if(owned!==3 || public_ready!==0 || fault!==0)$fatal(1,"private ended");
   end
 endtask
 task automatic drop_ok;
   begin
    dirty=0;idle=1;retire=1;#1;
    if(safe!==0 || public_ready!==0)$fatal(1,"release race");
    tick();retire=0;#1;
    if(safe!==3 || owned!==0 || public_ready!==3 || fault!==0)$fatal(1,"release");
   end
 endtask
 integer probes=0;
 task automatic probe(input [31:0] a,b,input bit ovfl,input [1:0] allow);
   begin
    first=a;last=b;overflow=ovfl;#1;probes=probes+1;
    if(safe!==allow || fault!==0)
     $fatal(1,"interval %h..%h should pass %b saw %b",a,b,allow,safe);
    overflow=0;
   end
 endtask
 task automatic sweep(input [31:0] p);
   reg [31:0] k,v;
   begin
     init();bind_ok(p);begin_ok();end_ok();
     for(integer h=0;h<4;h=h+1)begin
       k=p+67584*h;v=k+33792;
       for(integer i=0;i<67584;i=i+4)probe(k+i,k+i+3,0,i<33792?2:0);
       probe(v-1,v-1,0,2);probe(v-1,v,0,0);probe(v,v,0,0);
       probe(v+33791,v+33791,0,0);
       if(h<3)probe(v+33791,v+33792,0,0);
     end
     if(p>0)probe(p-1,p-1,0,3);
     if(p<32'hfffbe000)probe(p+270336,p+270337,0,3);
     probe(p,p+270335,0,0);probe(0,32'hffffffff,0,0);
     probe(32'hfffffffc,3,1,0);probe(8,4,0,0);probe(0,3,1,0);
     begin_ok();end_ok();probe(p+33792,p+33795,0,0);drop_ok();
   end
 endtask
 task automatic reject(input integer n);
   begin
    init();
    if(n==1)begin base=32'hfffbe080;acquire=1;end
    if(n==2)begin quiescent=0;acquire=1;end
    if(n==3)begin authorized=0;acquire=1;end
    if(n==4)begin dirty=1;acquire=1;end
    if(n==5)begin idle=0;acquire=1;end
    if(n==6)begin begin_step=1;end
    if(n==7)begin retire=1;end
    if(n>=8 && n<=19)begin
     bind_ok(P);
     if(n==8)acquire=1;
     if(n==9)retire=1;
     if(n==10)end_step=1;
     if(n>=11)begin
       begin_ok();
       if(n==11)begin_step=1;
       if(n==12)retire=1;
       if(n==13)begin retire=1;end_step=1;end
       if(n>=14)begin
         end_ok();
         if(n==14)begin retire=1;idle=1;end
         if(n==15)begin retire=1;dirty=0;end
         if(n==16)begin retire=1;failure=1;dirty=0;idle=1;end
         if(n==17)authorized=0;
         if(n==18)restore=1;
         if(n==19)begin dirty=0;idle=1;retire=1;begin_step=1;end
       end
     end
    end
    if(n>=20)begin base=P+(n-19);acquire=1;end
    #1;
    if(safe!==0 || public_ready!==0 || owned!==0)$fatal(1,"invalid control exposed memory %0d",n);
    tick();acquire=0;retire=0;restore=0;dirty=0;idle=1;authorized=1;
    failure=0;begin_step=0;end_step=0;tick();
    if(safe!==0 || public_ready!==0 || owned!==0 || fault!==3)$fatal(1,"fault did not stick %0d",n);
   end
 endtask

 // Rows contain the original direct single-head command, experimental
 // four-head command and a competing instruction, encoded by opentpu.isa.
 reg [767:0] rom[0:COUNT-1];
 function automatic cmd_t decode(input [255:0] words);
   cmd_t c;
   c='0;c.op=words[7:0];c.flags=words[31:24];
   c.w1=words[63:32];c.w2=words[95:64];c.w3=words[127:96];
   c.w4=words[159:128];c.w5=words[191:160];c.w6=words[223:192];c.w7=words[255:224];
   return c;
 endfunction
 cmd_t direct,batch,peer;
 fp_t di,ba,pe;
 integer fd;
 initial begin
   $readmemh("issued.hex",rom);
   fd=$fopen("observed.csv","w");
   if(!fd || (^rom[COUNT-1])===1'bx)$fatal(1,"missing issued instructions");
   $fdisplay(fd,"index,direct,batched,whole_blocked,split_blocked");
   init();bind_ok(P);begin_ok();
   for(integer i=0;i<COUNT;i=i+1)begin
      direct=decode(rom[i][255:0]);batch=decode(rom[i][511:256]);peer=decode(rom[i][767:512]);
      di=footprint(direct,128,1);ba=footprint(batch,128,1);pe=footprint(peer,128,1);
      if(direct.op!==OP_QST || batch.op!==OP_QST ||
         (peer.op!==OP_LD && peer.op!==OP_ST) || peer.w3==0)$fatal(1,"bad instruction");
      first=peer.w1;last=first+4*peer.w3-1;#1;
      $fdisplay(fd,"%0d,%0d,%0d,%0d,%0d",i,conflict(pe,di),conflict(pe,ba),!safe[0],!safe[1]);
   end
   $fclose(fd);end_ok();probe(P+66560,P+66563,0,0);drop_ok();
   sweep(0);sweep(128);sweep(P);sweep(32'hfffbe000);
   for(integer e=1;e<=146;e=e+1)reject(e);
   $display("REGION commands=%0d probes=%0d rejected=146",COUNT,probes);
   $display("ALL PASS");$finish;
 end
endmodule
