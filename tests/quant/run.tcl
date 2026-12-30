set signals {}
foreach name {clk scenario rst start rdy done gnt t_ren t_raddr t_rdata t_ren2 t_ren3 act_we act_row act_idx act_data act_dup act_off asc_we asc_row asc_blk asc_data a_want a_req a_we a_addr a_be a_wdata wr_idle} {
    lappend signals /tb_quant/$name
}
if {[llength [get_objects -quiet /tb_quant/held]]} {
    foreach name {held step err peak_valid fifo_full} {
        lappend signals /tb_quant/$name
    }
}
foreach name {reading sw_rdy store pending delay_cycles seed allow_read allow_sw t_raddr2 t_raddr3 t_rdata2 t_rdata3} {
    lappend signals /tb_quant/$name
}
if {[llength [get_objects -quiet /tb_quant/ram/we]] || [llength [get_objects -quiet /tb_quant/joint/act_we]]} {
    foreach name {we_i we_h commit_col0 ren r_grp r_blk r_use first8 scale0 r_data r_scale} {
        lappend signals /tb_quant/$name
    }
}
log_wave [get_objects $signals]
open_vcd wave.vcd
log_vcd [get_objects $signals]
run all
close_vcd
quit
