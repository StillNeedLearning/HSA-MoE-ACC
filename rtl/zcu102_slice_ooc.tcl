# Step 8.3a only: no hardware manager, PS, bitstream or place/route.
set mode [lindex $argv 0]
set top [lindex $argv 1]
# Process-local workaround for intermittent source-open failures in this old Windows tool.
rename ::source ::ooc_original_source
proc ::source {args} {
    set f [lindex $args end]
    if {![file exists $f] && [file pathtype $f] eq "relative"} {
        set candidate [file join [file dirname [info script]] $f]
        if {[file exists $candidate]} {set f $candidate}
    }
    if {[file exists $f]} {set f [file normalize $f]}
    set args [lreplace $args end end $f]
    for {set n 0} {$n < 3} {incr n} {
        set code [catch {uplevel 1 [list ::ooc_original_source {*}$args]} value options]
        if {!$code} {return $value}
        if {![string match {couldn't read file*} $value] || [string first "\"$f\"" $value] < 0} {
            return -options $options $value
        }
        puts "OOC source-open retry $f: $value"
        after 30
    }
    return -options $options $value
}
set fh [open result.tsv w]
proc emit {key value} {
    global fh
    binary scan [encoding convertto utf-8 $value] H* hex
    puts $fh "$key\t$hex"
    flush $fh
}
set rc [catch {
    source [file join [pwd] config.tcl]
    emit version [version]
    if {[version -short] ne "2018.3"} {error "This adapter is pinned to Vivado 2018.3"}
    set_param general.maxThreads 2
    create_project -in_memory -part xczu9eg-ffvb1156-2-e
    set_property verilog_define {SYNTHESIS OTPU_FPGA_INIT} [current_fileset]
    foreach f $files {read_verilog -sv [file join $rtl $f]}
    if {$mode eq "quant"} {
        # Reproduce the formerly failing generate loop with the adapted RAM dependency.
        synth_design -rtl -top otpu_quant -part xczu9eg-ffvb1156-2-e
    } elseif {$mode eq "slice"} {
        synth_design -rtl -top $top -part xczu9eg-ffvb1156-2-e -generic $generics
    } elseif {$mode eq "synth"} {
        set clock_file [open core_clock.xdc w]
        puts $clock_file {create_clock -name core_clk -period 10.000 [get_ports clk]}
        close $clock_file
        read_xdc core_clock.xdc
        synth_design -mode out_of_context -top $top -part xczu9eg-ffvb1156-2-e -generic $generics
        report_utilization -file utilization.txt
        report_utilization -hierarchical -file utilization_hierarchical.txt
        report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 -file timing_summary.txt
        report_clocks -file clocks.txt
        check_timing -verbose -file check_timing.txt
        report_drc -file drc.txt
        write_checkpoint slice_synth.dcp
        set urams [get_cells -quiet -hier -filter {REF_NAME =~ URAM*}]
        emit uram_used [llength $urams]
        # A clock object selects the same register paths without expanding >100k
        # cell objects in Tcl (Vivado 12-4439 performance/OOM warning).
        set core_clock [get_clocks core_clk]
        foreach {delay label} {max setup min hold} {
            set paths [get_timing_paths -delay_type $delay -from $core_clock -to $core_clock -max_paths 1]
            if {[llength $paths]} {
                set path [lindex $paths 0]
                emit timing.${label}_slack_ns [get_property SLACK $path]
                emit timing.${label}_datapath_ns [get_property DATAPATH_DELAY $path]
                emit timing.${label}_startpoint [get_property STARTPOINT_PIN $path]
                emit timing.${label}_endpoint [get_property ENDPOINT_PIN $path]
            }
        }
        emit timing.scope internal_register_to_register_synthesis_estimate_no_place_route
    } else {error "Unknown stage $mode"}
    set blackboxes [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]
    emit blackbox_count [llength $blackboxes]
    emit blackboxes $blackboxes
    if {[llength $blackboxes]} {error "Unresolved black boxes"}
    emit cell_count [llength [get_cells -quiet -hier]]
} message options]
if {$rc} {emit error $message; emit errorinfo [dict get $options -errorinfo]}
emit passed [expr {!$rc}]
close $fh
exit $rc
