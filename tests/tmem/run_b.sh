#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
ulimit -c 0
if [[ $# -gt 1 || (${1:---both} != --both && ${1:-} != --sim) ]]; then
    echo 'Usage: bash tests/tmem/run_b.sh [--both|--sim]' >&2
    exit 2
fi
if [[ -n ${TMEM_BUILD:-} ]]; then
    mkdir -p "$TMEM_BUILD"
    out=$(cd "$TMEM_BUILD" && pwd)
else
    out=$(mktemp -d /tmp/hsa_tmem_b.XXXXXXXX)
    trap 'rm -rf -- "$out"' EXIT
fi
opts=(--sv --top-module hsa_tmem -GPROFILE=2 -GHSA_SCAFFOLD=0
      -Wall -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL -Werror-USERERROR
      tests/tmem/upstream.vlt -f rtl/filelists/hsa_tmem.f)
verilator --version
verilator --lint-only -DSYNTHESIS "${opts[@]}"
run_backend() {
    local backend=$1
    shift
    echo "Testing $backend"
    local build="$out/$backend"
    mkdir -p "$build"
    verilator --cc --exe --build -j "${JOBS:-2}" --Mdir "$build" "$@" "${opts[@]}" "$PWD/tests/tmem/tmem_b.cpp"
    local exe="$build/Vhsa_tmem" mode
    "$exe"
    for mode in pair qpar wbank qrot age share fold scatter q2ce windows protocol; do
        "$exe" "$mode"
    done
    if [[ $backend == tech ]]; then
        TMEM_AB_TRACE="" "$exe" range-mask
        echo "PASS tech 12 scenarios and address masking"
        return
    fi
    python3 - "$exe" <<'END_NEG'
import subprocess,sys
for arg in ['badread','badwrite','highbit']:
    r=subprocess.run([sys.argv[1],arg],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    if r.returncode == 0 or "HSA_TMEM_RANGE" not in r.stdout:
        raise SystemExit(f"{arg}: expected HSA_TMEM_RANGE; got {r.returncode}\n{r.stdout}")
    print("PASS rejected",arg)
END_NEG
    echo "PASS $backend 12 scenarios and 3 address rejections"
}
run_backend sim
if [[ ${1:---both} == --both ]]; then
    run_backend tech -DSYNTHESIS
fi
