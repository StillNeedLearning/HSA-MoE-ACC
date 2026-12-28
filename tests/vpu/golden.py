"""Emit deterministic VOP cases from the pinned OpenTPU ISA simulator."""
import argparse
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "third_party/opentpu"))
from opentpu import Config, isa as I
from opentpu.isasim import Machine

B, DST = 4096, 20480


def cases(argmax):
    rng = np.random.default_rng(20261223)
    if argmax:
        for n in (7, 63, 64, 65, 256, 2048):
            a = np.full((4, n), -8, np.float32)
            a[0, [1, 3, n-1]] = -1
            a[1, -1] = -2
            a[2, :2] = [-0.0, 0.0]
            a[3, [5, n-1]] = 3
            for base in (-7, 1000):
                yield I.argmax(DST, 0, 4, n, ars=n, base=base), a, np.empty(0), 8
        return
    for func in (I.V_RSSQ, I.V_RSUM, I.V_ADD, I.V_SUB, I.V_MUL, I.V_MAX,
                 I.V_COPY, I.V_FILL, I.V_EXP2, I.V_EXP2SUB, I.V_RECIP, I.V_RSQRT):
        reduce = func in (I.V_RSSQ, I.V_RSUM)
        for n in ((2048, 63, 64, 65) if reduce else (1, 7, 8, 9)):
            rows = 1 if n == 2048 else 2
            a = rng.uniform(-3, 3, (rows, n)).astype(np.float32)
            if func == I.V_RSQRT:
                a = np.abs(a) + np.float32(0.125)
            b = rng.uniform(-2, 2, a.shape).astype(np.float32)
            width = 1 if reduce else n
            yield I.vop(func, DST, 0, B, rows, n, width, n, n), a, b, rows*width
    # Keep single-row PC6, also exercise back-to-back long reductions.
    for func in (I.V_RSSQ, I.V_RSUM):
        a = rng.uniform(-3, 3, (4, 2048)).astype(np.float32)
        yield I.vop(func, DST, 0, B, 4, 2048, 1, 2048, 0), a, np.empty(0), 4


def stress_cases():
    rng = np.random.default_rng(1230)
    # Exact encodings: signed zero, subnormal limits, smallest normal,
    # infinities, signed NaNs with payload, overflow and rounding boundaries.
    a = np.array([0, 0x80000000, 1, 0x807fffff, 0x00800000, 0x80800000,
                  0x7f800000, 0xff800000, 0x7fc01234, 0xffc05678,
                  0x7f7fffff, 0xff7fffff, 0x3f800000, 0x3f800001,
                  0xc2fc0000, 0x43000000], dtype=np.uint32).view(np.float32)
    b = np.array([0x80000000, 0, 0x007fffff, 0x80000001, 0x3f000000, 0x40000000,
                  0xff800000, 0, 0x3f800000, 0x7fc00001, 0x40000000, 0x40000000,
                  0x33800000, 0x33800000, 0x3f800000, 0xbf800000], dtype=np.uint32).view(np.float32)
    funcs = (I.V_ADD, I.V_SUB, I.V_MUL, I.V_MAX, I.V_COPY, I.V_FILL,
             I.V_EXP2, I.V_EXP2SUB, I.V_RECIP, I.V_RSQRT, I.V_RSUM, I.V_RSSQ)
    for func in funcs:
        width = 1 if func in (I.V_RSUM, I.V_RSSQ) else 16
        yield I.vop(func, DST, 0, B, 1, 16, width, 16, 16), a, b, width
    for mode in (I.B_FULL, I.B_ROW, I.B_COL, I.B_SCALAR):
        for stride in (0, 129):
            for func in (I.V_ADD, I.V_SUB, I.V_MUL, I.V_MAX, I.V_FILL, I.V_EXP2SUB):
                for n in (1, 7, 8, 9):
                    size = 2*stride + n
                    a, b = rng.uniform(-2, 2, (2, size)).astype(np.float32)
                    ins = I.vop(func, DST, 0, B, 3, n, n, stride, stride, mode, -0.375)
                    yield ins, a, b, 3*n
    # Reset in the second 64-column block, then retry with fresh input.
    yield I.vop(I.V_RSSQ, DST, 0, B, 1, 2048, 1, 2048, 0), np.ones(2048), np.empty(0), 1
    # Alternate long/short latencies and reductions with no idle command slot.
    for i in range(64):
        func = (I.V_EXP2, I.V_COPY, I.V_RSSQ, I.V_MUL, I.V_MUL, I.V_RSUM,
                I.V_RSQRT, I.V_ADD)[i % 8]
        n = int(rng.choice([1, 7, 8, 9, 63, 64, 65]))
        a, b = rng.uniform(0.125, 3, (2, n)).astype(np.float32)
        width = 1 if func in (I.V_RSUM, I.V_RSSQ) else n
        yield I.vop(func, DST, 0, B, 1, n, width, n, n), a, b, width


def generate(path, argmax, stress=False):
    vectors = list(stress_cases() if stress else cases(argmax))
    with path.open("w", encoding="ascii") as out:
        print(len(vectors), file=out)
        for ins, a, b, count in vectors:
            m = Machine(Config(S=1), [[ins, I.halt()]], [None])
            for addr, values in ((0, a), (B, b)):
                if not values.size:
                    continue
                m.slices[0].tput(addr + np.arange(values.size), values.astype(np.float32).ravel())
            y = m.run().slices[0].tget(DST + np.arange(count))
            if argmax:
                base = int(ins.w[6])
                if base >= 2**31:
                    base -= 2**32
                expected = np.array([-1, 1+base, -2, a.shape[1]-1+base,
                                     0, 1+base, 3, 5+base], np.float32)
                np.testing.assert_array_equal(y.view(np.uint32), expected.view(np.uint32))
            print(*(f"{w:08x}" for w in ins.w), a.size, b.size, count, file=out)
            for values in (a, b, y):
                for word in values.astype(np.float32).ravel().view(np.uint32):
                    print(f"{word:08x}", file=out)
    print(f"Generated {len(vectors)} cases in {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--argmax", action="store_true")
    mode.add_argument("--stress", action="store_true")
    args = parser.parse_args()
    generate(args.output, args.argmax, args.stress)
