# Read back the routed joint design. Use from a fresh Vivado batch process.
set root [file normalize [file join [file dirname [info script]] ../..]]
set out [file join $root output hsa-impl quant_actram]
if {[current_design -quiet] eq ""} {
    open_checkpoint [file join $out hsa_quant_actram_routed.dcp]
}
set f [open [file join $out joint_check.rpt] w]
set failed {}
foreach group {data scale control} {
    switch $group {
        data {set names {act_data}}
        scale {set names {act_sdata}}
        control {set names {act_we act_row act_idx act_dup act_off act_swe act_srow act_sblk}}
    }
    set pins {}
    foreach name $names {
        set p [get_pins -quiet u_actram/$name*]
        if {![llength $p]} {error "Missing ACT pin $name"}
        set pins [concat $pins $p]
    }
    foreach delay {max min} {
        set paths [get_timing_paths -through $pins -delay_type $delay -max_paths 5]
        if {![llength $paths]} {error "Missing $group $delay paths"}
        report_timing -of_objects $paths -file [file join $out ${group}_${delay}.rpt]
        foreach p $paths {
            set start [get_property STARTPOINT_PIN $p]
            set end [get_property ENDPOINT_PIN $p]
            set slack [get_property SLACK $p]
            puts $f "$group $delay $slack $start -> $end"
            if {![string match u_quant/* $start] || ![string match u_actram/* $end] || $slack < 0} {
                lappend failed "$group $delay $p"
            }
        }
    }
}
foreach delay {max min} {
    set p [get_timing_paths -delay_type $delay -max_paths 1]
    if {![llength $p] || [get_property SLACK $p] < 0} {lappend failed "global $delay"}
}
# Identify the actual load types on any clock buffers inserted by placement.
foreach buf [get_cells -quiet -hierarchical -filter {REF_NAME == BUFGCE}] {
    set ns [get_nets -segments -of_objects [get_pins $buf/O]]
    set loads [get_pins -leaf -of_objects $ns -filter {DIRECTION == IN}]
    set counts [dict create]
    foreach pin $loads {
        dict incr counts [get_property REF_PIN_NAME $pin]
    }
    puts $f "$buf drives [llength $loads] loads: $counts"
}
close $f
if {[llength $failed]} {error "Check $out/joint_check.rpt: $failed"}
puts "JOINT_CHECK_COMPLETE"
