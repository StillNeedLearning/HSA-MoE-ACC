"""Reference safety decision by enumerating VOP reads before each write."""
from collections import Counter
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "third_party/opentpu"))
from opentpu import isa as I

OK, CONFIG, RANGE = 0, 1, 2
FUNCS = (I.V_COPY, I.V_FILL, I.V_ADD, I.V_MUL, I.V_RSUM, I.V_RSSQ, I.V_ARGMAX)


def make(fn=I.V_MUL, dst=64, a=0, b=32, rows=1, cols=8, ds=8, sa=8, sb=8,
         mode=I.B_FULL, op=I.VOP, flags=0, reserved=0):
    words = [dst, a, b, rows | cols << 16, ds | sa << 16,
             sb | fn << 16 | mode << 24 | reserved, 0 if fn == I.V_ARGMAX else 0x3f800000]
    hi = ((dst >> 32) << 8) | ((a >> 32) << 4) | (b >> 32)
    packed = f"{op:02x}{flags:02x}{hi:04x}" + "".join(f"{w & 0xffffffff:08x}" for w in words)
    if op != I.VOP or flags or reserved or fn not in FUNCS:
        return packed, CONFIG, []
    if not rows or not cols:
        return packed, OK, []
    if fn == I.V_ARGMAX and rows > 1 and ds < 2:
        return packed, CONFIG, []
    previous = set()
    written = []
    for r in range(rows):
        for c in range(cols):
            reads = []
            if fn != I.V_FILL:
                reads.append(a + r*sa + c)
            if fn in I.READS_B and mode != I.B_SCALAR:
                reads.append(b + (0 if mode == I.B_COL else r*sb) + (0 if mode == I.B_ROW else c))
            if any(addr >= 32768 or addr in previous for addr in reads):
                return packed, RANGE, []
            if fn in I.REDUCE or fn == I.V_ARGMAX:
                if c != cols-1:
                    continue
                writes = [dst + r*ds + k for k in range(2 if fn == I.V_ARGMAX else 1)]
            else:
                writes = [dst + r*ds + c]
            if max(writes) >= 32768:
                return packed, RANGE, []
            previous.update(writes)
            written.extend(writes)
    return packed, OK, written


def cases():
    # Empty operations, limits, high nibbles, unused operands and disabled flags.
    for fields in [dict(rows=0), dict(cols=0), dict(op=I.QACT), dict(flags=4),
                   dict(flags=128), dict(reserved=1 << 26), dict(fn=I.V_RMAX),
                   dict(fn=I.V_SILU), dict(fn=255), dict(dst=32760), dict(dst=32761),
                   dict(a=32761), dict(b=32761), dict(b=32767, mode=I.B_ROW),
                   dict(dst=1 << 32), dict(a=1 << 32), dict(b=1 << 32),
                   dict(a=0xffffffff), dict(dst=65536), dict(cols=65535),
                   dict(rows=2, sa=65535), dict(rows=2, ds=65535),
                   dict(rows=2, sb=65535), dict(mode=I.B_SCALAR, b=1 << 32),
                   dict(fn=I.V_FILL, a=1 << 32), dict(fn=I.V_ARGMAX, dst=32767),
                   dict(fn=I.V_ARGMAX, rows=2, ds=1), dict(fn=I.V_ARGMAX, rows=2, ds=2),
                   dict(fn=I.V_ARGMAX, rows=2, ds=3, dst=8)]:
        yield make(**fields)
    # Exact in-place A/B, backwards-safe copy, destructive shift, interleaved
    # but disjoint rows, scalar destroyed before last use, future reduction input.
    for fields in [dict(dst=0), dict(dst=32), dict(dst=0, a=1), dict(dst=1),
                   dict(dst=0, a=0, b=4096, cols=2048),
                   dict(rows=4, dst=8, sa=16, ds=16, b=128),
                   dict(rows=3, dst=0, sa=0), dict(dst=32, mode=I.B_ROW),
                   dict(dst=25, mode=I.B_ROW), dict(dst=32, mode=I.B_COL, rows=2),
                   dict(fn=I.V_RSSQ, rows=3, dst=8, ds=1),
                   dict(fn=I.V_RSUM, rows=3, dst=0, ds=1)]:
        yield make(**fields)
    rng = random.Random(623)
    for _ in range(384):
        yield make(fn=rng.choice(FUNCS), dst=rng.randrange(48), a=rng.randrange(48),
                   b=rng.randrange(48), rows=rng.randint(1, 5), cols=rng.randint(1, 17),
                   ds=rng.randrange(24), sa=rng.randrange(24), sb=rng.randrange(24),
                   mode=rng.randrange(4))


if __name__ == "__main__":
    vectors = list(cases())
    with open("checks.txt", "w", encoding="ascii") as out:
        print(len(vectors), file=out)
        for bits, status, addresses in vectors:
            print(bits, status, len(addresses), *addresses, file=out)
    print("Verified case counts by expected status", Counter(case[1] for case in vectors))
