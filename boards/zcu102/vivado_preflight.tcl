# Step 8.1: no hardware manager, bitstream, implementation run, or source rewriting.
# All paths are an isolated ASCII workspace supplied by vivado_preflight.py.
set mode [lindex $argv 0]
set part [lindex $argv 1]
set rtl [lindex $argv 2]
set cfg [lindex $argv 3]
set result [open result.tsv w]
fconfigure $result -encoding utf-8 -translation lf
proc emit {key value} {
    global result
    binary scan [encoding convertto utf-8 $value] H* hex
    puts $result "$key\t$hex"
    flush $result
}
set failed 0
proc attempt {name body} {
    global failed
    emit "$name.started" 1
    if {[catch {uplevel 1 $body} message options]} {
        emit "$name.status" failed
        emit "$name.message" $message
        if {[dict exists $options -errorinfo]} { emit "$name.errorinfo" [dict get $options -errorinfo] }
        set failed 1
        return 0
    }
    emit "$name.status" passed
    return 1
}
emit mode $mode
emit version_short [version -short]
emit version_full [version]
set_param general.maxThreads 2
source $cfg
if {$mode eq "environment"} {
    attempt device {
        set parts [get_parts -quiet $part]
        emit device.matches $parts
        if {[llength $parts] != 1} { error "Exact part not visible; installation/license cause requires diagnosis" }
        emit device.family [get_property FAMILY $parts]
    }
    attempt ip_catalog {
        # 2018.3 populates the IP catalog only after a project exists.
        create_project -in_memory -part $part
        set defs [get_ipdefs -all -quiet xilinx.com:ip:zynq_ultra_ps_e:*]
        emit ip_catalog.matches $defs
        if {![llength $defs]} { error "zynq_ultra_ps_e absent from catalog" }
    }
} elseif {$mode eq "minimal_synth"} {
    attempt project { create_project -in_memory -part $part }
    if {!$failed} {
        set f [open minimal_register.v w]
        puts $f {module minimal_register(input clk, input d, output reg q);
always @(posedge clk) q <= d;
endmodule}
        close $f
        if {[attempt synthesis {
            read_verilog minimal_register.v
            synth_design -top minimal_register -part $part -mode out_of_context
        }]} {
            attempt optimization { opt_design }
        }
    }
} elseif {$mode eq "ps_ip"} {
    attempt project { create_project -in_memory -part $part }
    if {!$failed && [attempt ip_create {
        set defs [lsort -dictionary [get_ipdefs -all -quiet xilinx.com:ip:zynq_ultra_ps_e:*]]
        if {![llength $defs]} { error "PS IP not found" }
        set selected [lindex $defs end]
        emit ip.selected $selected
        # Unlike newer releases, 2018.3 requires the -dir parent to exist.
        file mkdir [file join [pwd] ip]
        create_ip -vlnv $selected -module_name ps_probe -dir [file join [pwd] ip]
        foreach p {IS_LOCKED USER_LOCKED} {
            if {[lsearch -exact [list_property [get_ips ps_probe]] $p] >= 0} {
                emit "ip.property.$p" [get_property $p [get_ips ps_probe]]
            }
        }
        if {[get_property IS_LOCKED [get_ips ps_probe]]} { error "PS IP is locked" }
        report_ip_status -file ip_status.txt
    }]} {
        attempt ip_generate { generate_target all [get_ips ps_probe] }
    }
} elseif {$mode eq "rtl"} {
    attempt project { create_project -in_memory -part $part }
    if {!$failed} {
        set_property verilog_define {SYNTHESIS OTPU_FPGA_INIT} [current_fileset]
        foreach f $files {
            if {![attempt "read.$f" { read_verilog -sv [file join $rtl $f] }]} { break }
        }
        if {!$failed} {
            attempt elaboration {
                synth_design -rtl -top $top -part $part -verilog_define {SYNTHESIS OTPU_FPGA_INIT}
                set blackboxes [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]
                emit elaboration.blackboxes $blackboxes
                # No stubs are supplied: unresolved design cells are a blocker.
                if {[llength $blackboxes]} { error "Unresolved black boxes: $blackboxes" }
                emit elaboration.cell_count [llength [get_cells -quiet -hier]]
            }
        }
    }
} else {
    emit fatal "Unknown stage $mode"
    set failed 1
}
emit finished 1
emit passed [expr {!$failed}]
close $result
exit $failed
