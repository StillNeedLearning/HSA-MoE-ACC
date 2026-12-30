#!/usr/bin/env bash
# Run with bash from any directory. No build output is generated.
set -euo pipefail
cd "$(dirname "$0")/../.."
verilator --version
lint() {
    local unit=$1 list=$2
    shift 2
    verilator --lint-only --sv -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM \
        -Werror-USERERROR --top-module "hsa_$unit" rtl/scripts/opentpu.vlt rtl/vpu/opentpu_vpu.vlt \
        -f "rtl/filelists/hsa_$list.f" "$@"
}
if (( $# )); then
    opts=("-GPROFILE=${2:-0}")
    if (( $# >= 3 )); then
        case "$1" in
            top|core|seq) opts+=("-GISSUE_MODE=$3") ;;
            *) echo 'Override ISSUE_MODE on top/core/seq only' >&2; exit 2 ;;
        esac
    fi
    case "$1" in
        top) lint top rtl "${opts[@]}" ;;
        seq|dma|mem_frontend|quant|actram|tmem|mxu|vpu|core|zcu102_shell)
            lint "$1" "$1" "${opts[@]}" ;;
        *) echo 'Unknown module' >&2; exit 2 ;;
    esac
    exit 0
fi
for p in 0 1 2 3; do
    lint top rtl "-GPROFILE=$p"
    echo "PASS top PROFILE=$p"
done
for mode in 0 1 2; do
    lint top rtl -GPROFILE=2 "-GISSUE_MODE=$mode"
    lint seq seq -GPROFILE=2 "-GISSUE_MODE=$mode"
    echo "PASS B top + seq ISSUE_MODE=$mode"
done
lint top rtl -DSYNTHESIS
echo 'PASS SYNTHESIS preprocessing'
lint actram actram -GPROFILE=2 -GHSA_SCAFFOLD=0 --unroll-count 256
echo 'PASS B actram implementation'
lint quant quant -GPROFILE=2 -GHSA_SCAFFOLD=0 --unroll-count 256
echo 'PASS B quant implementation'
lint quant_actram quant_actram -GPROFILE=2 -GHSA_SCAFFOLD=0 --unroll-count 256
echo 'PASS B QUANT + ACT RAM joint implementation'
for m in seq dma mem_frontend quant actram tmem mxu vpu core zcu102_shell; do
    lint "$m" "$m"
    echo "PASS $m"
done
lint vpu vpu -GPROFILE=2 -GHSA_SCAFFOLD=0
lint vpu vpu -GPROFILE=2 -GHSA_SCAFFOLD=0 "-GENABLE_ARGMAX=1'b1" "-GENABLE_RMAX=1'b1"
echo 'PASS B VPU including optional route and row maximum'
probe() {
    lint config_probe rtl rtl/scripts/hsa_config_probe.sv "-GTEST_ID=$1"
}
for i in 0 17 18 19 20; do
    probe "$i"
    echo "PASS config probe $i"
done
reject() {
    local expected=$1 msg
    shift
    if msg=$("$@" 2>&1); then
        echo "Expected rejection: $expected" >&2; exit 1
    fi
    if ! grep -Fq "$expected" <<<"$msg"; then
        echo "$msg" >&2; exit 1
    fi
    echo "REJECT OK $expected"
}
i=0
for code in imem act group pump c8 qonce dma source issue bank fifo quant tmem pump geometry quant; do
    i=$((i+1))
    reject "HSA_CFG_$code" probe "$i"
done
for i in 23 24 25; do reject HSA_CFG_b_p0 probe "$i"; done
reject HSA_CFG_options probe 21
reject HSA_CFG_dependency probe 22
reject HSA_MISSING_ lint top rtl -GHSA_SCAFFOLD=0
reject HSA_CFG_issue lint top rtl -GPROFILE=2 -GISSUE_MODE=3
reject HSA_CFG_profile lint top rtl -GPROFILE=4
echo 'PASS structural checks only'
