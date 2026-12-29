// Optional B12 connection for the host's four consecutive KV heads.
// One slice, INT8, WG=1, cap=256, D=d=128. Only V and V scales travel on
// this port. K, K scales and every other allocation are owned elsewhere.
// The input allocation from the host may be only 128-byte
// aligned. The base configuration requires 256. The optional page
// splitter handles 128 and verifies both halves of the return.
// No change to the per-head body, order, data, QST codes or fence protocol.
module head_map(
 input wire clk,rst,bind_region,input wire [31:0] base,output wire bad_base,
 input wire [31:0] offset_r,offset_w,output wire [31:0] phys_r,phys_w
);
 // Four lots of 67584 bytes = 0x42000. Each V starts 0x8400
 // bytes into that lot. Store the high 24 bits in units of 256 bytes.
 localparam [31:0] LAST=32'hfffbe000;
 assign bad_base=base[7:0]!=0 || base>LAST;
 reg [23:0] first[0:3];
 always @(posedge clk)begin
    for(integer h=0;h<4;h=h+1)begin
       if(rst)first[h]<=0;
       else if(bind_region && !bad_base)first[h]<=base[31:8]+24'd132+264*h;
    end
 end
 // v_endpoint is bound at zero. Only AW can address its 4 KiB of scales.
 wire scale=offset_w[17];
 wire [1:0] h=scale ? offset_w[11:10] : offset_w[16:15];
 wire [7:0] page=scale ? {6'b100000,offset_w[9:8]} : {1'b0,offset_w[14:8]};
 assign phys_r={first[offset_r[16:15]]+{17'b0,offset_r[14:8]},offset_r[7:0]};
 assign phys_w={first[h]+{16'b0,page},offset_w[7:0]};
endmodule

module head_window #(parameter integer MODE=6,GROUP=16,WINDOW_ROUTE=4,REGISTER_ADDR=0,PAGES=0)(
 input wire clk,rst,cfg_valid,input wire [31:0] cfg_base,output wire cfg_ready,
 input wire authorized,other_idle,input wire [2:0] layer,input wire [1:0] head,input wire [7:0] slot,
 input wire q_start,q_active,q_want,q_req,q_we,input wire [31:0] q_addr,
 input wire [127:0] q_data,input wire [15:0] q_be,output wire q_grant,head_idle,admit,
 input wire start_window,read_on,fence_at_end,abort_window,input wire [3:0] credit,
 input wire row_req,ar_ready,output wire ar_valid,output wire [31:0] ar_addr,
 input wire iv,output wire ir,input wire [127:0] idata,input wire last,input wire [1:0] read_resp,
 output wire ov,input wire ordy,output wire [127:0] odata,
 input wire serial_flush,output wire serial_ready,
 output wire aw_valid,input wire aw_ready,output wire [31:0] aw_addr,
 output wire w_valid,input wire w_ready,output wire [127:0] w_data,output wire [15:0] w_mask,
 input wire b_valid,output wire b_ready,input wire [1:0] b_resp,
 output wire active,visible,dirty,public_idle,fault,
 output wire [7:0] ar_len,output wire logical_last
);
 wire [31:0] local_ar,local_aw,mapped_r,mapped_w;
 wire bad_base,pre_ar,pre_aw,pre_arr,pre_awr;
 if(PAGES)begin: with_half
   head_map128 map(.clk(clk),.rst(rst),.bind_region(cfg_valid && cfg_ready),.base(cfg_base),.bad_base(bad_base),
                   .offset_r(local_ar),.offset_w(local_aw),.phys_r(mapped_r),.phys_w(mapped_w));
 end else begin: full
   head_map map(.clk(clk),.rst(rst),.bind_region(cfg_valid && cfg_ready),.base(cfg_base),.bad_base(bad_base),
                .offset_r(local_ar),.offset_w(local_aw),.phys_r(mapped_r),.phys_w(mapped_w));
 end
 wire row_valid,row_ready,inside_valid,inside_ready,page_fault,page_idle;
 wire [31:0] row_addr;
 wire [1:0] checked_resp;
 // Optionally include the *existing* two physical address register slices
 // in the measured top. Do not insert another pair in the testbench.
 if(REGISTER_ADDR)begin: capture
   otpu_rs #(.W(32)) ra(clk,rst,pre_ar,pre_arr,mapped_r,row_valid,row_ready,row_addr);
   otpu_rs #(.W(32)) wa(clk,rst,pre_aw,pre_awr,mapped_w,aw_valid,aw_ready,aw_addr);
 end else begin: straight
   assign row_addr=mapped_r;assign row_valid=pre_ar;assign pre_arr=row_ready;
   assign aw_addr=mapped_w;assign aw_valid=pre_aw;assign pre_awr=aw_ready;
 end
 if(PAGES)begin: split
   read_pages page(.clk(clk),.rst(rst),.s_valid(row_valid),.s_ready(row_ready),.s_addr(row_addr),
      .ar_valid(ar_valid),.ar_ready(ar_ready),.ar_addr(ar_addr),.ar_len(ar_len),
      .iv(iv),.ir(ir),.last(last),.read_resp(read_resp),.ov(inside_valid),.ordy(inside_ready),
      .logical_last(logical_last),.logical_resp(checked_resp),.idle(page_idle),.fault(page_fault));
 end else begin: pass
   assign ar_valid=row_valid;assign row_ready=ar_ready;assign ar_addr=row_addr;assign ar_len=15;
   assign inside_valid=iv;assign ir=inside_ready;assign logical_last=last;assign checked_resp=read_resp;
   assign page_fault=0;assign page_idle=1;
 end
 wire endpoint_fault,endpoint_idle,endpoint_visible,endpoint_admit,endpoint_done;
 assign fault=page_fault || endpoint_fault;
 assign public_idle=endpoint_idle && page_idle;
 assign visible=endpoint_visible && !page_fault;
 assign admit=endpoint_admit && !page_fault;
 assign head_idle=endpoint_done && !page_fault;
 // v_endpoint rejects an unaligned configuration before issuing any
 // traffic, and latches that fault until reset. Zero is the local origin.
 v_endpoint #(.MODE(MODE),.GROUP(GROUP),.WINDOW_ROUTE(WINDOW_ROUTE)) engine(
       .cfg_base({31'b0,bad_base}),.ar_addr(local_ar),.aw_addr(local_aw),
       .ar_valid(pre_ar),.ar_ready(pre_arr),.aw_valid(pre_aw),.aw_ready(pre_awr),
       .iv(inside_valid),.ir(inside_ready),.last(logical_last),.read_resp(checked_resp),
       .authorized(authorized && !page_fault),.public_idle(endpoint_idle),.fault(endpoint_fault),
       .admit(endpoint_admit),.head_idle(endpoint_done),.visible(endpoint_visible),.*);
`ifndef SYNTHESIS
 initial if(MODE!=4 && MODE!=6)$fatal(1,"head_window requires original V layout");
 always @(posedge clk)if(!rst)begin
   if(pre_ar && (local_ar>=131072 || local_ar[7:0]!=0 || (!PAGES && mapped_r[11:0]+256>4096)))
      $fatal(1,"bad local read");
   if(ar_valid && (ar_addr[6:0]!=0 || ar_addr[11:0]+16*(ar_len+1)>4096))
      $fatal(1,"physical read crosses page");
   if(pre_aw && (local_aw>=135168 || local_aw[3:0]!=0))
      $fatal(1,"bad local write");
 end
`endif
endmodule
