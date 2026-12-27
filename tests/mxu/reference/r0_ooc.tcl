# In a fresh folder under output/mxu/r0ooc:
# vivado -mode batch -source <root>/tests/mxu/reference/r0_ooc.tcl
# R0 comparison only. Reuse the exact HSA pinout and the Verilator R0 adapter.
set root [file normalize [file join [file dirname [info script]] ../../..]]
proc slurp {path} {
    set f [open $path r]
    fconfigure $f -encoding utf-8
    set s [read $f]
    close $f
    return $s
}
set ports [slurp $root/rtl/mxu/hsa_mxu.sv]
set py [slurp $root/tests/mxu/reference/run_r0.py]
if {![regexp {(?s)\nmodule hsa_mxu import hsa_config_pkg::\*; #\(.*?\n\) \(\n(.*?)\n\);} $ports -> io]} {error "missing HSA I/O"}
set i [string first "  assign mxu_err =" $py]
set j [string first "\n\"\"\"" $py $i]
if {$i < 0 || $j <= $i} {error "missing R0 adapter"}
set fp [open r0_ooc_top.sv w]
fconfigure $fp -encoding utf-8
puts $fp {module r0_ooc_top import hsa_config_pkg::*; #(
  parameter config_t C = preset(2)
) (}
puts $fp $io
puts $fp {);
  assign mxu_perf='0;
  assign pf_req='0;
  assign pf_code_addr='0;
  assign pf_scale_addr='0;
  assign pf_tag='0;
  assign mxu_fwd_valid='0;
  assign mxu_fwd_data='0;
  assign mxu_fwd_mask='0;
  assign mxu_fwd_row='0;
  assign mxu_fwd_blk='0;
  assign mxu_fwd_dst='0;
  assign mxu_fwd_first='0;
  assign mxu_fwd_last='0;
  assign mxu_fwd_tag='0;}
puts $fp [string range $py $i [expr {$j - 1}]]
puts $fp endmodule
close $fp
set part xczu9eg-ffvb1156-2-e
set_param general.maxThreads 2
create_project -in_memory -part $part
foreach src {hsa_config_pkg hsa_isa_pkg hsa_types_pkg} {
    read_verilog -sv "$root/rtl/pkg/$src.sv"
}
foreach src {top/otpu_pkg vpu/otpu_fp vpu/otpu_fpipe tech/generic/otpu_tech_ram tech/generic/otpu_tech_dsp mxu/otpu_mxu} {
    set file "$root/third_party/opentpu/rtl/$src.sv"
    if {$src in {tech/generic/otpu_tech_ram mxu/otpu_mxu}} {
        # Vivado 2018.3 rejects typed string parameters. Retain their "block" defaults.
        set body [string map {"parameter string " "parameter "} [slurp $file]]
        set file [file tail $file]
        set tmp [open $file w]
        fconfigure $tmp -encoding utf-8
        puts $tmp $body
        close $tmp
    }
    read_verilog -sv $file
}
read_verilog -sv r0_ooc_top.sv
set fp [open constraints.xdc w]
puts $fp {create_clock -period 10.0 -name core_clk [get_ports clk]}
puts $fp {set_input_delay  -clock core_clk -max 1 [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk_f}]}
puts $fp {set_input_delay  -clock core_clk -min 0 [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk_f}]}
puts $fp {set_output_delay -clock core_clk -max 1 [all_outputs]}
puts $fp {set_output_delay -clock core_clk -min 0 [all_outputs]}
close $fp
read_xdc constraints.xdc
synth_design -mode out_of_context -top r0_ooc_top -part $part -include_dirs "$root/rtl/include"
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
report_timing -from [all_registers] -to [all_registers] -delay_type min -max_paths 3 -file internal_hold.rpt
report_drc -file route_drc.rpt
report_power -file power_vectorless.rpt
report_high_fanout_nets -file fanout.rpt
puts "MXU_R0_OOC_FINISHED 100 MHz [version -short]"
