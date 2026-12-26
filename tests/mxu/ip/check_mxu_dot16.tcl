# vivado -mode batch -source tests/mxu/ip/check_mxu_dot16.tcl -tclargs <clean-dir> [ip|rtl]
set src [file dirname [file normalize [info script]]]
set design [file normalize [file join $src ../../../rtl/mxu]]
if {$argc < 1 || $argc > 2} {error "Expected a fresh project path and optional ip|rtl"}
set dest [file normalize [lindex $argv 0]]
set mode [expr {$argc > 1 ? [lindex $argv 1] : "ip"}]
if {$mode ni {ip rtl}} {error "Use ip or rtl"}
if {[file exists $dest]} {error "Refusing to overwrite $dest"}
create_project mul8 $dest -part xczu9eg-ffvb1156-2-e
set_property target_language Verilog [current_project]
set_property simulator_language Mixed [current_project]
if {$mode eq "ip"} {
    set mxu_ip_dir [file join $dest ips]
    source [file join $design ip create_mxu_ip.tcl]
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [get_filesets sources_1]
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [get_filesets sim_1]
}
add_files -norecurse [file join $design ip hsa_mxu_mul_wrapper.sv]
add_files -norecurse [file join $design hsa_mxu_dot16.sv]
add_files -fileset sim_1 -norecurse [file join $src tb_hsa_mxu_dot16.sv]
set_property top hsa_mxu_dot16 [get_filesets sources_1]
set_property top tb_hsa_mxu_dot16 [get_filesets sim_1]
set_property xsim.simulate.runtime all [get_filesets sim_1]
launch_simulation -mode behavioral
close_sim
set fd [open [file join $dest mul8.sim sim_1 behav xsim simulate.log] r]
set result [read $fd]
close $fd
set token "PASS MXU_DOT_[string toupper $mode] groups=2048 blocks=256"
if {[string first $token $result] < 0} {error "No arithmetic PASS marker: $token"}
puts "Verified: $token"
close_project
