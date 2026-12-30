# Primitive-only resource comparison. No Fmax or board throughput inference.
set src [file dirname [file normalize [info script]]]
if {$argc != 2} {error "Expected a fresh output folder and ip|rtl"}
set dest [file normalize [lindex $argv 0]]
set mode [lindex $argv 1]
if {$mode ni {ip rtl} || [file exists $dest]} {error "Use new output directory and ip|rtl"}
file mkdir $dest
cd $dest
create_project -in_memory -part xczu9eg-ffvb1156-2-e
set_property target_language Verilog [current_project]
set_param general.maxThreads 2
if {$mode eq "ip"} {
    set mxu_ip_dir [file join $dest ips]
    source [file join $src create_mxu_ip.tcl]
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [current_fileset]
    read_verilog -sv [file join $src hsa_mxu_mul_wrapper.sv]
} else {
    read_verilog -sv [file join $src hsa_mxu_mul_wrapper.sv]
}
synth_design -top hsa_mxu_mul_wrapper -mode out_of_context -part xczu9eg-ffvb1156-2-e
if {[llength [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]]} {error "Found black boxes"}
report_utilization -file [file join $dest utilization.rpt]
puts "MXU_MUL_OOC $mode DSP48E2=[llength [get_cells -quiet -hier -filter {REF_NAME == DSP48E2}]]"
close_project
