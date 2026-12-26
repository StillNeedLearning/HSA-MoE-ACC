#!/usr/bin/env bash
# WSL / Linux. Use MXU_BUILD=/tmp/<name> to reuse an existing build directory.
set -euo pipefail
cd "$(dirname "$0")/../../.."
build="${MXU_BUILD:-$(mktemp -d -t hsa-mxu-XXXXXXXX)}"
mkdir -p "$build"
echo "MXU_BUILD=$build"
verilator --version
verilator --binary --assert --timing --sv -j 4 --top-module tb_hsa_mxu -GVARIANT="${MXU_VARIANT:-1}" \
  --Mdir "$build" -f rtl/filelists/hsa_mxu.f \
  tests/mxu/assertions/hsa_mxu_sva.sv tests/mxu/tb/tb_hsa_mxu.sv
exe="$build/Vtb_hsa_mxu"
if (( $# )); then exec "$exe" "$@"; fi
shopt -s nullglob
files=(tests/mxu/vectors/fixtures/*.memh)
(( ${#files[@]} >= 3 )) || { echo "Missing standard W8 fixtures" >&2; exit 2; }
if [[ -n ${MXU_REAL:-} ]]; then
    real=("$MXU_REAL"/real_*.memh)
    (( ${#real[@]} )) || { echo "No .memh vectors in $MXU_REAL" >&2; exit 2; }
    files+=("${real[@]}")
fi
for seed in 17 42 97; do
    "$exe" "+seed=$seed"
    for f in "${files[@]}"; do "$exe" "+seed=$seed" "+vector=$f"; done
done
for f in "${files[@]}"; do
    "$exe" +clean "+vector=$f"
    "$exe" +instant "+vector=$f"
done
echo "PASS MXU directed and ${#files[@]} fixture(s), 3 seeds"
