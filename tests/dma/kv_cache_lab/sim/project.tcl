# Run inside a private ASCII build directory. All files are already local.
set root [file normalize [file dirname [info script]]]
cd $root
set preferred [get_parts -quiet xczu9eg-ffvb1156-2-e]
if {[llength $preferred] == 0} {set preferred [get_parts -quiet xczu9eg*]}
if {[llength $preferred] == 0} {set preferred [get_parts -quiet xc7a35tcpg236-1]}
if {[llength $preferred] == 0} {set preferred [get_parts -quiet *]}
if {[llength $preferred] == 0} {error "No installed part for the simulation project"}
set part [lindex $preferred 0]
puts "KV_PART=$part (behavioral simulation only)"
create_project kv_demo ./kv_demo -part $part
set_property simulator_language Mixed [current_project]
set_property target_language Verilog [current_project]
set_property source_mgmt_mode None [current_project]
set files {otpu_pkg.sv otpu_fp.sv otpu_fpipe.sv otpu_tech_ram.sv otpu_tech_dsp.sv otpu_axi_rs.sv otpu_tmem.sv otpu_actram.sv otpu_mxu.sv vpath.sv fifo4k.sv bench.sv}
add_files -fileset sim_1 -norecurse $files
set data {incoming.hex gold.hex act.hex pause.hex}
add_files -fileset sim_1 -norecurse $data
foreach name $data {
 set_property file_type {Memory Initialization Files} [get_files -of_objects [get_filesets sim_1] $name]
}
set fs [get_filesets sim_1]
set_property top bench $fs
# Pre-select the small signal list. Avoid tracing large reference arrays.
file copy kv_waves.wcfg [file join $root kv_demo kv_waves.wcfg]
add_files -fileset sim_1 -norecurse [file join $root kv_demo kv_waves.wcfg]
set_property xsim.simulate.runtime all $fs
set_property xsim.elaborate.debug_level typical $fs
launch_simulation -simset sim_1 -mode behavioral
close_sim
close_project
puts "KV_PROJECT_OK"
exit
