open_vcd dma_lesson.vcd
foreach key {clk rst start seqno op age rdy done err held req grant we addr wmask rv wen ren lane0 lane1 lane7 wp wg raw_idle q_private public_fence idle} {
  set net [get_objects /tb_dma_lesson/$key]
  if {[llength $net] != 1} {error "Missing $key"}
  log_vcd $net
}
run all
close_vcd
quit
