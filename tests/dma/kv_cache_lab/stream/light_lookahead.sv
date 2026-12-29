// Window-only, ordered, 16-beat bursts, two requested rows per burst.
// Keep the same fixed modes (0..4) for calibration. Mode 5 adjusts only
// between three and four extra bursts. Hold an offered address until taken.
module light_lookahead #(parameter integer COUNT_W=10)(
 input wire clk,rst,launch,active,peer_transfer,
 input wire [2:0] mode,input wire [3:0] credit,
 input wire [COUNT_W:0] requests,input wire [COUNT_W-1:0] issued,limit,complete,
 input wire [6:0] level,input wire have,consumer_ready,r_valid,ar_ready,
 output wire issue, output wire [2:0] ahead
);
 reg held,peer_q,warm,boost;
 reg [1:0] misses;
 reg [2:0] backed;
 assign ahead=mode==5 ? (boost ? 3'd4 : 3'd3) : mode;
 wire [COUNT_W+1:0] allowed={1'b0,requests}+{ahead,1'b0};
 wire eligible=active && requests!=0 && issued<limit &&
               ({1'b0,issued,1'b0}+2'd2<=allowed) && (issued-complete<credit);
 assign issue=held || eligible;
 // The peer indication comes from the shared port before its register slice.
 wire dry=consumer_ready && !have && !r_valid && issued>complete && !peer_q;
 wire high=level>=32 && have;
 always @(posedge clk)begin
   if(rst || launch || !active)begin
     held<=0;peer_q<=0;warm<=0;boost<=0;misses<=0;backed<=0;
   end else begin
     held<=issue && !ar_ready;
     peer_q<=peer_transfer;
     if(r_valid)warm<=1;
     // Count ready opportunities in a single empty interval. Ignore the
     // initial cold start, a non-ready core and cycles serving the peer.
     if(!warm || have || r_valid || boost)misses<=0;
     else if(dry)begin
       if(misses==2)begin boost<=1;misses<=0;end
       else misses<=misses+1'b1;
     end
     // Count blocked core beats during a high-water interval. If the
     // queue falls below half full, restart the test.
     if(!boost || !high)backed<=0;
     else if(!consumer_ready)begin
       if(&backed)begin boost<=0;backed<=0;end
       else backed<=backed+1'b1;
     end
   end
 end
endmodule
