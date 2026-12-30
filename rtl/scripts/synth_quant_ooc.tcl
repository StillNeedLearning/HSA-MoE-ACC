# Run from a dedicated output directory, once per top. No board or bitstream.
set root [file normalize [file join [file dirname [info script]] ../..]]
if {[llength $argv] != 1 || [lindex $argv 0] ni {actram quant quant_actram}} {
    error "Expected -tclargs actram, quant or quant_actram"
}
set top hsa_[lindex $argv 0]
set part xczu9eg-ffvb1156-2-e
set_param general.maxThreads 4
set f [open [file join $root rtl filelists $top.f] r]
set sources {}
set incs {}
foreach line [split [read $f] "\n"] {
    set line [string trim $line]
    if {$line eq "" || [string match "//*" $line]} {continue}
    if {[string match "+incdir+*" $line]} {
        lappend incs [file join $root [string range $line 8 end]]
    } else {
        set src [file join $root $line]
        # Synth 8-27 in Vivado 2018.3. Only change the type of compile-time
        # RAM style constants in local copies. "distributed" takes 11 bytes.
        if {[version -short] eq "2018.3" && [file tail $src] in {otpu_actram.sv otpu_tech_ram.sv}} {
            set fd [open $src r]
            set body [read $fd]
            close $fd
            if {![regsub -all {((?:local)?param(?:eter)?) string (STYLE|ST) } $body {\1 [87:0] \2 } body]} {
                error "Recheck RAM style declarations in $src"
            }
            set src [file join [pwd] [file tail $src]]
            set fd [open $src w]
            puts -nonewline $fd $body
            close $fd
        }
        lappend sources $src
    }
}
close $f
read_verilog -sv $sources
read_xdc [file join $root rtl scripts quant_ooc.xdc]
synth_design -mode out_of_context -part $part -top $top -include_dirs $incs \
    -generic PROFILE=2 -generic HSA_SCAFFOLD=0
if {[llength [get_clocks -quiet core_clk]] != 1} {error "No core clock"}
if {![llength [all_registers]] || [llength [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]]} {
    error "Empty or incomplete netlist"
}
write_checkpoint -force $top.dcp
report_utilization -file utilization.rpt
report_utilization -hierarchical -file hierarchy.rpt
report_timing_summary -delay_type min_max -report_unconstrained -max_paths 5 -file timing.rpt
check_timing -verbose -file check_timing.rpt
puts "OOC_COMPLETE $top $part [version -short]"
