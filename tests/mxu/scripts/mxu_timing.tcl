# vivado -mode batch -source tests/mxu/scripts/mxu_timing.tcl -tclargs <run_dir> ...
# Retain every delay in the checkpoint. Split I/O from internal register paths.
foreach dir $argv {
    set dir [file normalize $dir]
    open_checkpoint [file join $dir routed.dcp]
    set regs [all_registers -clock [get_clocks core_clk]]
    if {![llength $regs]} {error "no core clocked registers"}
    set out [open [file join $dir path_groups.csv] w]
    puts $out "type,group,slack_ns,source,destination"
    foreach typ {max min} {
        foreach name {internal in_to_reg reg_to_out} {
            switch $name {
                internal {set a $regs; set b $regs}
                in_to_reg {set a [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk_f}]; set b $regs}
                reg_to_out {set a $regs; set b [all_outputs]}
            }
            set p [get_timing_paths -quiet -from $a -to $b -delay_type $typ -max_paths 1]
            if {[llength $p]} {
                set line "$typ,$name,[get_property SLACK $p],[get_property STARTPOINT_PIN $p],[get_property ENDPOINT_PIN $p]"
                puts $out $line
                puts "MXU_GROUP $dir $line"
            } else {
                error "missing path group $name"
            }
        }
    }
    close $out
    # BUFGs inserted by the placer may drive high fanout enables.
    set fp [open [file join $dir global_buffers.txt] w]
    foreach buf [get_cells -quiet -hier -filter {REF_NAME =~ BUFG*}] {
        set loads [get_pins -quiet -leaf -of_objects [get_nets -segments -of_objects [get_pins $buf/O]] -filter {DIRECTION == IN}]
        set roles [lsort -unique [get_property REF_PIN_NAME $loads]]
        puts $fp "$buf loads=[llength $loads] pins=$roles"
    }
    close $fp
    # Recover diagnostics from a routed checkpoint if a previous batch stopped early.
    foreach {name action} {
        route_timing.rpt {report_timing_summary -report_unconstrained -max_paths 10}
        route_drc.rpt {report_drc}
        power_vectorless.rpt {report_power}
        fanout.rpt {report_high_fanout_nets}
    } {
        set target [file join $dir $name]
        if {![file exists $target]} { {*}$action -file $target }
    }
    foreach f {112 150 200} {
        set target [file join $dir stress_${f}.rpt]
        if {![file exists $target]} {
            create_clock -period [expr {1000.0/$f}] -name core_clk [get_ports clk]
            report_timing_summary -max_paths 2 -file $target
        }
    }
    close_design
}
