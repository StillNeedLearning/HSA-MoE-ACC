"""W8 stress and row-sharing comparison. Run after building both standalone Verilator TBs."""
import argparse
import csv
from pathlib import Path
import re
import subprocess
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests/mxu/vectors"))
from generate_vectors import ACC, ASCALE, RMAX, UNIT, RSC, synthetic, check


def run(exe, fixture, mode, seed):
    args = [str(exe), f"+vector={fixture}", f"+seed={seed}"]
    if mode == "clean":
        args.append("+clean")
    p = subprocess.run(args, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    match = re.search(r"cycles=(\d+) writes=(\d+) A=(\d+) B=(\d+) deny=(\d+) replay=(\d+)", p.stdout)
    if p.returncode or not match or "PASS MXU seed=" not in p.stdout:
        raise SystemExit(f"{args} failed\n{p.stdout}")
    return tuple(map(int, match.groups()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("overlap", type=Path)
    args = parser.parse_args()
    out = ROOT / "output/mxu/sweep"
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(1225)
    # Same W across rows: clean timing and demand comparison with full FFN gate tile.
    cases = [(m, 768, 16, 0, 0, 32, 0) for m in (1, 2, 4)]
    cases += [(1, 5, 128, ACC, 255, 0, 0), (16, 7, 127, 0, 21, 1, 3),
              (4, 11, 32, ACC|RMAX, 28, 96, 2), (3, 4, 8, UNIT|ACC|ASCALE, 0, 0, 5)]
    for i in range(40):
        flags = [0, ACC, UNIT, UNIT|ACC|ASCALE, RSC|RMAX, RMAX, ACC|RMAX][i % 7]
        kb = [1, 2, 3, 5, 7, 9, 15, 16, 31, 32, 33, 127, 128][i % 13]
        rows = int(rng.integers(1, 5 if flags & (ASCALE|RMAX) else 17))
        cases.append((rows, 1+i%9, kb, flags, i*7%256, 128-kb, i%5))
    shared = synthetic(rng, *cases[2])
    count = 0
    with (out / "cycles.csv").open("w", newline="", encoding="ascii") as f:
        writer = csv.writer(f)
        writer.writerow(["case", "m", "n", "kb", "flags", "mode", "target", "cycles",
                         "writes", "A", "B", "write_stall", "read_lost"])
        for i, shape in enumerate(cases):
            m, n, kb, flags, *_ = shape
            v = synthetic(rng, *shape)
            if i < 3:
                for name in ("scales", "weight"):
                    v[name] = shared[name]
                for name in ("x", "sa", "da"):
                    v[name] = shared[name][:m]
            path = out / f"case_{i}.memh"
            check(v, path)
            for mode in ("clean", "pressure"):
                r1 = run(args.base.resolve(), path, mode, 1225+i)
                r3 = run(args.overlap.resolve(), path, mode, 1225+i)
                for tag, metrics in (("R1", r1), ("R3", r3)):
                    writer.writerow([i, m, n, kb, flags, mode, tag, *metrics])
                    count += 1
                if r1[1:4] != r3[1:4] or r1[3] != n*kb:
                    raise ValueError(f"unexpected transfer count: {shape}, {r1}, {r3}")
                if mode == "clean" and r1[0]-r3[0] != 7*(kb-1)*n*((m+3)//4):
                    raise ValueError(f"K overlap timing mismatch: {shape}, {r1}, {r3}")
    print("PASS sweep", len(cases), "ISA checks,", count, "RTL runs", out / "cycles.csv")


if __name__ == "__main__":
    main()
