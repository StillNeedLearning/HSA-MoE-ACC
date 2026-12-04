# XSCT 2018.3. Cold JTAG boot only. No flash, Linux, or model inference.
set work [lindex $argv 0]
set prepared [lindex $argv 1]
set bit [lindex $argv 2]
set init [lindex $argv 3]
set fsbl [lindex $argv 4]
set ready_address [lindex $argv 5]
set spd_address [lindex $argv 6]
set fh [open [file join $work hardware.tsv] w]
proc emit {key value} {
    global fh
    binary scan [encoding convertto utf-8 $value] H* hex
    puts $fh "$key\t$hex"
    flush $fh
}
proc need {condition message} { if {!$condition} {error $message} }
proc rd {address} {return [expr {wide([lindex [mrd -force -value $address 1] 0]) & 0xffffffff}]}
proc wr {address value} {mwr -force $address [format 0x%08X $value]}
proc rdblock {address count} {
    set result {}
    foreach v [mrd -force -value $address $count] {lappend result [expr {wide($v)&0xffffffff}]}
    return $result
}
set csr 0xA0000000
proc wait_status {mask wanted label} {
    global csr
    set deadline [expr {[clock milliseconds]+10000}]
    while {[clock milliseconds] < $deadline} {
        set st [rd [expr {$csr+12}]]
        if {$st & 0x312} {error "$label device error: $st"}
        if {($st & $mask) == $wanted} {return $st}
        after 10
    }
    error "$label timeout"
}
proc check_cpus {} {
    set a53 0
    foreach t [targets -target-properties] {
        if {[dict exists $t name] && [regexp {Cortex-(A53|R5)} [dict get $t name]]} {
            if {[string match "Cortex-A53*" [dict get $t name]]} {incr a53}
            set reset [expr {[dict exists $t state_reason] && [regexp -nocase {reset} [dict get $t state_reason]]}]
            set stopped [expr {[dict exists $t suspended] && [dict get $t suspended]}]
            need [expr {$reset || $stopped}] "CPU is not halted/reset: $t"
        }
    }
    need [expr {$a53 == 4}] "Four A53 states required"
}
proc snap {prefix} {
    global csr
    set names {UPTIME RUNNING MXU_BUSY MXU_MAC VPU_BUSY QNT_BUSY DMA_BUSY TMEM_DENY DRAM_RD DRAM_WR DRAM_WAIT INSTR MXU_STARVE}
    for {set attempt 0} {$attempt < 3} {incr attempt} {
        wr [expr {$csr+0x50}] 1
        set seq [rd [expr {$csr+0x50}]]
        set values [rdblock [expr {$csr+0x100}] 26]
        set end [rd [expr {$csr+0x50}]]
        if {$seq == $end && [llength $values] == 26} {
            emit $prefix.sequence $seq
            emit $prefix.consistent 1
            set i 0
            foreach name $names {
                set v [expr {[lindex $values $i] | ([lindex $values [expr {$i+1}]] << 32)}]
                emit $prefix.$name $v
                incr i 2
            }
            return
        }
    }
    error "Inconsistent SNAP"
}
proc write_image {file} {
    set f [open $file rb]; set bytes [read $f]; close $f
    need [expr {[string length $bytes] == 16384}] "Input must be exactly 16KiB"
    # Whole native beats, CHASH=0: logical beat b -> channel b%2, offset floor(b/2)*64.
    for {set ch 0} {$ch < 2} {incr ch} {
        set words {}
        for {set b $ch} {$b < 256} {incr b 2} {
            binary scan [string range $bytes [expr {$b*64}] [expr {$b*64+63}]] i* vs
            foreach v $vs {lappend words [format 0x%08X [expr {$v&0xffffffff}]]}
        }
        set address [expr {0x20000000+$ch*0x20000000}]
        # Batch mwr, bounded blocks avoid oversized XSCT packets.
        for {set i 0} {$i < [llength $words]} {incr i 64} {
            mwr -force [expr {$address+4*$i}] [lrange $words $i [expr {$i+63}]]
        }
    }
}
proc read_image {file} {
    set channel_data {}
    for {set ch 0} {$ch < 2} {incr ch} {
        set data ""
        set address [expr {0x20000000+$ch*0x20000000}]
        for {set i 0} {$i < 2048} {incr i 64} {
            foreach v [rdblock [expr {$address+4*$i}] 64] {append data [binary format i $v]}
        }
        lappend channel_data $data
    }
    set bytes ""
    for {set b 0} {$b < 256} {incr b} {
        set offset [expr {($b/2)*64}]
        append bytes [string range [lindex $channel_data [expr {$b%2}]] $offset [expr {$offset+63}]]
    }
    set f [open $file wb]; puts -nonewline $f $bytes; close $f
    return $bytes
}
set old_frequency ""
set frequency_node ""
set control_verified 0
set scratch_saved ""
set rc [catch {
    connect -url tcp:127.0.0.1:3121
    emit initial_targets [targets -target-properties]
    set taps {}
    foreach t [jtag targets -target-properties] {
        if {[dict exists $t name] && [string match "xczu9*" [dict get $t name]]} {lappend taps $t}
    }
    need [expr {[llength $taps] == 1}] "Expected unique xczu9"
    set serial [dict get [lindex $taps 0] jtag_cable_serial]
    need [expr {$serial eq "210308B0ACEE"}] "Unexpected board cable"
    for {set discover 0} {$discover < 20} {incr discover} {
        set psus {}
        foreach t [targets -target-properties] {
            if {[dict exists $t name] && [dict get $t name] eq "PSU" && [dict get $t jtag_cable_serial] eq $serial} {lappend psus $t}
        }
        if {[llength $psus]} {break}
        after 500
    }
    need [expr {[llength $psus] == 1}] "Expected unique PSU"
    set tid [dict get [lindex $psus 0] target_id]
    targets -set $tid
    # CRL_APB BOOT_MODE_USER[3:0] must be JTAG (0). Read before reset/programming.
    set boot_mode [rd 0xFF5E0200]
    emit boot_mode_user $boot_mode
    need [expr {($boot_mode & 15) == 0}] "Cold JTAG boot required; refusing non-JTAG boot"
    emit boot_jtag 1
    foreach t [jtag targets -target-properties] {
        if {[dict get $t level] == 0 && [dict get $t jtag_cable_serial] eq $serial} {set frequency_node [dict get $t node_id]}
    }
    need [expr {$frequency_node ne ""}] "Cable root unavailable"
    jtag targets -set $frequency_node
    set old_frequency [jtag frequency]
    emit jtag_frequency_original $old_frequency
    jtag frequency 6000000
    targets -set $tid
    rst -system
    after 3000
    foreach t [targets -target-properties] {
        if {[dict exists $t name] && [regexp {Cortex-(A53|R5)} [dict get $t name]]} {
            targets -set [dict get $t target_id]; catch {stop}
        }
    }
    check_cpus
    targets -set $tid
    fpga -file $bit
    emit fpga_programmed 1
    source $init
    targets -set -filter {name == "Cortex-A53 #0"}
    rst -processor
    dow $fsbl
    con
    after 15000
    stop
    emit fsbl_stop_pc [rrd pc]
    targets -set $tid
    emit fsbl_ready_flag [rd $ready_address]
    need [expr {[rd $ready_address] == 0x44445231}] "FSBL did not reach OCM DDR-ready loop"
    emit spd_words [rdblock $spd_address 5]
    emit psu_initialized 1
    after 1000
    psu_ps_pl_isolation_removal
    after 1000
    psu_ps_pl_reset_config
    after 1000
    check_cpus
    emit cpu_states [targets -target-properties]
    emit apu_reset_and_halted 1
    need [expr {[rd $csr] == 0x4F545055}] "ID mismatch"
    foreach {name offset expected} {regmap 60 5 clock_khz 68 49995 build_id 72 0xB183B001 cfg_hash 156 3374276054} {
        set v [rd [expr {$csr+$offset}]]
        emit $name $v
        need [expr {$v == $expected}] "$name mismatch"
    }
    set control_verified 1
    wr [expr {$csr+8}] 0
    wait_status 8 8 initial_idle
    set scratch_saved [rd [expr {$csr+56}]]
    wr [expr {$csr+56}] 0xA55A5AA5
    need [expr {[rd [expr {$csr+56}]] == 0xA55A5AA5}] "SCRATCH test failed"
    wr [expr {$csr+56}] $scratch_saved
    need [expr {[rd [expr {$csr+56}]] == $scratch_saved}] "SCRATCH restore failed"
    emit scratch_restored 1
    need [expr {([rd 0xFD070004]&7) == 1 && ([rd 0xFD080030]&1)}] "DDR not ready"
    foreach {name count} {copy 3 vadd 5 int8_mm 5} {
        for {set repetition 0} {$repetition < 2} {incr repetition} {
            set key $name.$repetition
            check_cpus
            wr [expr {$csr+8}] 0
            wait_status 8 8 before_write
            write_image [file join $prepared $name-input.bin]
            set staged [read_image [file join $work $key-staged.bin]]
            set f [open [file join $prepared $name-input.bin] rb]; set expected [read $f]; close $f
            need [expr {$staged eq $expected}] "Physical DDR staging/readback mismatch"
            emit $key.staging_verified 1
            wr [expr {$csr+16}] 12288
            wr [expr {$csr+20}] $count
            wr [expr {$csr+8}] 2
            wait_status 4 0 load_complete
            wr [expr {$csr+8}] 4
            snap $key.before
            wr [expr {$csr+8}] 1
            wait_status 1 1 halted
            set status [wait_status 8 8 writes_idle]
            emit $key.status $status
            emit $key.cycles [expr {[rd [expr {$csr+24}]] | ([rd [expr {$csr+28}]]<<32)}]
            emit $key.icount [rd [expr {$csr+32}]]
            snap $key.after
            read_image [file join $work $key-actual.bin]
            set f [open [file join $work $key-actual.bin] rb]; set actual [read $f]; close $f
            set f [open [file join $prepared $name-golden.bin] rb]; set golden [read $f]; close $f
            emit $key.complete 1
            need [expr {$actual eq $golden}] "Bitwise ISA mismatch: $key; preserved actual image"
            wr [expr {$csr+8}] 0
            wait_status 8 8 stopped
        }
    }
    emit passed 1
} message options]
if {$rc} {
    emit passed 0
    emit error $message
    if {[dict exists $options -errorinfo]} {emit error_info [dict get $options -errorinfo]}
    if {$control_verified} {
        # No further memory writes if draining cannot be confirmed.
        set drain [catch {wr [expr {$csr+8}] 0; wait_status 8 8 error_drain} drain_message]
        emit error_drain_ok [expr {!$drain}]
        emit error_drain_message $drain_message
    }
}
if {$old_frequency ne ""} {
    set restore [catch {jtag targets -set $frequency_node; jtag frequency $old_frequency} restore_message]
    emit jtag_frequency_restored [expr {!$restore}]
    if {$restore} {emit frequency_restore_error $restore_message; set rc 1}
}
close $fh
disconnect
exit [expr {$rc ? 1 : 0}]
