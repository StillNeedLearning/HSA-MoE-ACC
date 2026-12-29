# Launch via open_waves.cmd. KV_BATCH_CHECK also tests that the database reopens.
set root [file normalize [file dirname [info script]]]
cd $root
set wdb [file join $root kv_demo kv_demo.sim sim_1 behav xsim bench_behav.wdb]
set wcfg [file join $root kv_demo kv_waves.wcfg]
open_wave_database $wdb
open_wave_config $wcfg
foreach key {clk variant read_on accumulate elapsed old_word result_word done audit_addr checked_word} {
  if {[llength [get_objects /bench/$key]] != 1} {error "Missing signal $key"}
}
puts "KV_WAVE_OK"
if {[info exists ::env(KV_BATCH_CHECK)]} {
  close_sim
  exit
}
