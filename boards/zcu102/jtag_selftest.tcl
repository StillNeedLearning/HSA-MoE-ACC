# XSCT 2018.3. probe is read-only; test resets PS, programs volatile PL and tests 64 DDR bytes.
# Never writes boot flash. Use only the unique PSU on the connected target chain.
set mode [lindex $argv 0]
set work [lindex $argv 1]
set fh [open [file join $work hardware.tsv] w]
proc emit {key value} {
    global fh
    binary scan [encoding convertto utf-8 $value] H* hex
    puts $fh "$key\t$hex"
    flush $fh
}
proc rd {address} { return [expr {wide([lindex [mrd -force -value $address 1] 0]) & 0xffffffff}] }
proc rdblock {address count} {
    set values {}
    foreach v [mrd -force -value $address $count] {lappend values [expr {wide($v) & 0xffffffff}]}
    return $values
}
proc wr {address value} { mwr -force $address [format 0x%08X $value] }
proc need {condition message} { if {!$condition} {error $message} }
set csr 0xA0000000
set ddr 0x10000000
set words 16
proc wait_status {mask expected label {check_errors 1}} {
    global csr
    set deadline [expr {[clock milliseconds] + 10000}]
    while {[clock milliseconds] < $deadline} {
        set st [rd [expr {$csr + 12}]]
        emit event.$label.$st $st
        if {$check_errors && ($st & 0x312)} {error "$label device ERROR/AXI_ERR/WAIT_TO/ECC_DED: $st"}
        if {($st & $mask) == $expected} {return $st}
        after 10
    }
    error "$label timed out"
}
set saved {}
set scratch_saved ""
set control_verified 0
set old_frequency ""
set frequency_node ""
set rc [catch {
    connect -url tcp:127.0.0.1:3121
    emit targets [targets -target-properties]
    emit jtag_targets [jtag targets -target-properties]
    set zu9s 0
    foreach t [jtag targets -target-properties] {
        if {[dict exists $t name] && [string match "xczu9*" [dict get $t name]]} {
            incr zu9s
            set serial [dict get $t jtag_cable_serial]
        }
    }
    need [expr {$zu9s == 1}] "Expected exactly one xczu9 device"
    if {$mode in {test dap_only}} {
        foreach t [jtag targets -target-properties] {
            if {[dict get $t level] == 0 && [dict get $t jtag_cable_serial] eq $serial} {
                set frequency_node [dict get $t node_id]
            }
        }
        need [expr {$frequency_node ne ""}] "Unique cable root not found"
        jtag targets -set $frequency_node
        set old_frequency [jtag frequency]
        emit jtag_frequency_original $old_frequency
        emit jtag_frequency_hz [jtag frequency 6000000]
    }
    set psus {}
    for {set discover 0} {$discover < 20} {incr discover} {
        set psus {}
        foreach t [targets -target-properties] {
            if {[dict exists $t name] && [dict get $t name] eq "PSU"} {lappend psus $t}
        }
        if {[llength $psus]} {break}
        after 500
    }
    if {$mode in {test dap_only} && [llength $psus] == 0} {
        # Supported XSCT reset type, not manual DAP register/scan-chain manipulation.
        set daps {}
        foreach t [targets -target-properties] {
            if {[dict exists $t name] && [string match "DAP*" [dict get $t name]]
                && [dict get $t jtag_cable_serial] eq $serial} {lappend daps $t}
        }
        if {[llength $daps] == 1} {
            targets -set [dict get [lindex $daps 0] target_id]
            rst -dap
            emit dap_reset_performed 1
            for {set discover 0} {$discover < 20} {incr discover} {
                set psus {}
                foreach t [targets -target-properties] {
                    if {[dict exists $t name] && [dict get $t name] eq "PSU"} {lappend psus $t}
                }
                if {[llength $psus]} {break}
                after 500
            }
            emit targets_after_dap_reset [targets -target-properties]
        }
    }
    emit psu_visible [llength $psus]
    if {$mode eq "probe" && [llength $psus] == 0} {
        set taps {}
        foreach t [targets -target-properties] {
            if {[dict exists $t name] && [dict get $t name] eq "PS TAP"} {lappend taps $t}
        }
        need [expr {[llength $taps] == 1}] "Expected exactly one physical PS TAP"
        emit physical_tap [lindex $taps 0]
    } else {
        need [expr {[llength $psus] == 1}] "Expected exactly one PSU, refusing ambiguous hardware"
        set tid [dict get [lindex $psus 0] target_id]
        targets -set $tid
        emit selected_psu [lindex $psus 0]
    }
    if {$mode ne "probe"} {
        need [expr {$mode in {test dap_only}}] "unknown hardware mode"
        set bit [lindex $argv 2]
        set init [lindex $argv 3]
        set fsbl [lindex $argv 4]
        set ready_address [lindex $argv 5]
        set spd_address [lindex $argv 6]
        rst -system
        after 3000
        # Halt all reachable application/realtime processors; no OS is used in this test.
        set a53_count 0
        foreach t [targets -target-properties] {
            if {[dict exists $t name] && [regexp {Cortex-(A53|R5)} [dict get $t name]]} {
                if {[string match "Cortex-A53*" [dict get $t name]]} {incr a53_count}
                targets -set [dict get $t target_id]
                catch {stop}
            }
        }
        need [expr {$a53_count == 4}] "Four A53 CPU states were not available"
        targets -set $tid
        # UG1208 ZynqMP XSCT use case: configure FPGA before PS initialization.
        fpga -file $bit
        emit fpga_programmed 1
        targets -set $tid
        source $init
        # FSBL runs solely in OCM. Its generated diagnostic copy stops immediately
        # after successful vendor PS init and SPD-based DDR reconfiguration.
        # Do not call static psu_init again afterwards: it would undo DIMM selection.
        set a53zero {}
        foreach t [targets -target-properties] {
            if {[dict exists $t name] && [dict get $t name] eq "Cortex-A53 #0"} {lappend a53zero $t}
        }
        need [expr {[llength $a53zero] == 1}] "Primary A53 target unavailable"
        targets -set [dict get [lindex $a53zero 0] target_id]
        rst -processor
        dow $fsbl
        con
        after 15000
        catch {stop} stop_message
        emit a53_stop_message $stop_message
        emit fsbl_stop_pc [rrd pc]
        targets -set $tid
        set ready [rd $ready_address]
        emit fsbl_ready_flag $ready
        set spd_words [rdblock $spd_address 5]
        emit spd_words $spd_words
        set spd_text ""
        foreach value $spd_words {
            for {set byte 0} {$byte < 4} {incr byte} {
                append spd_text [format %c [expr {($value >> (8*$byte)) & 255}]]
            }
        }
        emit spd_part_number $spd_text
        emit fsbl_ddr_phy_status [rd 0xFD080030]
        need [expr {$ready == 0x44445231}] "FSBL did not reach DDR-success diagnostic loop"
        emit psu_initialized 1
        emit psu_init_method SDK-2018.3-FSBL-SPD-DDR
        after 1000
        psu_ps_pl_isolation_removal
        after 1000
        psu_ps_pl_reset_config
        after 1000
        emit apu_reset_and_halted 1
        # Confirm each CPU is halted or held in reset before treating DAP access as cache-free.
        set a53_count 0
        foreach t [targets -target-properties] {
            if {[dict exists $t name] && [regexp {Cortex-(A53|R5)} [dict get $t name]]} {
                if {[string match "Cortex-A53*" [dict get $t name]]} {incr a53_count}
                set in_reset [expr {[dict exists $t state_reason] && [regexp -nocase {reset} [dict get $t state_reason]]}]
                set stopped [expr {[dict exists $t suspended] && [dict get $t suspended]}]
                need [expr {$in_reset || $stopped}] "CPU not confirmed stopped/reset: $t"
            }
        }
        need [expr {$a53_count == 4}] "CPU states unavailable after initialization"
        emit cpu_states [targets -target-properties]
        emit id [rd $csr]
        need [expr {[rd $csr] == 0x4F545055}] "OpenTPU ID mismatch"
        emit regmap [rd [expr {$csr+60}]]
        need [expr {[rd [expr {$csr+60}]] == 5}] "REGMAP mismatch"
        set control_verified 1
        emit clock_khz [rd [expr {$csr+68}]]
        need [expr {[rd [expr {$csr+68}]] == 99990}] "core clock metadata mismatch"
        emit pl0_ref_ctrl [rd 0xFF5E00C0]
        wr [expr {$csr+8}] 0
        wait_status 8 8 initial_idle
        set scratch_saved [rd [expr {$csr+56}]]
        emit scratch_original $scratch_saved
        foreach pattern {0xA55A5AA5 0x5AA5A55A 0x00000000 0xFFFFFFFF} {
            wr [expr {$csr+56}] $pattern
            set value [rd [expr {$csr+56}]]
            emit scratch_test.$pattern $value
            need [expr {$value == $pattern}] "SCRATCH mismatch"
        }
        wr [expr {$csr+56}] $scratch_saved
        need [expr {[rd [expr {$csr+56}]] == $scratch_saved}] "SCRATCH restore mismatch"
        emit scratch_restored 1
        # Read readiness registers used by this build's generated psu_init training procedure.
        set ddrc_status [rd 0xFD070004]
        set phy_status [rd 0xFD080030]
        emit ddrc_status $ddrc_status
        emit ddr_phy_pgsr0 $phy_status
        emit ddrc_power_control [rd 0xFD070030]
        need [expr {($ddrc_status & 7) == 1 && ($phy_status & 1)}] "DDR initialization not confirmed; memory test withheld"
        # Physical DAP access with CPUs halted: no CPU cache is used for these buffers.
        set saved [rdblock $ddr $words]
        need [expr {[llength $saved] == $words}] "Incomplete DDR original block"
        emit ddr_original $saved
        # Isolate physical DAP memory visibility from the PL AXI master before blaming either.
        for {set i 0} {$i < $words} {incr i} {wr [expr {$ddr+4*$i}] [expr {0x13579BDF ^ $i}]}
        after 10
        set dap_values [rdblock $ddr $words]
        emit dap_preflight_readback $dap_values
        for {set i 0} {$i < $words} {incr i} {
            need [expr {[lindex $dap_values $i] == (0x13579BDF ^ $i)}] "DAP-only DDR mismatch at word $i"
        }
        emit dap_preflight_passed 1
        if {$mode eq "test"} {
        set run 0
        foreach seed {0xA5C30000 0x5A3CFFFF 0x00000000 0xFFFFFFFF} {
            wr [expr {$csr+96}] $ddr
            wr [expr {$csr+100}] $words
            wr [expr {$csr+104}] $seed
            wr [expr {$csr+8}] 4
            wr [expr {$csr+8}] 1
            # The BIST may finish before the first JTAG read; RUN remains latched until CTRL=0.
            set st [wait_status 129 129 run${run}_halted]
            need [expr {$st & 1}] "BIST did not halt"
            set st [wait_status 8 8 run${run}_wr_idle]
            emit run.$run.status $st
            set low [rd [expr {$csr+24}]]
            set high [rd [expr {$csr+28}]]
            emit run.$run.cycles [expr {($high << 32) | $low}]
            set observed [rdblock $ddr $words]
            need [expr {[llength $observed] == $words}] "Incomplete DDR readback block"
            for {set i 0} {$i < $words} {incr i} {
                set value [lindex $observed $i]
                need [expr {$value == (($seed ^ $i) & 0xffffffff)}] "DDR DAP cross-check mismatch index $i"
            }
            emit run.$run.seed $seed
            emit run.$run.readback $observed
            emit run.$run.output_visible 1
            wr [expr {$csr+8}] 0
            wait_status 8 8 run${run}_stopped
            incr run
        }
        emit runs $run
        }
    }
} error options]
# Restore ONLY once the PL writer is known quiescent. Never race an outstanding device write.
set restored 1
if {$control_verified} {
    if {[catch {
        wr [expr {$csr+8}] 0
        wait_status 8 8 final_idle 0
        if {$scratch_saved ne ""} {
            wr [expr {$csr+56}] $scratch_saved
            emit scratch_restore_readback [rd [expr {$csr+56}]]
            need [expr {[rd [expr {$csr+56}]] == $scratch_saved}] "Final SCRATCH restore mismatch"
        }
        if {[llength $saved] == $words} {
            for {set i 0} {$i < $words} {incr i} {wr [expr {$ddr+4*$i}] [lindex $saved $i]}
            after 10
            set restored_values [rdblock $ddr $words]
            emit ddr_restore_readback $restored_values
            for {set i 0} {$i < $words} {incr i} {
                set value [lindex $restored_values $i]
                need [expr {$value == [lindex $saved $i]}] "DDR restore mismatch"
            }
            emit ddr_restored 1
        }
    } restore_error]} {set restored 0; emit restore_error $restore_error}
}
if {$old_frequency ne ""} {
    if {[catch {jtag targets -set $frequency_node; jtag frequency $old_frequency} frequency_error]} {
        set restored 0; emit frequency_restore_error $frequency_error
    } else {emit jtag_frequency_restored 1}
}
if {$rc} {emit error $error; emit errorinfo [dict get $options -errorinfo]}
emit passed [expr {!$rc && $restored}]
close $fh
catch {disconnect}
exit [expr {$rc || !$restored}]
