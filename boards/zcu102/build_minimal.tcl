# Vivado 2018.3, Step 8.2. Work directory is outside the repository, ASCII only.
set work [lindex $argv 0]
cd $work
# Process-local path shim for this old Windows Vivado; never edits installed Tcl files.
# Preserve source's caller scope/options. Only retry failure to open THIS source file,
# never repeat a script whose body reported an error in a different file.
rename ::source ::bringup_original_source
proc ::source {args} {
    set f [lindex $args end]
    if {![file exists $f] && [file pathtype $f] eq "relative"} {
        set candidate [file join [file dirname [info script]] $f]
        if {[file exists $candidate]} {set f $candidate}
    }
    if {[file exists $f]} {set f [file normalize $f]}
    set args [lreplace $args end end $f]
    for {set attempt 0} {$attempt < 3} {incr attempt} {
        set code [catch {uplevel 1 [list ::bringup_original_source {*}$args]} value options]
        if {!$code} {return $value}
        if {![string match {couldn't read file*} $value] || [string first "\"$f\"" $value] < 0} {
            return -options $options $value
        }
        puts "BRINGUP source-open retry: $f: $value"
        after 30
    }
    return -options $options $value
}
set fh [open build.tsv w]
proc emit {key value} {
    global fh
    binary scan [encoding convertto utf-8 $value] H* hex
    puts $fh "$key\t$hex"
    flush $fh
}
set_param general.maxThreads 2
set rc [catch {
    emit version [version -short]
    create_project minimal project -part xczu9eg-ffvb1156-2-e
    set boards [get_board_parts -quiet xilinx.com:zcu102:part0:3.2]
    if {[llength $boards] != 1} {error "Expected installed ZCU102 board preset 3.2"}
    set_property board_part [lindex $boards 0] [current_project]
    set_property target_language Verilog [current_project]
    add_files [list [file join $work input otpu_ctrl.sv] [file join $work input ctrl_adapter.sv] [file join $work input minimal_ctrl_bist.v]]
    set_property verilog_define {SYNTHESIS OTPU_FPGA_INIT} [current_fileset]
    update_compile_order -fileset sources_1
    create_bd_design system
    create_bd_cell -type ip -vlnv xilinx.com:ip:zynq_ultra_ps_e:3.2 ps
    apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset "1"} [get_bd_cells ps]
    set_property -dict [list CONFIG.PSU__USE__M_AXI_GP0 {1} CONFIG.PSU__USE__M_AXI_GP1 {0} \
        CONFIG.PSU__USE__M_AXI_GP2 {0} CONFIG.PSU__MAXIGP0__DATA_WIDTH {32} \
        CONFIG.PSU__USE__S_AXI_GP2 {1} CONFIG.PSU__SAXIGP2__DATA_WIDTH {32} \
        CONFIG.PSU__FPGA_PL0_ENABLE {1} CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ {100} \
        CONFIG.PSU__USE__FABRIC__RST {1} CONFIG.PSU__NUM_FABRIC_RESETS {1}] [get_bd_cells ps]
    emit board_part [get_property board_part [current_project]]
    emit clock_mhz [get_property CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ [get_bd_cells ps]]
    create_bd_cell -type module -reference minimal_ctrl_bist bist
    foreach name {ctrl_bus ddr_bus} {
        create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 $name
        set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {1}] [get_bd_cells $name]
    }
    connect_bd_intf_net [get_bd_intf_pins ps/M_AXI_HPM0_FPD] [get_bd_intf_pins ctrl_bus/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins ctrl_bus/M00_AXI] [get_bd_intf_pins bist/S_AXI]
    connect_bd_intf_net [get_bd_intf_pins bist/M_AXI] [get_bd_intf_pins ddr_bus/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins ddr_bus/M00_AXI] [get_bd_intf_pins ps/S_AXI_HP0_FPD]
    create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 reset
    create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 locked
    set_property CONFIG.CONST_VAL {1} [get_bd_cells locked]
    connect_bd_net [get_bd_pins locked/dout] [get_bd_pins reset/dcm_locked]
    # The IP derives this read-only setting from the active-low input's metadata.
    connect_bd_net [get_bd_pins ps/pl_resetn0] [get_bd_pins reset/ext_reset_in]
    connect_bd_net [get_bd_pins ps/pl_clk0] [get_bd_pins reset/slowest_sync_clk] [get_bd_pins bist/aclk] \
        [get_bd_pins ps/maxihpm0_fpd_aclk] [get_bd_pins ps/saxihp0_fpd_aclk]
    connect_bd_net [get_bd_pins reset/peripheral_aresetn] [get_bd_pins bist/aresetn]
    foreach bus {ctrl_bus ddr_bus} {
        foreach pin {ACLK S00_ACLK M00_ACLK} {connect_bd_net [get_bd_pins ps/pl_clk0] [get_bd_pins $bus/$pin]}
        foreach pin {ARESETN S00_ARESETN M00_ARESETN} {
            connect_bd_net [get_bd_pins reset/interconnect_aresetn] [get_bd_pins $bus/$pin]
        }
    }
    assign_bd_address
    # Force a small control aperture; do not map a register file over the DDR test window.
    set ctrlseg [get_bd_addr_segs -of_objects [get_bd_addr_spaces ps/Data] -filter {NAME =~ *bist*}]
    if {[llength $ctrlseg] != 1} {error "Unable to identify unique PS-to-control segment: $ctrlseg"}
    set_property range 4K $ctrlseg
    set_property offset 0xA0000000 $ctrlseg
    emit ctrl_segment $ctrlseg
    emit ctrl_offset [get_property OFFSET $ctrlseg]
    emit ddr_segments [get_bd_addr_segs -of_objects [get_bd_addr_spaces bist/M_AXI]]
    validate_bd_design
    emit pl_clock_hz [get_property CONFIG.FREQ_HZ [get_bd_pins ps/pl_clk0]]
    if {[get_property CONFIG.FREQ_HZ [get_bd_pins ps/pl_clk0]] != 99990005} {error "Unexpected board-derived PL clock"}
    emit ext_reset_high [get_property CONFIG.C_EXT_RESET_HIGH [get_bd_cells reset]]
    if {[get_property CONFIG.C_EXT_RESET_HIGH [get_bd_cells reset]] != 0} {error "Unexpected reset polarity"}
    save_bd_design
    generate_target all [get_files system.bd]
    set wrapper [make_wrapper -files [get_files system.bd] -top]
    add_files $wrapper
    set_property top system_wrapper [current_fileset]
    update_compile_order -fileset sources_1
    emit bd_ready 1
    launch_runs synth_1 -jobs 2
    wait_on_run synth_1
    emit synth_status [get_property STATUS [get_runs synth_1]]
    if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {error "Synthesis did not complete"}
    launch_runs impl_1 -to_step write_bitstream -jobs 2
    wait_on_run impl_1
    emit impl_status [get_property STATUS [get_runs impl_1]]
    if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {error "Implementation did not complete"}
    open_run impl_1
    report_timing_summary -file timing_summary.txt
    report_drc -file drc.txt
    report_utilization -file utilization.txt
    set path [get_timing_paths -max_paths 1 -setup]
    if {![llength $path]} {error "No setup timing path; timing is unverified"}
    set slack [get_property SLACK $path]
    emit setup_slack_ns $slack
    if {$slack < 0} {error "Setup timing failed: $slack"}
    set hold [get_timing_paths -max_paths 1 -hold]
    if {![llength $hold]} {error "No hold timing path"}
    emit hold_slack_ns [get_property SLACK $hold]
    if {[get_property SLACK $hold] < 0} {error "Hold timing failed"}
    set violations [get_drc_violations -quiet -filter {SEVERITY == Error}]
    emit drc_errors $violations
    if {[llength $violations]} {error "Error-severity DRC violations"}
    set bit [get_property DIRECTORY [get_runs impl_1]]/system_wrapper.bit
    if {![file exists $bit]} {error "Bitstream not found"}
    file copy $bit [file join $work minimal.bit]
    emit bitstream [file join $work minimal.bit]
} message options]
if {$rc} {emit error $message; emit errorinfo [dict get $options -errorinfo]}
emit passed [expr {!$rc}]
close $fh
exit $rc
