# Vivado 2018.3 non-project OOC: PROFILE(0|2), period(ns), fresh output directory.
# Invoke batch with its working directory/log/journal inside output/, not repo root.
set script_path [file normalize [info script]]
set repo [file dirname [file dirname $script_path]]
# Same process-local source-open retry as zcu102_slice_ooc.tcl; no tool files edited.
rename ::source ::shell_original_source
proc ::source {args} {
    set path [lindex $args end]
    if {[file exists $path]} {set path [file normalize $path]}
    set args [lreplace $args end end $path]
    for {set attempt 0} {$attempt < 3} {incr attempt} {
        set rc [catch {uplevel 1 [list ::shell_original_source {*}$args]} value options]
        if {!$rc} {return $value}
        if {![string match {couldn't read file*} $value] || [string first "\"$path\"" $value] < 0} {
            return -options $options $value
        }
        puts "Shell OOC source-open retry: $path"
        after 30
    }
    return -options $options $value
}
set profile [lindex $argv 0]
set period [lindex $argv 1]
if {$profile ni {0 2}} {error "PROFILE must be 0 or 2"}
if {![string is double -strict $period] || $period <= 0} {error "Positive clock period required"}
if {[llength $argv] != 3} {error "Usage: PROFILE PERIOD_NS NEW_OUTPUT_DIR"}
set output [file normalize [lindex $argv 2]]
file mkdir $output
if {[file exists [file join $output metrics.tsv]]} {error "Refuse to overwrite existing evidence"}
cd $output
set metrics [open metrics.tsv w]
proc emit {key value} {
    global metrics
    # Hex strings are unambiguous even if an error includes tabs or newlines.
    binary scan [encoding convertto utf-8 $value] H* encoded
    puts $metrics "$key\t$encoded"
    flush $metrics
}
set rc [catch {
    emit version [version]
    if {[version -short] ne "2018.3"} {error "Vivado 2018.3 required"}
    emit profile $profile
    emit period_ns $period
    emit part xczu9eg-ffvb1156-2-e
    set_param general.maxThreads 2
    set listfile [open [file join $repo rtl/filelists/hsa_zcu102_shell.f] r]
    set text [read $listfile]
    close $listfile
    set sources {}
    set includes {}
    foreach line [split $text "\n"] {
        set line [string trim $line]
        if {$line eq "" || [string match "#*" $line]} {continue}
        if {[string match "+incdir+*" $line]} {
            lappend includes [file normalize [file join $repo [string range $line 8 end]]]
        } else {
            lappend sources [file normalize [file join $repo $line]]
        }
    }
    # read_verilog/synth_design are the non-project flow; no run or .xpr is created.
    foreach source_file $sources {read_verilog -sv $source_file}
    set_property include_dirs $includes [current_fileset]
    set clockfile [open shell_clock.xdc w]
    puts $clockfile "create_clock -name core_clk -period $period \[get_ports clk\]"
    close $clockfile
    read_xdc shell_clock.xdc
    synth_design -mode out_of_context -top hsa_zcu102_shell -part xczu9eg-ffvb1156-2-e \
        -generic [list HSA_SCAFFOLD=0 VARIANT=1 PROFILE=$profile]
    # Old tools can warn about unsupported functions then silently fold controls.
    foreach control {run load_req clear_req ic_inv} {
        set nets [get_nets -of_objects [get_ports $control]]
        set drivers [get_pins -leaf -of_objects $nets -filter {DIRECTION == OUT}]
        set cells [get_cells -of_objects $drivers]
        set refs [get_property REF_NAME $cells]
        emit control_driver.$control $refs
        if {[llength $refs] == 0 || "GND" in $refs || "VCC" in $refs} {
            error "Control $control was removed or tied to a constant"
        }
    }
    report_utilization -file utilization.rpt
    report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 -file timing_summary.rpt
    report_clocks -file clocks.rpt
    check_timing -verbose -file check_timing.rpt
    report_drc -file drc.rpt
    set checkfile [open check_design.rpt w]
    if {[llength [info commands check_design]]} {
        puts $checkfile [check_design]
        emit check_design_method native
    } else {
        puts $checkfile "No native check_design command: see check_timing.rpt and drc.rpt."
        emit check_design_method check_timing_and_report_drc
    }
    set violations [get_drc_violations -quiet]
    emit drc_violations [llength $violations]
    set severities [dict create]
    foreach violation $violations {
        set severity [get_property SEVERITY $violation]
        dict incr severities $severity
        puts $checkfile "$severity\t$violation"
    }
    emit drc_severity_counts $severities
    set latches [get_cells -quiet -hier -filter {REF_NAME =~ LD*}]
    set blackboxes [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]
    puts $checkfile "Latch cells: [llength $latches]"
    puts $checkfile "Black boxes: [llength $blackboxes]"
    set check_timing_file [open check_timing.rpt r]
    puts $checkfile [read $check_timing_file]
    close $check_timing_file
    close $checkfile
    emit latch_count [llength $latches]
    emit blackbox_count [llength $blackboxes]
    foreach {delay label} {max setup min hold} {
        set paths [get_timing_paths -delay_type $delay -from [get_clocks core_clk] \
            -to [get_clocks core_clk] -max_paths 1]
        if {![llength $paths]} {error "No $label internal register path; timing baseline invalid"}
        set path [lindex $paths 0]
        emit timing.${label}_slack_ns [get_property SLACK $path]
        emit timing.${label}_datapath_ns [get_property DATAPATH_DELAY $path]
        emit timing.${label}_startpoint [get_property STARTPOINT_PIN $path]
        emit timing.${label}_endpoint [get_property ENDPOINT_PIN $path]
        if {$delay eq "max"} {
            set critical_period [expr {$period - [get_property SLACK $path]}]
            if {$critical_period > 0} {emit estimated_fmax_mhz [expr {1000.0/$critical_period}]}
        }
    }
    emit timing_scope internal_register_paths_synthesis_estimate_no_place_route_no_io_delays
    write_checkpoint shell_synth.dcp
    if {[llength $latches] || [llength $blackboxes]} {error "Latch or unresolved black box detected"}
} message options]
if {$rc} {
    puts stderr "Shell OOC failed: $message"
    emit error $message
    emit errorinfo [dict get $options -errorinfo]
}
emit passed [expr {!$rc}]
close $metrics
exit $rc
