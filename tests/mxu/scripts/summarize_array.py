"""Cross-check pinned campaign results and print Markdown tables (standard library only).

From repo root: python -B tests/mxu/scripts/summarize_array.py output/mxu/array26
The optional --ppa uses sibling R1/R2/R3 and r0ooc/try2 for historical builds.
"""
import argparse
import csv
import json
import re
from pathlib import Path

GROUPS = "upstream basic common singles drain banks".split()
ALL = "r0 r1 r3 r4 k64 k128 f16 f32 fast r5 r6 r7l r7 r8l r8".split()
SUBSET = "r0 r1 r3 r4 r5 r6 r7 r8l r8".split()


def md(header, rows):
    out = [header.split("|")]
    out.append(["---"] * len(out[0]))
    for row in rows:
        assert len(row) == len(out[0]), row
        out.append(row)
    return "\n".join("| " + " | ".join(map(str, r)) + " |" for r in out)


def campaign(a):
    rows = {}
    included = list(ALL)
    if not (a/"wide").is_dir():
        included.remove("k128")
    for folder in GROUPS + (["wide"] if "k128" in included else []) + ["qk0", "extra" if (a/"extra").is_dir() else "shapes"]:
        with (a/folder/"cycles.csv").open() as f:
            for r in csv.DictReader(f):
                k = r["dut"], r["fixture"], r["mode"], int(r["gap"])
                assert k not in rows and int(r["bad"]) == 0
                rows[k] = r
    cases = sorted(x for t, x, m, g in rows if t == "r0" and m == "ideal" and x.startswith("real_"))
    assert len(cases) == 14

    def get(d, x, field="cycles", mode="ideal", gap=0):
        return int(rows[d, x, mode, gap][field])

    def total(d, field="cycles", mode="ideal", gap=0):
        return sum(get(d, x, field, mode, gap) for x in cases)

    def maybe(d, mode, gap):
        return total(d, "cycles", mode, gap) if (d, cases[0], mode, gap) in rows else "—"

    stages, rates, prefill, matrices = [], [], [], []
    for d in included:
        c = total(d)
        stages.append([d.upper(), *(total(d, k) for k in "ctrl load act issue sum_other epi wb".split()), c])
        assert sum(stages[-1][1:-1]) == c and total(d, "mac") == 53584384
        assert total(d, "writes") == 29272 and total(d, "B") == 418193
        assert total(d, "A") == (418065 if d == "r0" else 42025)
        rate = total(d, "mac") / c
        cap = get(d, cases[0], "capacity")
        rates.append([d.upper(), cap, c, f"{rate:.2f}", f"{rate/cap:.2%}", f"{total('r3')/c:.2f}",
                      f"{c/total('r0'):.3f}", maybe(d, "limited", 8), maybe(d, "limited", 16),
                      maybe(d, "pressure", 0)])
        if d in SUBSET:
            prefill.append([d.upper(), *(get(d, f"gate_m{m}") for m in (1, 2, 4, 16))])
    for x in cases:
        m, n, kb, flags = (get("r8", x, f) for f in ("M", "N", "KB", "flags"))
        matrices.append([x[5:], f"{m}×{n}×{kb*128}", f"0x{flags:02x}",
                         *(get(d, x) for d in SUBSET), f"{get('r8',x)/get('r0',x):.2f}"])
    mix = []
    profiles = json.loads((a.parent/"traffic.json").read_text(encoding="utf-8-sig"))
    for p in [0, 15, 16]:
        v = profiles[f"p{p}-reduced"]
        weights = {}
        for k, count in v["shapes_M_N_K"].items():
            op, fmt, flag, shape = k.split()
            assert fmt == "W8"
            x = "real_" + op
            if op == "lmHead":
                x = "real_headTail" if "x5120x" in shape else "real_head"
            elif op == "down" and int(flag, 16) == 2:
                x = "real_downAcc"
            elif op == "qk" and p != 16:
                x = "shape_" + shape
            m, n, kb, flags = (get("r8", x, f) for f in ("M", "N", "KB", "flags"))
            assert x not in weights and shape == f"{m}x{n}x{kb*128}" and int(flag, 16) == flags
            weights[x] = count
        assert sum(weights.values()) == v["dynamic_mm"]
        assert sum(get("r8", x, "mac")*cnt for x, cnt in weights.items()) == v["logical"]["padded_mac"]
        mix.append([f"p{p}", v["static_mm"], v["dynamic_mm"],
                    *(sum(get(d, x)*cnt for x, cnt in weights.items()) for d in SUBSET)])
    heads = "|".join(SUBSET).upper()
    return dict(stage=md("版本|控制|装行等待|ACT 读与捕获|点积发射|归并或其他|后处理|写回|合计", stages),
                rate=md("版本|峰值|理想周期|MAC/拍|利用率|R3/本版|本版/R0|16 B/拍|8 B/拍|随机回压", rates),
                pre=md("版本|M=1|M=2|M=4|M=16", prefill),
                mat=md("样本|M×N×K|flags|" + heads + "|R8/R0", matrices),
                mix=md("位置|静态 MM|动态 MM|" + heads, mix)), {s[0]: s[-1] for s in stages}


