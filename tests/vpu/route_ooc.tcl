# Run in a separate directory with the path to a completed OOC synthesis checkpoint.
open_checkpoint [lindex $argv 0]
opt_design
place_design
route_design
report_route_status -file route_status.rpt
report_utilization -file routed_utilization.rpt
report_timing_summary -delay_type min_max -file routed_timing.rpt
write_checkpoint -force routed.dcp
