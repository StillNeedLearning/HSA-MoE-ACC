# vivado -mode batch -source <file> -tclargs <dir> [<dir> ...]
# For R8/R8IP, put XSim captures under ../xs8/{rtl,ip}/full.sim/sim_1/behav/xsim.
set_param general.maxThreads 2
foreach dir $argv {
    set dir [file normalize $dir]
    set name [file tail $dir]
    open_checkpoint $dir/routed.dcp
    set regs [all_registers -clock [get_clocks core_clk]]
    if {![llength $regs]} {error "missing register group"}
    set port [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk_f}]
    set fp [open $dir/array_paths.csv w]
    puts $fp "type,group,slack_ns,source,destination"
    foreach typ {max min} {
        foreach {group from to} [list internal $regs $regs in_to_reg $port $regs reg_to_out $regs [all_outputs]] {
            set p [get_timing_paths -quiet -from $from -to $to -delay_type $typ -max_paths 1]
            if {![llength $p]} {error "missing path $name $group"}
            puts $fp "$typ,$group,[get_property SLACK $p],[get_property STARTPOINT_PIN $p],[get_property ENDPOINT_PIN $p]"
        }
    }
    close $fp
    set fp [open $dir/array_bufg.txt w]
    foreach b [get_cells -hier -quiet -filter {REF_NAME =~ BUFG*}] {
        set loads [get_pins -quiet -leaf -of_objects [get_nets -segments -of_objects [get_pins $b/O]] -filter {DIRECTION == IN}]
        puts $fp "$b [llength $loads] [lsort -unique [get_property REF_PIN_NAME $loads]]"
    }
    close $fp
    puts "ARRAY_PATHS $name"
    if {$name in {R8 R8IP}} {
        set mode [expr {$name eq "R8" ? "rtl" : "ip"}]
        set sim "$dir/../xs8/$mode/full.sim/sim_1/behav/xsim"
        set f [open $sim/scoped.saif r]
        set data [read $f]
        close $f
        # Only shorten XSim's generic-qualified TB scope. Keep every DUT net and toggle.
        if {[regsub {\(INSTANCE +tb_hsa_mxu[^\n]+} $data {(INSTANCE tb_hsa_mxu} data]!=1} {
            error "check SAIF hierarchy"
        }
        set f [open $dir/normalized.saif w]
        puts -nonewline $f $data
        close $f
        unset data
        read_saif -strip_path tb_hsa_mxu/u_dut $dir/normalized.saif
        report_power -file $dir/power_saif.rpt
        puts "ARRAY_SAIF $name"
    }
    close_design
}
