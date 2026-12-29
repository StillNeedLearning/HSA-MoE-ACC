# Compact waveform of two actual QST/MXU iterations.
open_vcd combine.vcd
foreach key {clk t slot q_active q_done q_private_idle q_fill filled dirty dirty_mask wr_idle read_on ddr0 ddr1 merge_hit merged0 merged1 deliver_hit to_mxu0 to_mxu1 flush draining wcmask pending_w write_acks verify_on} {
 set sig [get_objects /tb_stream/$key]
 if {[llength $sig] != 1} {error "Missing signal $key"}
 log_wave $sig
 log_vcd $sig
}
run all
close_vcd
quit
