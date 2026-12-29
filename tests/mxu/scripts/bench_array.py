"""Profile already built W8 TB binaries under common ACT/TMEM and A/B stimuli.

From repository root in WSL:
  /opt/opentpu/venv/bin/python -B tests/mxu/scripts/bench_array.py \
      --out output/mxu/array1 --dut r0=output/mxu/r0_compare/r0/Vtb_hsa_mxu \
      --dut folded=/tmp/fold/Vtb_hsa_mxu --gaps 0 8 16 --pressure

gap=0: independent one-cycle A/B responses, no stall.
gap=N: a shared 128/N B/cycle average request budget with one pair of
transfers allowed on credit (A=32 B and B=128 B). Not an AXI bus model.
--pressure: HSA-only directed + random stalls, no bandwidth throttling.
Mixed R0/P0 timing is compared at the MM boundary, not at internal stages.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests/mxu/vectors"))
REAL = {"down", "downAcc", "gate", "gateProj", "head", "headTail", "inProj",
        "kProj", "outProj", "pv", "qProj", "qk", "up", "vProj"}


def prefill_cases(out):
    """Identical W, same X prefix for all M. Golden versus independent ISA."""
    import numpy as np
    from generate_vectors import check, synthetic

    rng = np.random.default_rng(1225)
    full = synthetic(rng, 16, 768, 16, 0, 0, 32, 0)
    for m in (1, 2, 4, 16):
        v = full.copy()
        for key in ("x", "sa", "da", "old", "alpha"):
            v[key] = full[key][:m]
        path = out / f"gate_m{m}.memh"
        check(v, path)
        yield path


def parse_line(stdout, prefix):
    lines = [x for x in stdout.splitlines() if x.startswith(prefix)]
    if len(lines) != 1:
        raise ValueError(f"Expected exactly one {prefix} line in\n{stdout}")
    return {k: int(v, 16 if k == "flags" else 10)
            for k, v in re.findall(r"(\w+)=([0-9a-fA-F]+)", lines[0])}


def trial(job):
    name, exe, sha, fixture, mode, gap = job
    args = [str(exe), f"+vector={fixture}", "+seed=17", f"+bw_gap={gap}"]
    if mode != "pressure":
        args.append("+clean")
    result = subprocess.run(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=600)
    if result.returncode or "PASS MXU seed=" not in result.stdout:
        raise RuntimeError(f"{args} failed\n{result.stdout}")
    row = dict(dut=name, fixture=fixture.stem, mode=mode, binary_sha256=sha)
    row.update(parse_line(result.stdout, "MM M="))
    row.update(parse_line(result.stdout, "ARRAY "))
    # Early campaign binaries predate the two optional stages.
    row.setdefault("async_out", 0)
    row.setdefault("pingpong", 0)
    m, n, kb = row["M"], row["N"], row["KB"]
    ticks, macs = row["cycles"], m*n*kb*128
    parts = ("ctrl", "load", "act", "issue", "sum_other", "epi", "wb")
    if (row["gap"] != gap or row["bad"] or ticks != sum(row[k] for k in parts)
            or row["mac"] != macs or row["B"] != n*kb
            or row["writes"] != m*n + (m if row["flags"] & 4 else 0)):
        raise ValueError(f"Inconsistent accounting for {args}\n{row}")
    if mode != "pressure" and (row["deny"] or row["replay"]):
        raise ValueError(f"Unexpected TMEM backpressure for {args}")
    capacity = 4 * (128 if row["r0"] else row["K_PAR"])
    grouped = row["fold"] and m == 1 and not row["r0"]
    expected_issue = (m+3)//4 * n * kb * (512//capacity) // (4 if grouped else 1)
    if row["issue"] != expected_issue:
        raise ValueError(f"Issued {row['issue']} groups, expected {expected_issue} for {args}")
    weight_bytes = 128*row["B"] + 32*row["A"]
    if gap and weight_bytes*gap > ticks*128 + 160*gap:
        raise ValueError(f"Bandwidth budget exceeded for {args}")
    row.update(capacity=capacity, mac_cycle=macs/ticks,
               utilization=macs/(ticks*capacity),
               issue_utilization=macs/(row["issue"]*capacity),
               weight_bytes=weight_bytes, weight_B_cycle=weight_bytes/ticks)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dut", action="append", required=True, metavar="NAME=EXE")
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    parser.add_argument("--real", type=Path, default=ROOT/"output/mxu/whole")
    parser.add_argument("--gaps", nargs="+", type=int, default=[0, 8, 16])
    parser.add_argument("--pressure", action="store_true", help="skip R0 for this mode")
    parser.add_argument("--jobs", type=int, default=1, help="concurrent simulations")
    parser.add_argument("--no-prefill", action="store_true")
    parser.add_argument("--shape-only", action="store_true",
                        help="generate ISA-checked QK and additional M/N/K stress cases instead")
    parser.add_argument("--qk-only", action="store_true", help="only the two supplemental QK geometries")
    parser.add_argument("--sweep", type=Path,
                        help="also replay all 47 ISA-checked files from sweep_mxu.py")
    args = parser.parse_args()
    if args.qk_only:
        args.shape_only = True
    if (args.jobs < 1 or not 0 <= min(args.gaps) <= max(args.gaps) <= 128
            or len(set(args.gaps)) != len(args.gaps)):
        parser.error("invalid jobs or gaps")
    binaries = {}
    for pair in args.dut:
        name, _, binary = pair.partition("=")
        exe = Path(binary).resolve()
        if not (exe.is_file() and os.access(exe, os.X_OK) and name and name not in binaries):
            parser.error(f"Bad binary or duplicate label: {pair}")
        binaries[name] = (exe, hashlib.sha256(exe.read_bytes()).hexdigest())
    fixtures = sorted(args.real.resolve().glob("real_*.memh"))
    if not args.shape_only and {p.stem[5:] for p in fixtures} != REAL:
        parser.error("expected the 14 full-column p16 MM fixtures")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.shape_only:
        import numpy as np
        from generate_vectors import check, synthetic, RSC, RMAX, ACC

        rng = np.random.default_rng(1226)
        fixtures = []
        # p0 / p15 keep the captured stride. Synthetic tensors exercise the actual geometries.
        shapes = [(4, 1, 128, RSC | RMAX, 34, 0), (4, 16, 128, RSC | RMAX, 34, 1),
                  (3, 64, 256, 0, 2, 0), (5, 128, 512, ACC, 1, 1),
                  (8, 8, 1024, 0, 0, 1), (1, 3, 4096, 0, 5, 1),
                  (1, 17, 7680, 0, 8, 0), (1, 7680, 128, 0, 0, 0)]
        for m, n, k, flags, ab, pad in shapes:
            fixture = out / f"shape_{m}x{n}x{k}.memh"
            check(synthetic(rng, m, n, k//128, flags, 0, ab, pad), fixture)
            fixtures.append(fixture)
        if args.qk_only:
            fixtures = fixtures[:2]
    elif not args.no_prefill:
        fixtures.extend(prefill_cases(out))
    if args.sweep:
        extra = [args.sweep.resolve() / f"case_{i}.memh" for i in range(47)]
        if not all(f.is_file() for f in extra):
            parser.error("incomplete sweep fixture set")
        fixtures.extend(extra)
    queue = []
    for name, (exe, sha) in binaries.items():
        modes = [("ideal" if not g else "limited", g) for g in args.gaps]
        if args.pressure and name.lower() != "r0":
            modes.append(("pressure", 0))
        for mode, gap in modes:
            queue.extend((name, exe, sha, f, mode, gap) for f in fixtures)
    table = out / "cycles.csv"
    with table.open("x", newline="", encoding="ascii") as result, ThreadPoolExecutor(args.jobs) as pool:
        writer = None
        for row in pool.map(trial, queue):
            if writer is None:
                writer = csv.DictWriter(result, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
            result.flush()
            print(row["dut"], row["mode"], row["gap"], row["fixture"], row["cycles"], flush=True)
    print("PASS", len(queue), "array simulations", table)


if __name__ == "__main__":
    main()
