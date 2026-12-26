# vivado -mode batch -source rtl/mxu/ip/check_mxu_ip.tcl -tclargs <clean-dir> [ip|rtl]
set src [file dirname [file normalize [info script]]]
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
    source [file join $src create_mxu_ip.tcl]
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [get_filesets sources_1]
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [get_filesets sim_1]
}
add_files -norecurse [file join $src hsa_mxu_mul_wrapper.sv]
add_files -fileset sim_1 -norecurse [file join $src tb_hsa_mxu_mul.sv]
set_property top hsa_mxu_mul_wrapper [get_filesets sources_1]
set_property top tb_hsa_mxu_mul [get_filesets sim_1]
set_property xsim.simulate.runtime all [get_filesets sim_1]
launch_simulation -mode behavioral
close_sim
set fd [open [file join $dest mul8.sim sim_1 behav xsim simulate.log] r]
set result [read $fd]
close $fd
set token "PASS MXU_MUL_[string toupper $mode] signed_pairs=65536 held=1792"
if {[string first $token $result] < 0} {error "No arithmetic PASS marker: $token"}
puts "Verified: $token"
close_project
