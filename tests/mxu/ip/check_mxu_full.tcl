# Outstanding transactions are checked by the regular MXU scoreboard.
# vivado -mode batch -source tests/mxu/ip/check_mxu_full.tcl -tclargs <fresh-dir> ip|rtl 1|2 [real-dir]
if {$argc < 3 || ($argc > 4 && ($argc<8 || $argc>10))} {error "Expected fresh-dir ip|rtl variant(1|2) ?real-dir? ?K_PAR FOLD_M1 FAST_K STREAM_ROWS EPI_OVERLAP ROW_PINGPONG?"}
set root [file normalize [file join [file dirname [info script]] ../../..]]
lassign $argv dest mode impl real kpar fold fast stream epi ping
if {$ping eq ""} {set ping 0}
if {$epi eq ""} {set epi 0}
if {$argc>=8} {
    set extra " K_PAR=$kpar FOLD_M1=$fold FAST_K=$fast STREAM_ROWS=$stream EPI_OVERLAP=$epi ROW_PINGPONG=$ping"
} else {set extra ""}
set dest [file normalize $dest]
if {[file exists $dest]} {error "Refusing to overwrite $dest"}
if {$mode ni {ip rtl} || $impl ni {1 2}} {error "Expected ip|rtl and variant 1|2"}
set vectors [lsort [glob -directory $root/tests/mxu/vectors/fixtures w8_*.memh]]
if {[llength $vectors]<3} {error "Missing standard vectors"}
if {$real ne ""} {
    set real [file normalize $real]
    foreach name {down qk pv} {
        if {![file isfile $real/real_$name.memh]} {error "Missing real_$name.memh"}
    }
    lappend vectors {*}[lsort [glob -directory $real real_*.memh]]
}
set_param general.maxThreads 1
create_project full $dest -part xczu9eg-ffvb1156-2-e
set_property target_language Verilog [current_project]
set_property simulator_language Mixed [current_project]
if {$mode eq "ip"} {
    set mxu_ip_dir [file join $dest ips]
    source $root/rtl/mxu/ip/create_mxu_ip.tcl
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [get_filesets sources_1]
    set_property verilog_define HSA_MXU_USE_VIVADO_IP [get_filesets sim_1]
}
set_property include_dirs [list $root/rtl/include] [get_filesets sources_1]
set_property include_dirs [list $root/rtl/include] [get_filesets sim_1]
set fd [open $root/rtl/filelists/hsa_mxu.f r]
while {[gets $fd line]>=0} {
    set path [string trim $line]
    if {[string match *.sv $path]} {add_files -norecurse $root/$path}
}
close $fd

# XSim 2018.3 cannot elaborate void'($urandom(seed)). Replace the final test
# selection only in a build-local copy. Keep the DUT, SVA, memory models,
# transaction checks, file parser, golden values and launch task unchanged.
set fd [open $root/tests/mxu/tb/tb_hsa_mxu.sv r]
fconfigure $fd -encoding utf-8
set tb [read $fd]
close $fd
set pos [string first {    if (!$value$plusargs("seed=%d",seed))} $tb]
if {$pos<0} {error "tb_hsa_mxu test selection changed; review XSim harness"}
set fd [open $dest/tb_hsa_mxu.sv w]
fconfigure $fd -encoding utf-8
puts $fd [string range $tb 0 [expr {$pos-1}]]
puts $fd [format {    if (VARIANT!=%d) $fatal(1,"unexpected implementation");} $impl]
if {$argc>=8} {
    puts $fd [format {    if (K_PAR!=%d || FOLD_M1!=%d || FAST_K!=%d || STREAM_ROWS!=%d || EPI_OVERLAP!=%d || ROW_PINGPONG!=%d) $fatal(1,"array generic mismatch");} $kpar $fold $fast $stream $epi $ping]
}
if {$mode eq "ip"} {
    puts $fd {`ifndef HSA_MXU_USE_VIVADO_IP
    $fatal(1,"IP macro missing");
`endif}
} else {
    puts $fd {`ifdef HSA_MXU_USE_VIVADO_IP
    $fatal(1,"unexpected IP macro");
`endif}
}
puts $fd {    @(negedge clk); repeat (16) tick(); rst=0;}
set token "PASS MXU_FULL_[string toupper $mode] variant=$impl vectors=[llength $vectors]"
foreach vec $vectors {
    puts $fd [format {    filename="%s"; read_vector(); launch(0,0);
    $display("OK %%s", filename);} $vec]
}
puts $fd [format {    repeat (5) tick();
    $display("%s");
    $finish;
  end
  initial begin
    #20000000;
    $fatal(1,"XSim watchdog");
  end
endmodule} $token]
close $fd
add_files -fileset sim_1 -norecurse $root/tests/mxu/assertions/hsa_mxu_sva.sv
add_files -fileset sim_1 -norecurse $dest/tb_hsa_mxu.sv
set_property top hsa_mxu [get_filesets sources_1]
set_property top tb_hsa_mxu [get_filesets sim_1]
set_property generic "VARIANT=$impl$extra" [get_filesets sim_1]
set_property xsim.simulate.runtime all [get_filesets sim_1]
set_property xsim.elaborate.mt_level off [get_filesets sim_1]
launch_simulation -mode behavioral
close_sim
set fd [open [file join $dest full.sim sim_1 behav xsim simulate.log] r]
set result [read $fd]
close $fd
if {[string first $token $result]<0 || [regexp -nocase {(fatal:|error:|assertion failed)} $result]} {
    error "MXU data or protocol check failed. Expected $token"
}
foreach vec $vectors {
    if {[string first "OK $vec" $result]<0} {error "Vector skipped: $vec"}
}
puts "Verified: $token"
close_project
