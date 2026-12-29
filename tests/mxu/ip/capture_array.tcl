# Run from <build>/full.sim/sim_1/behav/xsim with xsim tb_hsa_mxu_behav -tclbatch ...
# The root includes the generics in XSim 2018.3. Avoid capturing the BFM's large RAM.
set dut [get_objects -r /*/u_dut/*]
puts "DUT count [llength $dut]"
if {[llength $dut]<100} {error "missing DUT signals"}
open_saif scoped.saif
log_saif $dut
run all
close_saif
quit
