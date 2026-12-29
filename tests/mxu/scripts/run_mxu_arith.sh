#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
build="${MXU_BUILD:-$(mktemp -d -t hsa-mxu-unit-XXXXXXXX)}/arith"
mkdir -p "$build"
verilator --binary --assert --timing --sv -j 4 --top-module tb_hsa_mxu_arith \
  --Mdir "$build" third_party/opentpu/rtl/vpu/otpu_fp.sv \
  rtl/mxu/ip/hsa_mxu_mul_wrapper.sv rtl/mxu/hsa_mxu_dot16.sv \
  rtl/mxu/hsa_mxu_epilogue.sv tests/mxu/tb/tb_hsa_mxu_arith.sv
"$build/Vtb_hsa_mxu_arith"
