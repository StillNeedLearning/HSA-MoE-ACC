set root [file normalize [file join [file dirname [info script]] ../..]]
set f [open $root/rtl/filelists/hsa_vpu.f]
while {[gets $f line] >= 0} {
    set line [string trim $line]
    if {![string match *.sv $line]} continue
    if {[lindex $argv 3] eq "1" && ![string match third_party/* $line]} continue
    if {[file tail $line] eq "otpu_vpu.sv"} {
        set fd [open $root/$line]
        set data [read $fd]
        close $fd
        set fd [open otpu_vpu.sv w]
        puts $fd [string map [list "  logic en;" "" "  localparam bit C8" "  logic en; wire beg_c; localparam bit C8" "wire           beg_c =" "assign beg_c ="] $data]
        close $fd
        read_verilog -sv otpu_vpu.sv
    } else {
        read_verilog -sv $root/$line
    }
}
close $f
set fd [open clock.xdc w]
puts $fd {create_clock -period 10.000 -name core [get_ports clk]}
close $fd
read_xdc clock.xdc
set lanes [lindex $argv 0]
set argmax [lindex $argv 1]
set rmax [lindex $argv 2]
if {$lanes ni {1 2} || $argmax ni {0 1} || $rmax ni {0 1}} {error "Expected LONG_LANES 1/2, ENABLE_ARGMAX and ENABLE_RMAX 0/1"}
if {[lindex $argv 3] eq "1"} {
    synth_design -top otpu_vpu -part xczu9eg-ffvb1156-2-e -mode out_of_context -generic LANES=8 -generic CL=$lanes -generic WBUF=1 -generic HAS_SE=0 -generic OUTER=0
} else {
    synth_design -top hsa_vpu -part xczu9eg-ffvb1156-2-e -mode out_of_context -include_dirs $root/rtl/include -generic PROFILE=2 -generic HSA_SCAFFOLD=0 -generic LONG_LANES=$lanes -generic ENABLE_ARGMAX=$argmax -generic ENABLE_RMAX=$rmax
}
report_utilization -file utilization.rpt
report_utilization -hierarchical -file hierarchy.rpt
report_timing_summary -file timing.rpt
write_checkpoint -force vpu.dcp
