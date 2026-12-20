# ZCU102 Shell/BIST only. All projects and generated sources stay under fresh work.
set work [file normalize [lindex $argv 0]]
set shell_variant 2
if {[llength $argv] > 1} {set shell_variant [lindex $argv 1]}
if {$shell_variant ni {1 2}} {error "SHELL_VARIANT must be 1 or 2"}
set repo [file dirname [file dirname [file dirname [file normalize [info script]]]]]
file mkdir $work
cd $work
if {[file exists metrics.tsv]} {error "Refuse to overwrite prior evidence"}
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

set fh [open metrics.tsv w]
proc emit {key value} {
    global fh
    binary scan [encoding convertto utf-8 $value] H* hex
    puts $fh "$key\t$hex"
    flush $fh
}
set rc [catch {
    emit version [version]
    emit shell_variant $shell_variant
    if {[version -short] ne "2018.3"} {error "Vivado 2018.3 required"}
    set_param general.maxThreads 2
    create_project hsa_shell project -part xczu9eg-ffvb1156-2-e
    set_property board_part xilinx.com:zcu102:part0:3.2 [current_project]
    set_property target_language Verilog [current_project]
    set filelist [open [file join $repo rtl/filelists/hsa_zcu102_shell.f] r]
    set text [read $filelist]
    close $filelist
    foreach line [split $text "\n"] {
        set line [string trim $line]
        if {$line eq ""} {continue}
        if {[string match "+incdir+*" $line]} {
            set_property include_dirs [file join $repo [string range $line 8 end]] [current_fileset]
        } else {add_files [file join $repo $line]}
    }
    add_files [file join $repo boards/zcu102/hsa_shell_bringup_top.sv]
    set_property verilog_define SYNTHESIS [current_fileset]
    update_compile_order -fileset sources_1
    create_bd_design system
    create_bd_cell -type ip -vlnv xilinx.com:ip:zynq_ultra_ps_e:3.2 ps
    apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset "1"} [get_bd_cells ps]
    set_property -dict [list CONFIG.PSU__USE__M_AXI_GP0 {1} CONFIG.PSU__USE__M_AXI_GP1 {0} \
        CONFIG.PSU__USE__M_AXI_GP2 {0} CONFIG.PSU__MAXIGP0__DATA_WIDTH {32} \
        CONFIG.PSU__USE__S_AXI_GP2 {1} CONFIG.PSU__SAXIGP2__DATA_WIDTH {128} \
        CONFIG.PSU__USE__S_AXI_GP3 {1} CONFIG.PSU__SAXIGP3__DATA_WIDTH {128} \
        CONFIG.PSU__FPGA_PL0_ENABLE {1} CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ {100} \
        CONFIG.PSU__USE__FABRIC__RST {1} CONFIG.PSU__NUM_FABRIC_RESETS {1} \
        CONFIG.PSU__DDRC__DRAM_WIDTH {16 Bits} CONFIG.PSU__DDRC__DEVICE_CAPACITY {8192 MBits} \
        CONFIG.PSU__DDRC__BG_ADDR_COUNT {1} CONFIG.PSU__DDRC__ROW_ADDR_COUNT {16}] [get_bd_cells ps]
    # Proven 2018.3 flow: export AXI interfaces, keep complex package SV outside BD.
    set ctl [create_bd_intf_port -mode Master -vlnv xilinx.com:interface:aximm_rtl:1.0 CONTROL]
    set_property -dict [list CONFIG.PROTOCOL AXI4LITE CONFIG.ADDR_WIDTH 12 CONFIG.DATA_WIDTH 32] $ctl
    foreach port {MEM0 MEM1} {
        set interface [create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:aximm_rtl:1.0 $port]
        set_property -dict [list CONFIG.PROTOCOL AXI4 CONFIG.ADDR_WIDTH 40 CONFIG.DATA_WIDTH 128 \
            CONFIG.ID_WIDTH 6 CONFIG.NUM_READ_OUTSTANDING 4 CONFIG.NUM_WRITE_OUTSTANDING 4] $interface
    }
    foreach bus {control_bus hp0_bus hp1_bus} {
        create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 $bus
        set_property -dict [list CONFIG.NUM_SI 1 CONFIG.NUM_MI 1] [get_bd_cells $bus]
    }
    connect_bd_intf_net [get_bd_intf_pins ps/M_AXI_HPM0_FPD] [get_bd_intf_pins control_bus/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins control_bus/M00_AXI] [get_bd_intf_ports CONTROL]
    for {set i 0} {$i < 2} {incr i} {
        connect_bd_intf_net [get_bd_intf_ports MEM$i] [get_bd_intf_pins hp${i}_bus/S00_AXI]
        connect_bd_intf_net [get_bd_intf_pins hp${i}_bus/M00_AXI] [get_bd_intf_pins ps/S_AXI_HP${i}_FPD]
    }
    create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 reset
    create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 locked
    set_property CONFIG.CONST_VAL 1 [get_bd_cells locked]
    connect_bd_net [get_bd_pins locked/dout] [get_bd_pins reset/dcm_locked]
    connect_bd_net [get_bd_pins ps/pl_resetn0] [get_bd_pins reset/ext_reset_in]
    set clk [create_bd_port -dir O -type clk core_clk]
    set_property CONFIG.ASSOCIATED_BUSIF {CONTROL:MEM0:MEM1} $clk
    set_property CONFIG.ASSOCIATED_RESET core_resetn $clk
    set resetn [create_bd_port -dir O -type rst core_resetn]
    set_property CONFIG.POLARITY ACTIVE_LOW $resetn
    connect_bd_net [get_bd_pins ps/pl_clk0] $clk [get_bd_pins reset/slowest_sync_clk] \
        [get_bd_pins ps/maxihpm0_fpd_aclk] [get_bd_pins ps/saxihp0_fpd_aclk] [get_bd_pins ps/saxihp1_fpd_aclk]
    connect_bd_net [get_bd_pins reset/peripheral_aresetn] $resetn
    foreach bus {control_bus hp0_bus hp1_bus} {
        foreach pin {ACLK S00_ACLK M00_ACLK} {connect_bd_net [get_bd_pins ps/pl_clk0] [get_bd_pins $bus/$pin]}
        foreach pin {ARESETN S00_ARESETN M00_ARESETN} {
            connect_bd_net [get_bd_pins reset/interconnect_aresetn] [get_bd_pins $bus/$pin]
        }
    }
    assign_bd_address -offset 0xA0000000 -range 4K [get_bd_addr_segs CONTROL/Reg]
    for {set i 0} {$i < 2} {incr i} {
        set targets [get_bd_addr_segs -of_objects [get_bd_intf_pins ps/S_AXI_HP${i}_FPD] -filter {NAME =~ *DDR_LOW*}]
        if {[llength $targets] != 1} {error "HP$i DDR_LOW target not unique: $targets"}
        set base [expr {0x20000000 + $i*0x20000000}]
        assign_bd_address -offset $base -range 512M $targets
        emit ddr_window.$i [format "0x%08X..0x%08X" $base [expr {$base+0x1fffffff}]]
    }
    validate_bd_design
    foreach bus {hp0_bus hp1_bus} {
        # This same-width/same-clock 1:1 topology resolves to transparent
        # couplers, without a crossbar/credit limiter. Do not confuse an
        # outer GUI Boolean with the crossbar IP's issuing-count parameter.
        set children {}
        # NAME is the local cell name in this tool. Compare the full object
        # path, otherwise the hierarchy filter could silently match nothing.
        foreach child [get_bd_cells -quiet -hier] {
            if {[string match "/$bus/*" $child]} {lappend children $child}
        }
        emit $bus.children $children
        foreach child $children {
            if {[get_property TYPE $child] eq "ip"} {
                error "Unexpected $bus data-path IP $child; inspect its credit capacity before proceeding"
            }
        }
        emit $bus.credit_path transparent_one_to_one_no_internal_ip
    }
    foreach port {MEM0 MEM1} {
        foreach property {NUM_READ_OUTSTANDING NUM_WRITE_OUTSTANDING} {
            set value [get_property CONFIG.$property [get_bd_intf_ports $port]]
            emit $port.$property $value
            if {$value != 4} {error "$port $property is not four"}
        }
    }
    set hz [get_property CONFIG.FREQ_HZ [get_bd_pins ps/pl_clk0]]
    emit core_clock_hz $hz
    if {abs($hz-99990005)>2} {error "Unexpected preset-derived 100 MHz clock"}
    if {[get_property CONFIG.C_EXT_RESET_HIGH [get_bd_cells reset]] != 0} {error "Reset polarity mismatch"}
    emit control_segments [get_bd_addr_segs -of_objects [get_bd_addr_spaces ps/Data]]
    foreach port {MEM0 MEM1} {emit segments.$port [get_bd_addr_segs -of_objects [get_bd_addr_spaces $port]]}
    save_bd_design
    generate_target all [get_files system.bd]
    set wrapper [make_wrapper -files [get_files system.bd] -top]
    add_files $wrapper
    set source [open [lindex $wrapper 0] r]
    set body [read $source]
    close $source
    set matches [regexp -all -inline -line {^\s*(input|output|inout)\s+(\[[^]]+\]\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*;} $body]
    set wires ""
    set connections {}
    set ports [dict create]
    foreach {whole direction width name} $matches {
        append wires "wire $width $name;\n"
        lappend connections ".${name}($name)"
        dict set ports $name $direction
    }
    set core_connections {.aclk(core_clk) .aresetn(core_resetn)}
    set used {core_clk core_resetn}
    foreach {bus prefix} {CONTROL s_axil MEM0 m_hp0 MEM1 m_hp1} {
        if {$bus eq "CONTROL"} {
            set fields {arvalid araddr arprot arready awvalid awaddr awprot awready wvalid wdata wstrb bready rready wready bvalid bresp rvalid rdata rresp}
        } else {
            set fields {arvalid araddr arprot arlen arsize arburst arcache arlock arqos arid arready awvalid awaddr awprot awlen awsize awburst awcache awlock awqos awid awready wvalid wdata wstrb bready rready wlast wready bvalid bresp rvalid rdata rresp bid rid rlast}
        }
        foreach field $fields {
            set name ${bus}_${field}
            if {![dict exists $ports $name]} {error "Missing BD signal $name"}
            lappend used $name
            lappend core_connections ".${prefix}_${field}($name)"
        }
    }
    dict for {name direction} $ports {
        if {[lsearch -exact $used $name] < 0 && $direction eq "input"} {append wires "assign $name = '0;\n"}
    }
    set top [open system_full.sv w]
    puts $top "module system_full();\n$wires"
    puts $top "system_wrapper ps ([join $connections ,]);"
    puts $top "hsa_shell_bringup_top #(.SHELL_VARIANT($shell_variant)) tester ([join $core_connections ,]);\nendmodule"
    close $top
    add_files system_full.sv
    set_property top system_full [current_fileset]
    update_compile_order -fileset sources_1
    launch_runs synth_1 -jobs 2
    wait_on_run synth_1
    emit synth_status [get_property STATUS [get_runs synth_1]]
    if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {error "Synthesis failed"}
    # Vivado 2018.3 otherwise promotes a 1024-load read-data enable LUT to
    # BUFGCE (Place 46-35), causing PDRC-153 on a non-clock control net.
    # Keep ordinary fanout replication; disable only optional BUFG insertion.
    set_property -name {STEPS.PLACE_DESIGN.ARGS.MORE OPTIONS} -value {-no_bufg_opt} -objects [get_runs impl_1]
    emit place_no_bufg_opt 1
    launch_runs impl_1 -to_step route_design -jobs 2
    wait_on_run impl_1
    emit impl_status [get_property STATUS [get_runs impl_1]]
    if {![string match {*route_design Complete*} [get_property STATUS [get_runs impl_1]]]} {error "Routing failed"}
    open_run impl_1
    report_utilization -file impl_utilization.rpt
    report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 -file impl_timing_summary.rpt
    report_drc -file impl_drc.rpt
    check_timing -verbose -file impl_check_timing.rpt
    set path [get_timing_paths -max_paths 1 -setup]
    set hold [get_timing_paths -max_paths 1 -hold]
    if {![llength $path] || ![llength $hold]} {error "Setup/hold timing unverified"}
    set wns [get_property SLACK $path]
    set whs [get_property SLACK $hold]
    emit wns_ns $wns
    emit whs_ns $whs
    set bad_setup [get_timing_paths -setup -slack_lesser_than 0 -max_paths 1]
    set bad_hold [get_timing_paths -hold -slack_lesser_than 0 -max_paths 1]
    if {$wns < 0 || $whs < 0 || [llength $bad_setup] || [llength $bad_hold]} {error "Routed setup/hold failed"}
    # With no negative setup path, the total negative slack is exactly zero.
    emit tns_ns 0
    set latches [get_cells -quiet -hier -filter {REF_NAME =~ LD*}]
    set blackboxes [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]
    set errors [get_drc_violations -quiet -filter {SEVERITY == Error}]
    set violations [get_drc_violations -quiet]
    emit latch_count [llength $latches]
    emit blackbox_count [llength $blackboxes]
    emit drc_error_count [llength $errors]
    emit drc_violation_count [llength $violations]
    if {[llength $latches] || [llength $blackboxes] || [llength $violations]} {error "Latch/blackbox/DRC failure"}
    write_checkpoint routed.dcp
    write_bitstream -force hsa_shell.bit
    set bif [open hsa_shell.bif w]
    puts $bif {all: { hsa_shell.bit }}
    close $bif
    set bootgen D:/Xilinx/SDK/2018.3/bin/bootgen.bat
    emit bootgen_output [exec $::env(COMSPEC) /d /c $bootgen -image hsa_shell.bif -arch zynqmp -process_bitstream bin -w on]
    if {![file exists hsa_shell.bit] || ![file exists hsa_shell.bit.bin]} {error "Bitstream/bin missing"}
    emit bitstream hsa_shell.bit
    emit firmware hsa_shell.bit.bin
} message options]
if {$rc} {
    emit error $message
    emit errorinfo [dict get $options -errorinfo]
    puts stderr "HSA Shell build failed: $message"
}
emit passed [expr {!$rc}]
close $fh
exit $rc
