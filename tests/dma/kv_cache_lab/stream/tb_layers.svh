// Interleave five logical V layers in natural decode order. Different xor
// tags disambiguate layers even where all five use the very same slot.
// The two backing arrays represent distinct regions of the DDR model.
reg [127:0] ddr_back[0:40959],ref_back[0:40959],source_back[0:16415];
reg [15:0] mask_back[0:4];
reg [7:0] last_back[0:4];
integer current=0,switches=0;
reg [4:0] pending_layers=0;
always @(posedge clk) if(!rst)begin
  if((dut.capturing || draining || ro_valid || fault) && select_ready)$fatal(1,"unsafe layer select");
  if(all_idle && (dirty || draining || dut.capturing || fault))$fatal(1,"unsafe external idle");
  if((aw_valid || w_valid || ri_valid || ro_valid) && active_id!==current[2:0])
        $fatal(1,"layer changed during access");
end
task check_layer;
begin
  if(active_id!==current[2:0] || dirty_mask!==expected_mask ||
     all_idle!==(pending_layers==0) || dirty!==pending_layers[current])
      $fatal(1,"layer metadata current=%0d active=%0d expected=%h seen=%h pending=%b",
        current,active_id,expected_mask,dirty_mask,pending_layers);
end endtask
task select_layer(input integer dest);
begin
 if(current!=dest)begin
   for(integer r=0;r<8192;r=r+1)begin
     ddr_back[current*8192+r]=mem[r];ref_back[current*8192+r]=oracle[r];
   end
   mask_back[current]=expected_mask;last_back[current]=expected_slot;
   select_id=dest;select_valid=1;
   @(posedge clk);if(!select_ready)$fatal(1,"layer select denied");
   @(negedge clk);select_valid=0;switches=switches+1;
   current=dest;expected_mask=mask_back[dest];expected_slot=last_back[dest];
   for(integer r=0;r<8192;r=r+1)begin
     mem[r]=ddr_back[current*8192+r];oracle[r]=ref_back[current*8192+r];
   end
 end
 check_layer;
end endtask
task finish_layer;
begin
 if(dirty)begin
    drain(-1);pending_layers[current]=0;check_layer;
 end
end endtask
initial begin
  $readmemh("incoming.hex",source_back);
  if((^source_back[16415])===1'bx)$fatal(1,"missing input");
  initialize;
  for(integer id=0;id<5;id=id+1)begin
    mask_back[id]=0;last_back[id]=0;
    for(integer r=0;r<8192;r=r+1)begin
      ddr_back[id*8192+r]=mem[r]^{16{8'(id*37)}};
      ref_back[id*8192+r]=ddr_back[id*8192+r];
    end
  end
  select_id=6;select_valid=1;
  @(negedge clk);
  if(select_ready || active_id!==0 || !all_idle)$fatal(1,"out-of-range select");
  select_valid=0;
  for(integer t=241;t<=273;t=t+1)begin
    for(integer id=0;id<5;id=id+1)begin
      select_layer(id);
      for(integer j=0;j<32;j=j+1)src[32*t+j]=source_back[32*t+j]^{16{8'(id*37)}};
      capture(t);pending_layers[id]=1;
      check_layer;scan;
      if(boundary || (t==258 && id==2)) finish_layer;
    end
  end
  // One user fence drains all outstanding layers, in a different order.
  for(integer i=0;i<5;i=i+1)begin
    select_layer((i*3+1)%5);finish_layer;scan;
    if(all_idle!==(i==4)) $fatal(1,"global idle before last layer");
  end
  if(!all_idle || total!=165 || forwarded!=165*512 || reads!=170*8192 || !stale)
    $fatal(1,"interleaved coverage");
  $display("LAYERS group=%0d banks=%0d tokens=33 layers=5 fills=%0d switches=%0d drains=%0d reads=%0d stale=%0d all_idle=%0d",GROUP,BANKS,total,switches,drains,reads,stale,all_idle);
  $display("ALL PASS");$finish;
end
