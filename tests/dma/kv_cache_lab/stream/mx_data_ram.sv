// Resource probe only, not a competing MXU. Match the 1024-bit chunk
// data RAM of D=128, WG=1, XPOST=0, FIFO_STYLE=block in otpu_mxu.
// The upstream instance splits 29 columns of 36 bits as 8,7,7,7, with
// the final group ending at bit 1023. Keep the same per-group address
// copies at the interface. Control, scales, results and DSPs are excluded.
module mx_data_ram #(parameter integer DEPTH=64,localparam integer P=$clog2(DEPTH))(
 input wire clk,we,input wire [3:0][P-1:0] wa,ra,input wire [1023:0] wd,
 output wire [1023:0] rd
);
 for(genvar i=0;i<4;i=i+1)begin: banks
    localparam integer LO=(i==0)?0:288+(i-1)*252;
    localparam integer BITS=(i==0)?288:((i==3)?232:252);
    (* keep_hierarchy="yes" *)
    otpu_ram_1r1w #(.W(BITS),.N(DEPTH),.STYLE("block")) chunk(
       .clk(clk),.we(we),.wa(wa[i]),.wd(wd[LO+:BITS]),.re(1'b1),.ra(ra[i]),.rd(rd[LO+:BITS]));
 end
endmodule
