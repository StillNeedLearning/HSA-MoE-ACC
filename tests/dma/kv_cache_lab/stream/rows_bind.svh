// Use the existing QST ROW encoding. SWW=1. Source: four logical
// 128-word TMEM ranges. Feed its registered read ports only on grant.
integer bundle,guard_test,row_id,issued_rows,scale_count,private_count;
integer scale_at[0:3],code_at[0:3],end_at[0:3],out_before[0:3],first_at[0:3];
initial begin
 if(!$value$plusargs("bundle=%d",bundle) || (bundle!=1 && bundle!=2 && bundle!=4) ||
    !$value$plusargs("guard_test=%d",guard_test) || guard_test<0 || guard_test>9 || SWW!=1)
     $fatal(1,"invalid QST row test");
 $display("BUNDLE rows=%0d flaw=%0d",bundle,guard_test);
end
wire send_direct,local_write;
wire [31:0] tagged_addr;
wire row_cmd_ok,row_ready,row_fault,row_reject;
wire row_issue=q_on && q_req;
wire fake_scale=row_issue && q_addr>=32'h8800 && q_addr<32'h8804;
wire inject_scale=fake_scale && row_id==2;
wire inject_code=row_issue && !fake_scale && row_id==1 && nq==32;
wire invalid_event=(inject_scale && guard_test==1) ||
     (inject_code && (guard_test==2 || guard_test==3 || guard_test==6)) ||
     (guard_test==4 && q_done) || (guard_test==5 && fake_scale) ||
     (guard_test==7 && q_start) || (guard_test==8 && q_done) || (guard_test==9 && inject_scale);
qst_rows capture(
 .clk(clk),.rst(rst),.authorized(!(inject_scale && guard_test==9)),
 .start(q_start),.done(q_done || (guard_test==5 && fake_scale)),
 .rows(guard_test==7 ? 3'd3 : bundle[2:0]),.slot(guard_test==6 && inject_code ? tok+8'd1 : tok),.merge(wc),
 .issue(row_issue),.we(q_we),.granted(grant),
 .word_addr((guard_test==1 && inject_scale) || (guard_test==2 && inject_code) ? q_addr^1 : q_addr),
 .be(guard_test==3 && inject_code ? 4'd0 : q_be),
 .wr_idle(wr_idle && !(guard_test==4 && q_done)),.packing_busy(packed_busy || (guard_test==8 && q_done)),
 .to_sw(send_direct),.to_private(local_write),.mapped_word(tagged_addr),
 .command_ok(row_cmd_ok),.ready_for_mm(row_ready),.rejected(row_reject),.fault(row_fault));
reg expected_fault=0;
always @(posedge clk)if(!rst)begin : watch_rows
 integer i,position;
 if(expected_fault)begin
    if(row_fault!==1 || row_ready || send_direct || local_write || b_req || row_cmd_ok)
       $fatal(1,"fault did not stay latched");
    $fatal(1,"EXPECTED_ROW_FAULT test=%0d partial=%0d readable=0",guard_test,scale_count);
 end
 if(row_reject || invalid_event)begin
    if(!invalid_event || !row_reject || row_ready || row_cmd_ok || local_write || send_direct || b_req)
       $fatal(1,"QST row rejection mismatch code=%0d q=%0d issue=%0d done=%0d id=%0d n=%0d addr=%h",guard_test,q_start,row_issue,q_done,row_id,nq,q_addr);
    expected_fault<=1;
 end else if(!expected_fault && q_on)begin
    if(grant)begin
      for(i=0;i<8;i=i+1)begin
        if(ren1[i])begin
          position=ra1[i];
          if(position<h*128 || position>=(h+bundle)*128 || (^ra1[i])===1'bx)$fatal(1,"row source");
          rd1[i]<=q_rows[4*t+position/128][32*(position%128)+:32];
        end
        if(ren2[i])$fatal(1,"SWW=1 needs only Q");
      end
    end
    if(q_want && !grant)blocksw<=blocksw+1;
    if(q_req)begin
      if(!grant || !q_want || !q_we || row_id>=4 || row_id<h || row_id>=h+bundle)
        $fatal(1,"illegal QST during batch");
      if(fake_scale)begin
         if(nscale || nq || !send_direct || local_write || q_addr!==32'h8800+row_id ||
            tagged_addr!==32768+256*row_id+slot || q_be!==15 ||
            q_data!==q_rows[4*t+row_id][4127:4096])$fatal(1,"scale word or placement");
         nscale<=1;scale_count<=scale_count+1;
         scale_at[row_id]<=tick-start_tick;
      end else begin
         if(!nscale || nq>=128)$fatal(1,"code before scale or row overflow");
         if(direct)begin
           if(!send_direct || local_write || tagged_addr!==(row_id*32768+slot+256*nq)/4 ||
              q_be!==(4'b1<<slot[1:0]) ||
              q_data[8*(slot%4)+:8]!==src[32*t+row_id*8+nq/16][8*(nq%16)+:8])$fatal(1,"direct column");
         end else begin
           if(send_direct || !local_write || q_addr!==(262144+row_id*128+nq)/4 || q_be!==15 ||
              q_data!==src[t*32+row_id*8+nq/16][8*(nq%16)+:32])$fatal(1,"private data");
           packing[32*q_addr[1:0]+:32]<=q_data;
           private_count<=private_count+1;
         end
         if(nq==0)first_at[row_id]<=tick-start_tick;
         if(nq==(direct?127:124))begin
            code_at[row_id]<=tick-start_tick;
            out_before[row_id]<=!wr_idle;
            row_id<=row_id+1;nq<=0;nscale<=0;
         end else nq<=nq+(direct?1:4);
      end
    end
 end
end
