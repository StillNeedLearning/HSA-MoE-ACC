# Record the visible buses for a portable copy of the six-case demo.
open_vcd kv_demo.vcd
foreach key {variant mode seg write_on read_on accumulate elapsed aw ack outstanding_w arv arr arvo arok rvalid rready rg outp inflight_reads buffered_beats req rv starve comp ren old_word wen result_addr result_word done verify_on audit_addr checked_word} {
 log_vcd [get_objects /bench/$key]
}
run all
close_vcd
quit
