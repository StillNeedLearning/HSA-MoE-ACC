// Dedicated DDR fixture for 8- or 16-beat physical reads. This file
// drives DATA from the actual accepted addresses and lengths. The original
// logical-row reference stays in the downstream MXU + result checks.
integer half_address[0:255],return_at[0:255];
reg tail_of_burst[0:255];
integer emitted_ar=0,physical_ends=0,page_splits=0;
wire [7:0] target_half=(rs>>3);
wire [7:0] post_half=2*ag-waiting_second;
wire [31:0] logical_expected=begin_byte+256*ag-128*waiting_second;
wire page_short=phys_ar[11:0]==12'hf80;
wire [7:0] desired_len=(waiting_second || page_short) ? 7 : 15;
wire [7:0] next_half=post_half+1'b1;
wire end_physical=rs%8==7 && tail_of_burst[target_half];
wire [127:0] sendword=mem[half_address[target_half]+rs%8];
assign rs_v=allow_r && tile_service && peer_accepts_r && read_on &&
            rs<ag*16-8*waiting_second && cyc>=return_at[target_half];
always @(posedge clk)if(!rst)begin
   if(arvo)begin
      if(!read_on || aro[31:0]!==logical_expected || phys_ar[6:0]!=0 ||
         (waiting_second && phys_ar[11:0]!=0) || aro[39:32]!==desired_len ||
         phys_ar[11:0]+(aro[39:32]+1)*16>4096 || logical_expected+(aro[39:32]+1)*16>131072)
          $fatal(1,"invalid physical AR t=%0d ag=%0d addr=%h len=%0d",t,ag,phys_ar[31:0],aro[39:32]);
      if(arok)begin
         half_address[post_half]<=aro[31:4];
         return_at[post_half]<=cyc+delay_r;
         tail_of_burst[post_half]<=aro[39:32]==7;
         if(aro[39:32]==15)begin
            half_address[next_half]<=aro[31:4]+8;
            return_at[next_half]<=cyc+delay_r;
            tail_of_burst[next_half]<=1;
         end
         emitted_ar<=emitted_ar+1;
         if(!waiting_second)ag<=ag+1;
         if(page_short)page_splits<=page_splits+1;
         waiting_second<=page_short;
      end
   end
   if(rs_v && rs_ready && end_physical)physical_ends<=physical_ends+1;
   if(verify_on && !audit_addr)begin
      if(waiting_second || physical_ends!=emitted_ar || emitted_ar!=512+page_splits ||
         page_splits!=32*page_half || rg!=8192 || !endpoint.page_idle)
           $fatal(1,"unfinished physical page read");
      $display("PAGE_AUDIT t=%0d rows=%0d split=%0d requests=%0d replies=%0d",t,ag,page_splits,emitted_ar,physical_ends);
      emitted_ar<=0;page_splits<=0;physical_ends<=0;
   end
end
