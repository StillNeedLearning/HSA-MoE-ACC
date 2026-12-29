# Standalone structural comparison. No board pinout, no bitstream.
set_param general.maxThreads 3
set part xc7a35tcpg236-1
if {[info exists ::env(KV_PART)] && $::env(KV_PART) ne ""} {set part $::env(KV_PART)}
if {[llength [get_parts -quiet $part]] != 1} {error "Part unavailable: $part"}
puts "ZCU102 family in this installation: [get_parts -quiet xczu9eg*]"
foreach mode {direct grouped fifo4k} {
 create_project -in_memory -part $part
 read_verilog -sv [list vpath.sv fifo4k.sv]
 read_xdc timing.xdc
 if {$mode eq "fifo4k"} {
   synth_design -top fifo4k -part $part -mode out_of_context
 } else {
   set grouped [expr {$mode eq "grouped" ? 1 : 0}]
   synth_design -top vpath -part $part -mode out_of_context -generic GROUPED=$grouped
 }
 opt_design
 place_design
 route_design
 report_utilization -file ${mode}_util.rpt
 report_timing_summary -file ${mode}_timing.rpt
 report_route_status -file ${mode}_route.rpt
 puts "ROUTED $part $mode"
 close_project
}
exit
