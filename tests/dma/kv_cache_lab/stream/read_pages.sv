// Ordered, single-ID bridge. One request describes 16 x 16 bytes.
// The upstream address comes from an elastic register. It is 128-byte
// aligned. A row starting at 4KiB-128 converts to two 8-beat requests.
// Do not use this for variable lengths, out-of-order returns or writes.
// Metadata is retired on accepted R beats only. After fault the parent
// must quarantine outstanding traffic and reset before a new binding.
module read_pages(
 input wire clk,rst,input wire s_valid,output wire s_ready,input wire [31:0] s_addr,
 output wire ar_valid,input wire ar_ready,output wire [31:0] ar_addr,output wire [7:0] ar_len,
 input wire iv,output wire ir,input wire last,input wire [1:0] read_resp,
 output wire ov,input wire ordy,output wire logical_last,output wire [1:0] logical_resp,
 output wire idle,output reg fault
);
 reg second,held;
 reg [19:0] next_page;
 reg [3:0] pending;
 reg [2:0] head,tail;
 reg [3:0] beat;
 reg [1:0] metadata[0:7]; // bit 1 = eight beats, bit 0 = closes the row
 wire split=(&s_addr[11:7]);
 wire invalid_request=|s_addr[6:0] || (split && &s_addr[31:12]);
 wire capacity=pending<8;
 wire reject=!second && s_valid && invalid_request;
 // Keep a pending second half or an already asserted VALID stable. Do
 // not accept a fresh address after detecting a fault.
 assign ar_valid=capacity && (second || ((!fault || held) && s_valid && !invalid_request));
 assign s_ready=capacity && !second && ar_ready && (!fault || held) && (!s_valid || !invalid_request);
 assign ar_addr=second ? {next_page,12'd0} : s_addr;
 assign ar_len=(second || split) ? 8'd7 : 8'd15;
 wire post=ar_valid && ar_ready;
 wire [1:0] front=metadata[head];
 wire boundary=beat==(front[1] ? 4'd7 : 4'd15);
 assign ov=iv && pending!=0;
 assign ir=ordy && pending!=0;
 assign logical_last=pending!=0 && boundary && front[0];
 assign logical_resp=(pending!=0 && last!=boundary) ? 2'b10 : read_resp;
 wire take=iv && ir;
 wire retire=take && boundary;
 assign idle=!second && !s_valid && pending==0 && !fault;
 always @(posedge clk)begin
    if(rst)begin
       second<=0;held<=0;next_page<=0;pending<=0;head<=0;tail<=0;beat<=0;fault<=0;
    end else begin
       held<=ar_valid && !ar_ready;
       if(reject || (iv && pending==0) || (take && logical_resp!=0))fault<=1;
       if(post)begin
          metadata[tail]<={second || split,second || !split};
          tail<=tail+1'b1;
          second<=!second && split;
          if(!second && split)next_page<=s_addr[31:12]+1'b1;
       end
       if(take)begin
          if(retire)begin head<=head+1'b1;beat<=0;end
          else beat<=beat+1'b1;
       end
       case({post,retire})
         2'b10:pending<=pending+1'b1;
         2'b01:pending<=pending-1'b1;
         default:pending<=pending;
       endcase
    end
 end
endmodule

// Matching per-head map at 128-byte granularity (same host byte order).
// The high address bound protects the entire four-head allocation.
module head_map128(
 input wire clk,rst,bind_region,input wire [31:0] base,output wire bad_base,
 input wire [31:0] offset_r,offset_w,output wire [31:0] phys_r,phys_w
);
 assign bad_base=base[6:0]!=0 || base>32'hfffbe000;
 reg [24:0] first[0:3];
 always @(posedge clk)begin
    for(integer h=0;h<4;h=h+1)begin
       if(rst)first[h]<=0;
       else if(bind_region && !bad_base)first[h]<=base[31:7]+25'd264+528*h;
    end
 end
 wire scale=offset_w[17];
 wire [1:0] h=scale ? offset_w[11:10] : offset_w[16:15];
 wire [8:0] offset=scale ? {6'b100000,offset_w[9:7]} : {1'b0,offset_w[14:7]};
 assign phys_r={first[offset_r[16:15]]+{17'b0,offset_r[14:7]},offset_r[6:0]};
 assign phys_w={first[h]+{16'b0,offset},offset_w[6:0]};
endmodule
