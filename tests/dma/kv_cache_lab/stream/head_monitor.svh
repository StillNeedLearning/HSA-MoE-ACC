// Physical per-head placements. The separate observer verifies that the
// owner keeps updated V private until both the read and drain are complete.
integer cpu_commit=-1,core_end=-1,final_reply=-1,armed=-1;
integer active_head=0;
generate if(END_MODE==6)begin: check_private
 always @(posedge clk)if(!rst)begin
   if(endpoint.engine.combine.window.commit)begin
     if(e_r!=8192 || e_o!=8192 || e_c!=516 || e_idle || !e_dirty || cpu_commit!=-1)
       $fatal(1,"host mapping early release");
     cpu_commit<=cyc-t0;
   end
   if(verify_on && !audit_addr)cpu_commit<=-1;
 end
end endgenerate
always @(posedge clk)if(!rst && !damage)begin
  if(q_start)begin
    if(active_head!=qh)$fatal(1,"unexpected owner");
    active_head<=active_head+1;
    $display("HCMD t=%0d h=%0d at=%0d stride=%0d",t,qh,cyc-t0,q_cmd.w7);
  end
  if(arm_chain)begin
    if(!e_visible || (END_MODE==6 && (!e_dirty || e_idle)))$fatal(1,"missing local visibility");
    armed<=cyc-t0;
  end
  if(e_ov && ordy && e_o==8191)core_end<=cyc-t0;
  if(e_b && bvo && bok)final_reply<=cyc-t0;
  if(verify_on && !audit_addr)begin
    if(active_head!=4 || armed<=0 || core_end<=armed || final_reply<=0 ||
       (END_MODE==6 && e_idle!==(cpu_commit!=-1)))$fatal(1,"host mapping missing evidence");
    $display("HEADS t=%0d arm=%0d last_out=%0d reply=%0d commit=%0d end_tick=%0d pub=%0d",
             t,armed,core_end,final_reply,cpu_commit,cyc-t0,e_idle);
    active_head<=0;armed<=-1;core_end<=-1;final_reply<=-1;
  end
end
