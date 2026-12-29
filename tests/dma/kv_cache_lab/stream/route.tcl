# Standalone only. Use the same clock and port delays as the FIFO experiments.
set_param general.maxThreads 3
set part xc7a35tcpg236-1
if {[info exists ::env(KV_PART)] && $::env(KV_PART) ne ""} {set part $::env(KV_PART)}
if {[llength [get_parts -quiet $part]] != 1} {error "Part unavailable: $part"}
puts "ZCU102 parts installed: [get_parts -quiet xczu9eg*]"
source settings.tcl
foreach config $configs {
 lassign $config name top params
 create_project -in_memory -part $part
 read_verilog -sv $sources
 read_xdc stream.xdc
 if {[llength $params]} {
   synth_design -top $top -part $part -mode out_of_context -generic $params
 } else {
   synth_design -top $top -part $part -mode out_of_context
 }
 opt_design
 place_design
 route_design
 report_utilization -file ${name}_util.rpt
 report_timing_summary -file ${name}_timing.rpt
 report_route_status -file ${name}_route.rpt
 set wns [get_property SLACK [get_timing_paths -max_paths 1 -delay_type max]]
 set whs [get_property SLACK [get_timing_paths -max_paths 1 -delay_type min]]
 puts "ROUTED $part $name WNS=$wns WHS=$whs"
 close_project
}
exit
