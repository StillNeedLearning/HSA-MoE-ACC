# Source after create_project. mxu_ip_dir is a new generated-files directory.
if {![info exists mxu_ip_dir]} {
    set mxu_ip_dir [file normalize [file join [pwd] mxu_ip]]
}
set mxu_ip_dir [file normalize $mxu_ip_dir]
file mkdir $mxu_ip_dir
set mxu_ip_name hsa_mxu_mult8_ip
set mxu_ip_vlnv xilinx.com:ip:mult_gen:12.0
if {![llength [get_ipdefs -quiet $mxu_ip_vlnv]]} {
    error "Vivado IP catalog missing $mxu_ip_vlnv"
}
if {[file exists [file join $mxu_ip_dir $mxu_ip_name]] || [llength [get_ips -quiet $mxu_ip_name]]} {
    error "IP already exists. Use a fresh output directory or import the known XCI."
}
create_ip -vlnv $mxu_ip_vlnv -module_name $mxu_ip_name -dir $mxu_ip_dir
set mxu_ip [get_ips $mxu_ip_name]
set_property -dict [list \
    CONFIG.PortAType Signed CONFIG.PortAWidth 8 \
    CONFIG.PortBType Signed CONFIG.PortBWidth 8 \
    CONFIG.Multiplier_Construction Use_Mults \
    CONFIG.Use_Custom_Output_Width false \
    CONFIG.PipeStages 1 CONFIG.ClockEnable true] $mxu_ip
foreach {param expected} {
    PortAType Signed PortBType Signed PortAWidth 8 PortBWidth 8
    OutputWidthHigh 15 OutputWidthLow 0 PipeStages 1 ClockEnable true
    Multiplier_Construction Use_Mults
} {
    set actual [get_property CONFIG.$param $mxu_ip]
    if {![string equal -nocase $actual $expected]} {
        error "Configuration mismatch: $param=$actual, expected $expected"
    }
}
# Synthesize the real IP together with its caller in an OOC run, without a stub.
set mxu_xci [get_files -all "*$mxu_ip_name.xci"]
set_property generate_synth_checkpoint false $mxu_xci
generate_target all $mxu_ip
set manifest [open [file join $mxu_ip_dir hsa_mxu_mult8_ip.properties] w]
puts $manifest "tool=[version -short] part=[get_property PART [current_project]] ip=[get_property IPDEF $mxu_ip]"
foreach param [lsort [list_property $mxu_ip CONFIG.*]] {
    puts $manifest "$param=[get_property $param $mxu_ip]"
}
close $manifest
puts "MXU_IP_READY [version -short] [get_property PART [current_project]] [get_property IPDEF $mxu_ip] signed8x8 P=16 CE=1 latency=1"