def measure(path, keys):
    data = path.read_text(errors="replace")
    return [re.search(r"\| " + re.escape(k) + r"\*? +\| +([\d.]+)", data)[1] for k in keys]


def timing(path):
    return path.read_text(errors="replace").split("WNS(ns)", 1)[1].splitlines()[2].split()


def physical(a, cycles):
    area, perf, slack = [], [], []
    for key in "R0 R1 R2 R3 R4 R5 R6 R6IP R7 R7IP R8L R8 R8IP".split():
        p = a/key
        if key == "R0":
            p = a.parent/"r0ooc/try2"
        if key in ["R1", "R2", "R3"]:
            p = a.parent/key
        assert re.search(r"nets with routing errors\.+\s*:\s*0\s*:", (p/"route_status.rpt").read_text())
        names = ["CLB LUTs", "CLB Registers", "Block RAM Tile", "DSPs"]
        lut, ff, bram, dsp = measure(p/"route_util.rpt", names)
        syn = measure(p/"synth_util.rpt", names)
        t = timing(p/"route_timing.rpt")
        dyn, static, power = measure(p/"power_vectorless.rpt", ["Dynamic (W)", "Device Static (W)", "Total On-Chip Power (W)"])
        area.append([key, "/".join(syn), lut, ff, bram, dsp, dyn, static, power])
        c = cycles["R1" if key == "R2" else key.replace("IP", "")]
        mac = 53584384/c
        perf.append([key, f"{c/1e5:.4f}", f"{mac*.1:.3f}", f"{mac*.2:.3f}", f"{mac*1000/int(lut):.3f}",
                     f"{mac/int(dsp):.3f}", f"{float(dyn)*c/1e5:.3f}"])
        if key == "R0":
            paths = (p/"internal_hold.rpt").read_text(errors="replace")
            hold = re.search(r"(?m)^Slack\s+\([^)]*\)\s*:\s*([+.-]?\d+\.\d+)ns", paths)[1]
        else:
            groups = p/"array_paths.csv"
            if not groups.is_file():
                groups = p/"path_groups.csv"
            with groups.open() as f:
                hold = next(r["slack_ns"] for r in csv.DictReader(f) if r["type"]=="min" and r["group"]=="internal")
        stress = [p/f"stress_{mhz}.rpt" for mhz in (112, 125, 150, 200)]
        slack.append([key, t[0], t[1], t[4], t[5], hold, *(timing(f)[0] if f.exists() else "—" for f in stress)])
    return dict(area=md("版本|综合 LUT/FF/BRAM/DSP|布线 LUT|FF|BRAM36|DSP|动态 W|静态 W|总 W", area),
                perf=md("版本|14 条 ms|GMAC/s|GOP/s|MAC/拍/kLUT|MAC/拍/DSP|动态 mJ", perf),
                slack=md("版本|WNS|TNS|WHS|THS|内部 WHS|112|125|150|200", slack))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--ppa", action="store_true")
    args = parser.parse_args()
    tables, cycles = campaign(args.path)
    if args.ppa:
        tables.update(physical(args.path, cycles))
    print("\n\n".join(tables.values()))
