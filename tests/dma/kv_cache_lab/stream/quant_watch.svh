// Same source as in the out-of-context timing experiment. Check every
// pre-grant write and compare the data accepted at the ROW consumer.
integer t_hold=0;
initial if(!$value$plusargs("t_hold=%d",t_hold) || (t_hold!=0 && t_hold!=1))$fatal(1,"TMEM pause");
wire source_grant;
wire t_ok=!t_hold || !q_active || ((cyc-since)%7!=3 && (cyc-since)%11!=5);
quant_link #(.BUFFERED(`ROW_BUF),.PIPE(`PIPE_LINK)) ingress(
 .clk(clk),.rst(rst),.start(q_start && q_can_start),.cmd(q_cmd),.rdy(q_ready),.done(q_done),
 .tmem_allow(t_ok),.allow_read(source_grant),.t_ren(q_ren),.t_raddr(q_ra),.t_rdata(q_rd),
 .t_ren2(q_ren2),.t_raddr2(q_ra2),.t_rdata2(q_rd2),.t_rdata3(32'd0),
 .grant(q_gnt),.drained(q_idle),.want(q_want),.req(q_req),.we(q_we),
 .word_addr(q_addr),.bytes(q_data),.be(q_be));
reg [176:0] originals[0:515];
wire [176:0] front_word={ingress.q_we,ingress.q_addr,ingress.q_data,ingress.q_be};
wire [176:0] rear_word={q_we,q_addr,q_data,q_be};
integer puts,gets,highwater,throttle,stopped,external,lead_empty,first_in,last_in;
reg blocked;
reg [176:0] held_row;
always @(posedge clk)begin
 if(rst || q_start)begin
    if(q_start && (q_req || ingress.q_req || q_want || ingress.q_want))$fatal(1,"new QST with pending word");
    puts=0;gets=0;highwater=0;throttle=0;stopped=0;external=0;
    lead_empty=0;first_in=-1;last_in=-1;blocked=0;
 end else if(q_active)begin
    if(ingress.q_req !== (ingress.q_want && source_grant))$fatal(1,"TMEM source handshake");
    if(`PIPE_LINK && q_req!==(q_want && q_gnt))$fatal(1,"ROW sink handshake");
    if(blocked && (!q_want || held_row!==rear_word))$fatal(1,"unstable slice");
    blocked=`PIPE_LINK && q_want && !q_gnt;held_row=rear_word;
    if(!t_ok)external=external+1;
    if(ingress.q_want && !source_grant)throttle=throttle+1;
    if(q_want && !q_gnt)stopped=stopped+1;
    if(ingress.q_req)begin
      if(puts>=516 || !ingress.q_we || !source_grant)$fatal(1,"extra input");
      if(!puts)first_in=cyc-t0;
      last_in=cyc-t0;
      originals[puts]=front_word;puts=puts+1;
    end
    if(q_req)begin
      if(gets>=puts || originals[gets]!==rear_word)$fatal(1,"reordered quantization output");
      gets=gets+1;
    end
    if(puts-gets>highwater)highwater=puts-gets;
    if(puts-gets>2*`PIPE_LINK)$fatal(1,"storage overflow");
    if(puts==(wc ? 9 : q_per)*nrow && gets<puts)lead_empty=lead_empty+1;
 end
end
task cut_report;
 begin
      if(gets!=(wc ? 9 : q_per)*nrow || puts!=gets || q_want || !q_idle)$fatal(1,"partial QST accepted received=%0d sent=%0d want=%0d idle=%0d",puts,gets,q_want,q_idle);
      $display("CUT t=%0d head=%0d cut=%0d pause=%0d input_words=%0d output_words=%0d high=%0d source_wait=%0d sink_wait=%0d tmem_stop=%0d tail=%0d entered=%0d ended=%0d",
              t,qh,`PIPE_LINK,t_hold,puts,gets,highwater,throttle,stopped,external,lead_empty,first_in,last_in);
 end
endtask
