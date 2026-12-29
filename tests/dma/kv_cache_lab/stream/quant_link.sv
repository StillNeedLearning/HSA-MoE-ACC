// Unmodified upstream quantizer and an optional, unmodified otpu_rs
// between its four-word SW port and the experimental ROW consumer.
// The TMEM grant can stop the quantizer without stopping already accepted
// writes. The external scheduler must retain ownership to the LAST reply.
// Only QST ROW writes are exercised here. QONCE is disabled; ACT and
// banking outputs stay visible in the out-of-context resource comparison.
module quant_link import otpu_pkg::*; #(
 parameter integer BUFFERED=1,PIPE=1
)(
 input wire clk,rst,start,input cmd_t cmd,output wire rdy,done,
 input wire tmem_allow,output wire allow_read,
 output wire [7:0] t_ren,t_ren2,t_rben,t_rben2,
 output wire [7:0][31:0] t_raddr,t_raddr2,t_rbad,t_rbad2,
 input wire [7:0][31:0] t_rdata,t_rdata2,
 input wire [31:0] t_rdata3,output wire t_ren3,output wire [31:0] t_raddr3,
 output wire [15:0] act_we,output wire [7:0] act_row,act_off,asc_row,
 output wire [31:0] act_idx,output wire [15:0][7:0] act_data,
 output wire act_dup,asc_we,output wire [15:0] asc_blk,output wire [63:0] asc_data,
 output wire pf_u,output wire [31:0] pf_frz,
 input wire grant,drained,output wire want,req,we,
 output wire [31:0] word_addr,output wire [127:0] bytes,output wire [15:0] be
);
 wire q_want,q_req,q_we,room,ready_end;
 wire [31:0] q_addr;
 wire [127:0] q_data;
 wire [15:0] q_be;
 if(PIPE)begin:q
   // Keep address, data, strobes and write flag together until accepted.
   otpu_rs #(.W(177)) cut(clk,rst,q_req,room,{q_we,q_addr,q_data,q_be},
                         want,grant,{we,word_addr,bytes,be});
   assign allow_read=tmem_allow && (!q_want || room);
   assign req=want && grant;
   assign ready_end=drained && !want && !q_req;
 end else begin:pass
   assign room=grant;
   assign allow_read=tmem_allow && grant;
   assign {want,req,we,word_addr,bytes,be}={q_want,q_req,q_we,q_addr,q_data,q_be};
   assign ready_end=drained;
 end
 otpu_quant #(.D(128),.LANES(8),.TLANES(8),.GR(16),.XD(32),.SWW(4),.PW(2),.QSTB(BUFFERED)) quant(
   .gnt(allow_read),.a_want(q_want),.a_hold(),.a_rdy(1'b1),.act_wv(),.wr_idle(ready_end),
   .a_req(q_req),.a_we(q_we),.a_addr(q_addr),.a_wdata(q_data),.a_be(q_be),.*);
endmodule
