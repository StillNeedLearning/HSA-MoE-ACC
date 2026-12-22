set signals {}
foreach name {clk scenario rst we w_row w_idx w_data w_dup w_off swe s_row s_blk s_data we_i we_h commit_col0 ren r_use r_grp r_blk r_hi r_blk2 first8 scale0 r_data r_scale checks} {
    lappend signals /tb_actram/$name
}
if {[llength [get_objects -quiet /tb_actram/commit_scale0]]} {
    foreach name {commit_scale0 commit_scale1 last8 scale1} {
        lappend signals /tb_actram/$name
    }
}
log_wave [get_objects $signals]
open_vcd actram.vcd
log_vcd [get_objects $signals]
run all
close_vcd
quit
