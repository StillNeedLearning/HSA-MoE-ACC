// Completion adapter for one committed, in-order V region. The scheduler
// reserves the range and supplies the matching QST address decoder. A posted
// scale is accepted once and its B is routed back to this command only.
// This block never authorizes speculative tokens. Errors require isolation
// and a reset by the owner. All other units retain the normal global fence.
module qst_guard #(parameter integer PUBLISH_EACH=0)(
 input wire clk,rst,
 input wire start,authorized,occupied,at_boundary,dirty,
 input wire [2:0] layer,input wire [1:0] head,input wire [7:0] slot,
 input wire local_accept,packing,token_stored,scale_accept,scale_reply,
 input wire [1:0] scale_status,
 input wire cache_idle,other_idle,cache_fault,
 output wire admit,head_idle,data_visible,external_idle,
 output reg fault
);
 reg active,posted,replied,completed,stored;
 reg [1:0] expected;
 reg [3:0] beats;
 reg [2:0] owner;
 reg [7:0] tag;
 wire match_owner=(owner==layer);
 wire fresh_token=(expected==0);
 wire same_token=match_owner && tag==slot;
 // Boundary forces a drain before reusing the same local byte banks.
 // Only the forced-publication experiment forbids ALL inter-token
 // continuation with dirty history. Keep same-token checks on heads 1..3.
 wire follows=!dirty || (!PUBLISH_EACH && completed && match_owner && !at_boundary && slot==tag+1'b1);
 wire good=!fault && !cache_fault;
 assign admit=good && authorized && !occupied && !active && layer<5 &&
              head==expected && (fresh_token ? follows : same_token);
 // The last accepted beat can still be in the local RAM write pipeline.
 wire finish=active && beats==8 && !packing && replied &&
             (expected!=3 || token_stored || stored);
 // A prior QST can be reporting done on the next start edge. Admission
 // must gate the new start, never revoke a completed head's idle signal.
 assign head_idle=good && (!active || finish);
 assign data_visible=good && authorized && completed && !active && !start && same_token;
 assign external_idle=good && cache_idle && other_idle && fresh_token &&
                      !active && !start && !occupied;
 always @(posedge clk)begin
   if(rst)begin
     active<=0;posted<=0;replied<=0;completed<=0;stored<=0;expected<=0;
     owner<=0;tag<=0;beats<=0;fault<=0;
   end else begin
     if(cache_fault)fault<=1;
     if(start)begin
       if(!admit)fault<=1;
       else begin
         active<=1;posted<=0;replied<=0;completed<=0;stored<=0;beats<=0;
         owner<=layer;tag<=slot;
       end
     end
     if(local_accept)begin
       if(!active || beats>=8 || packing)fault<=1;
       else beats<=beats+1'b1;
     end
     if(token_stored)begin
       if(!active || expected!=3 || beats!=8 || stored)fault<=1;
       else stored<=1;
     end
     if(scale_accept)begin
       if(!active || posted)fault<=1;
       else posted<=1;
     end
     if(scale_reply)begin
       if(!active || !posted || replied || scale_status!=0)fault<=1;
       else replied<=1;
     end
     if(finish && good)begin
       active<=0;expected<=expected+1'b1;completed<=expected==3;
     end
   end
 end
endmodule
