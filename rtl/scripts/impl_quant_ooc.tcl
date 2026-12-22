# Implement the synthesized module checkpoints, keeping the original OOC clock.
# Run from output/hsa-impl, e.g. vivado -mode batch -source ../../rtl/scripts/impl_quant_ooc.tcl
# Optional -tclargs actram, quant or quant_actram. No I/O constraints or bitstream.
set root [file normalize [file join [file dirname [info script]] ../..]]
set_param general.maxThreads 4
proc implement_unit {root unit} {
    set top hsa_$unit
    set src [file join $root output hsa-synth $unit $top.dcp]
    set out [file join $root output hsa-impl $unit]
    file mkdir $out
    open_checkpoint $src
    set clk [get_clocks -quiet core_clk]
    if {[llength $clk] != 1 || [get_property PERIOD $clk] != 10.0} {
        error "Expected the 10 ns core_clk from quant_ooc.xdc"
    }
    puts "IMPL_START $top [get_property PART [current_design]] [version -short]"
    opt_design
    place_design
    write_checkpoint -force [file join $out ${top}_placed.dcp]
    report_timing_summary -delay_type min_max -max_paths 3 -file [file join $out placed_timing.rpt]
    route_design
    write_checkpoint -force [file join $out ${top}_routed.dcp]
    report_route_status -file [file join $out route_status.rpt]
    report_timing_summary -delay_type min_max -max_paths 5 -report_unconstrained -file [file join $out timing.rpt]
    check_timing -verbose -file [file join $out check_timing.rpt]
    report_utilization -file [file join $out utilization.rpt]
    report_utilization -hierarchical -file [file join $out hierarchy.rpt]
    report_drc -file [file join $out drc.rpt]
    if {$unit eq "quant_actram"} {
        source [file join $root rtl scripts check_quant_joint.tcl]
    }
    set f [open [file join $out locations.tsv] w]
    puts $f "cell\tref\tloc\tbel"
    foreach c [get_cells -hierarchical -filter {REF_NAME =~ RAMB* || REF_NAME == DSP48E2 || NAME =~ *saved_data_reg* || NAME =~ *held_reg*}] {
        puts $f "$c\t[get_property REF_NAME $c]\t[get_property LOC $c]\t[get_property BEL $c]"
    }
    close $f
    puts "IMPL_COMPLETE $top"
}
if {![llength $argv]} {set argv {actram quant}}
set failed {}
foreach unit $argv {
    if {$unit ni {actram quant quant_actram}} {error "Expected actram, quant or quant_actram"}
    if {[catch {implement_unit $root $unit} reason]} {
        puts stderr "IMPL_FAILED $unit: $reason"
        lappend failed $unit
    }
    if {[current_design -quiet] ne ""} {close_design}
}
if {[llength $failed]} {error "Implementation failed for $failed"}
