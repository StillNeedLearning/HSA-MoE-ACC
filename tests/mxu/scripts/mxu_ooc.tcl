# From a fresh output directory: vivado -mode batch -source <this file> -tclargs rtl 100
set root [file normalize [file join [file dirname [info script]] ../../..]]
lassign $argv variant mhz impl kpar fold fast stream epi ping
foreach p {kpar fold fast stream epi ping} d {16 0 0 0 0 0} {
    if {[set $p] eq ""} {set $p $d}
}
puts "Array K_PAR=$kpar FOLD_M1=$fold FAST_K=$fast STREAM_ROWS=$stream EPI_OVERLAP=$epi ROW_PINGPONG=$ping"
if {$impl eq ""} {set impl 1}
if {$impl ni {1 2}} {error "expected implementation 1 or 2"}
if {$variant ni {rtl ip} || ![string is double -strict $mhz] || $mhz<=0} {error "expected rtl|ip MHz"}
set part xczu9eg-ffvb1156-2-e
set_param general.maxThreads 4
create_project -in_memory -part $part
set_property include_dirs [list "$root/rtl/include"] [current_fileset]
if {$variant eq "ip"} {
    set mxu_ip_dir [file normalize ips]
    source "$root/rtl/mxu/ip/create_mxu_ip.tcl"
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [current_fileset]
}
set fh [open "$root/rtl/filelists/hsa_mxu.f"]
while {[gets $fh line]>=0} {
    set path [string trim $line]
    if {[string match *.sv $path]} { read_verilog -sv "$root/$path" }
}
close $fh
set period [expr {1000.0/$mhz}]
set fp [open constraints.xdc w]
puts $fp "create_clock -period $period -name core_clk \[get_ports clk\]"
puts $fp {set_input_delay  -clock core_clk -max 1 [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk_f}]}
puts $fp {set_input_delay  -clock core_clk -min 0 [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk_f}]}
puts $fp {set_output_delay -clock core_clk -max 1 [all_outputs]}
puts $fp {set_output_delay -clock core_clk -min 0 [all_outputs]}
close $fp
read_xdc constraints.xdc
synth_design -mode out_of_context -top hsa_mxu -part $part -generic PROFILE=2 -generic VARIANT=$impl -generic HSA_SCAFFOLD=0 -generic K_PAR=$kpar -generic FOLD_M1=$fold -generic FAST_K=$fast -generic STREAM_ROWS=$stream -generic EPI_OVERLAP=$epi -generic ROW_PINGPONG=$ping -include_dirs "$root/rtl/include"
report_utilization -hierarchical -file synth_hier.rpt
report_utilization -file synth_util.rpt
write_checkpoint synth.dcp
if {[llength [get_cells -hier -filter {IS_BLACKBOX}]] || ![llength [get_cells -hier -filter {REF_NAME =~ FD*}]]} {error "empty/blackbox netlist"}
opt_design
place_design
phys_opt_design
route_design
write_checkpoint routed.dcp
report_route_status -file route_status.rpt
report_utilization -file route_util.rpt
report_timing_summary -report_unconstrained -max_paths 10 -file route_timing.rpt
report_drc -file route_drc.rpt
report_power -file power_vectorless.rpt
report_high_fanout_nets -file fanout.rpt
# Constraint sensitivity at fixed placement/routing. No new implementation or power claim.
foreach f {100 112 125 150 200} {
    if {$f==$mhz} {continue}
    create_clock -period [expr {1000.0/$f}] -name core_clk [get_ports clk]
    report_timing_summary -max_paths 2 -file stress_${f}.rpt
}
puts "MXU_OOC_FINISHED $variant $mhz MHz variant=$impl [version -short]"
