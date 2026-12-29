set root [file normalize [file dirname [info script]]]
cd $root
open_wave_database [file join $root stream.wdb]
open_wave_config [file join $root combine.wcfg]
foreach key {clk t q_fill dirty_mask wr_idle ddr0 ddr1 merge_hit merged0 merged1 deliver_hit to_mxu0 to_mxu1 flush draining pending_w write_acks verify_on} {
 if {[llength [get_objects /tb_stream/$key]] != 1} {error "Missing $key"}
}
puts "COMBINER_WAVE_OK"
if {[info exists ::env(KV_BATCH_CHECK)]} {
 close_sim
 exit
}
