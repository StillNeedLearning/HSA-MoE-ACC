"""Spec T4: consume XSim QST bytes with the ISA MM after a software window wraps."""
import argparse
import csv
from pathlib import Path

import numpy as np

if __package__:
    from .compare_quant_runs import Config, I, Machine, ROOT
    from .quant_golden import qst
    from .run_quant import simulate, verify
else:
    from compare_quant_runs import Config, I, Machine, ROOT
    from quant_golden import qst
    from run_quant import simulate, verify


def replay(out, bindir):
    out.mkdir(exist_ok=True, parents=True)
    cfg = Config(D=128, MCOLS=4, ACT_ROWS=16, ACT_BLOCKS=128, PAIR=True,
                 TMEM_WORDS=32768, DRAM_BYTES=1 << 20)
    tmem = np.zeros(cfg.TMEM_WORDS, "f")
    image = np.full(cfg.DRAM_BYTES, 0xa5, "u1")
    cmds, cases, probes = [], [], []
    # 128-slot test layout only. Software supplies the wrapped addresses.
    # All rows hit 127 exactly before scaling, so dot products are exact integers.
    for i, pos in enumerate((0, 127, 128)):
        slot = pos % 128
        for kind in ("K", "V"):
            k = kind == "K"
            src = len(cases)*128
            x = tmem[src:src+128]
            x[:] = np.arange(128)-64
            x[0], x[-1] = (5, -7, 11)[i], 127
            if k:
                x *= 1 << i  # exercise both code and scale replacement
            dst = 32768 + slot*128 if k else 49152 + slot
            sdst = (65536 if k else 66048) + slot*4
            drs, es = (128, 1) if k else (1, 128)
            store = I.qst(src, dst, sdst, 1, 1, 128, drs, es, row=True)
            cmds.extend([store.op | store.flags << 8, *store.w, 1])
            qst(x, image, dst=dst, sdst=sdst, drs=drs, es=es)
            addresses = [dst+es*j for j in range(128)] + list(range(sdst, sdst+4))
            cases.append((f"{kind} pos {pos} slot {slot}", {a: int(image[a]) for a in addresses}))
            # A one-hot ACT row selects K[0] or the V column at the current slot.
            # K uses the stored per-row scale. V rows deliberately have unit scale.
            query = 1024 + src
            tmem[query + (0 if k else slot)] = 127
            mm = I.mm(dst if k else 49152, sdst if k else 0, 4096, 1 if k else 128,
                      1, 128, 128, 1, 0, 4, rsc=k, unit=not k)
            probes.append((query, store, mm, (x[:1] if k else x)*127))

    np.savetxt(out/"inputs.mem", tmem.view("<u4"), fmt="%08x")
    np.savetxt(out/"commands.mem", [len(cases), *cmds]+[0]*(1023-len(cmds)), fmt="%08x")
    simulate(out, True, bindir, len(cases), True)
    summary = verify(out, True, cases, hsa=True, make_html=False)
    image.fill(0xa5)
    base = 1 << 18
    image[base:base+tmem.nbytes] = tmem.view("u1")
    load = I.ld(base, 0, len(tmem))
    reference = Machine(cfg, [[load, I.halt()]], [image.copy()]).run()
    with (out/"qst.csv").open() as src:
        stores = list(csv.DictReader(src))
    with (out/"consumer.csv").open("w", newline="") as log:
        writer = csv.writer(log)
        writer.writerow(["case", "command", "done_ns", "mm_outputs", "expected_0", "rtl_bytes_mm_0"])
        for n, (query, store, mm, expected) in enumerate(probes, 1):
            act = I.qact(query, 1, 0, 1, 128, row=True)
            # The reference program puts MM immediately after QST.
            reference.load([[act, store, mm, I.halt()]]).run()
            # Independently fold only writes accepted from RTL, retaining previous slots.
            for entry in stores:
                if int(entry["case"]) != n:
                    continue
                addr = 4*int(entry["word_addr"])
                data = int(entry["data"], 16)
                for lane in range(4):
                    if int(entry["mask"], 16) & (1 << lane):
                        image[addr+lane] = (data >> (8*lane)) & 255
            np.testing.assert_array_equal(image, reference.slices[0].dram)
            reader = Machine(cfg, [[load, act, mm, I.halt()]], [image.copy()]).run()
            for state in (reference.slices[0], reader.slices[0]):
                got = state.tget(4096+np.arange(len(expected)))
                np.testing.assert_array_equal(got.view("u4"), expected.view("u4"),
                                              err_msg=cases[n-1][0])
            writer.writerow([n, cases[n-1][0], summary[n-1]["done_sample_ns"],
                             len(got), expected[0], got[0]])
    print(f"PASS QST wrap and ISA MM reads: {out/'consumer.csv'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT/"output/preflight/qst-window")
    parser.add_argument("--bin", type=Path, default=Path("D:/Xilinx/Vivado/2018.3/bin"))
    args = parser.parse_args()
    replay(args.out.resolve(), args.bin.resolve())
