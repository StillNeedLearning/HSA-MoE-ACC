// Optional producer of arm/scan/commit for v_transport, one in-order window.
// End-of-session can be requested early. Publication waits for the full
// 8192-word input AND output and the queue's 512 successful responses.
// On cancellation/error, keep the route selected and the dirty tags intact.
// A supervisor must isolate the port and drain outstanding traffic before reset.
module scan_owner(
 input wire clk,rst,
 input wire request,allowed,visible,dirty,release_request,
 input wire read_on,read_take,input wire [12:0] word_index,input wire consume,
 input wire queue_done,queue_failed,transport_error,abort_scan,external_idle,
 output wire arm,scan,commit,publish,output reg busy,failed
);
 reg [13:0] inputs_seen,outputs_seen;
 reg requested;
 wire safe=allowed && !transport_error && !abort_scan;
 assign arm=request && !busy && !failed && safe && visible && dirty && read_on;
 wire bad_input=read_take && (inputs_seen[13] || word_index!=inputs_seen[12:0]);
 wire bad_output=consume && outputs_seen>=inputs_seen;
 wire bad_now=(request && !arm) ||
              (busy && (!safe || queue_failed || bad_input || bad_output)) ||
              (arm && (read_take || consume));
 wire full=inputs_seen[13] && outputs_seen[13];
 // Commit does not use combinational FIFO ready or input handshake paths.
 // The owner must deassert read_on only after stopping R and consumer traffic.
 assign commit=busy && !failed && safe && !request && !read_on && full &&
               queue_done && !queue_failed && (requested || release_request);
 assign scan=arm || (busy && !commit);
 assign publish=external_idle && !request && !busy && !dirty && !failed && !transport_error;
 always @(posedge clk)begin
   if(rst)begin
     busy<=0;failed<=0;inputs_seen<=0;outputs_seen<=0;requested<=0;
   end else begin
     if(bad_now)failed<=1;
     if(arm)begin
       busy<=1;inputs_seen<=0;outputs_seen<=0;requested<=release_request;
     end else if(commit)begin
       busy<=0;requested<=0;
     end else if(busy)begin
       if(release_request)requested<=1;
       if(read_take && !inputs_seen[13])inputs_seen<=inputs_seen+1'b1;
       if(consume && !outputs_seen[13])outputs_seen<=outputs_seen+1'b1;
     end
   end
 end
endmodule
