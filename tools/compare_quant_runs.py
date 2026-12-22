"""Compare common XSim transactions and replay the joint B trace against the ISA."""
import argparse
import csv
from itertools import groupby
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "third_party/opentpu"))
from opentpu import Config, isa as I
from opentpu.isasim import Machine


def load_isa_inputs(directory):
    """Load the same 32K-word TMEM image and commands used by the B testbench."""
    def words(name):
        return [int(line, 16) for line in (directory/name).read_text().splitlines()]
    mem = np.array(words("inputs.mem"), dtype="<u4")
    raw = words("commands.mem")
    if len(mem) != 32768 or len(raw) != 1024 or raw[0] != 26:
        raise ValueError("Unexpected B test vector dimensions")
    # Each record ends with the testbench-only stall flag.
    commands = [I.Instr(raw[p] & 255, flags=raw[p] >> 8, w=raw[p+1:p+8])
                for p in range(1, 1 + 9*raw[0], 9)]
    image = np.full(1 << 20, 0xA5, dtype=np.uint8)
    base = 1 << 18  # staging region outside the test's QST destinations
    image[base:base+mem.nbytes] = mem.view("u1")
    cfg = Config(D=128, MCOLS=4, ACT_ROWS=16, ACT_BLOCKS=128, PAIR=True,
                 TMEM_WORDS=len(mem), DRAM_BYTES=len(image))
    machine = Machine(cfg, [[I.ld(base, 0, len(mem)), I.halt()]], [image.copy()]).run()
    return machine, commands, image


def compare_isa(directory):
    machine, commands, image = load_isa_inputs(directory)
    state = machine.slices[0]
    streams = {}
    for name in ("readback", "qst"):
        streams[name] = [[] for _ in commands]
        with (directory/(name + ".csv")).open(encoding="utf-8-sig") as src:
            for entry in csv.DictReader(src):
                number = int(entry["case"])
                if not 1 <= number <= len(commands):
                    raise ValueError(f"{name}: unexpected case {number}")
                streams[name][number-1].append(entry)

    blocks = nbytes = 0
    for n, (inst, reads, stores) in enumerate(zip(commands, streams["readback"], streams["qst"]), 1):
        with np.errstate(all="ignore"):
            machine.load([[inst, I.halt()]]).run()
        if inst.op == I.QACT and not stores:
            shape = inst.w[1]
            rows = (shape & 255) * (2 if inst.flags & 8 else 1)
            ab = (shape >> 8) & 255
            expected = {(r, b) for r in range(rows) for b in range(ab, ab+(shape >> 16))}
            for e in reads:
                r, b = int(e["row"]), int(e["block"])
                if (r, b) not in expected:
                    raise ValueError(f"case {n}: duplicate or unexpected ACT block {(r, b)}")
                expected.remove((r, b))
                scale = state.ascale[r, b].tobytes() + state.adoff[r, b].tobytes()
                if (bytes.fromhex(e["data"])[::-1] != state.act[r, b*128:(b+1)*128].tobytes()
                        or bytes.fromhex(e["scale"])[::-1] != scale):
                    raise ValueError(f"case {n}: ISA mismatch at ACT block {(r, b)}")
                blocks += 1
            if expected:
                raise ValueError(f"case {n}: missing {len(expected)} ACT blocks")
        elif inst.op == I.QST and stores and not reads:
            seen = set()
            for e in stores:
                mask, word = int(e["mask"], 16), int(e["data"], 16)
                if not 0 < mask <= 15:
                    raise ValueError(f"case {n}: invalid byte mask {mask}")
                for lane in range(4):
                    if mask & (1 << lane):
                        address = 4*int(e["word_addr"]) + lane
                        if address in seen or not 0 <= address < len(image):
                            raise ValueError(f"case {n}: repeated or invalid QST byte {address}")
                        seen.add(address)
                        image[address] = (word >> (8*lane)) & 255
            nbytes += len(seen)
        else:
            raise ValueError(f"case {n}: wrong or missing output stream")
        if not np.array_equal(image, state.dram):
            address = int(np.flatnonzero(image != state.dram)[0])
            raise ValueError(f"case {n}: ISA mismatch at DDR byte {address:#x}")
    print(f"PASS joint B vs ISA: {len(commands)} commands, {blocks} ACT blocks, {nbytes} QST bytes")


def transactions(directory, name, last_case):
    with (directory / (name + ".csv")).open(encoding="utf-8-sig") as src:
        for r in csv.DictReader(src):
            if int(r["case"]) > last_case:
                continue
            # Scale payload outside a strobe and bytes outside SW_BE are don't-care.
            if r.get("swe") == "0":
                for k in ("srow", "block", "scale"):
                    del r[k]
            if name == "qst":
                mask = int(r["mask"], 16)
                word = int(r["data"], 16)
                r["data"] = tuple((word >> (8*i)) & 255 for i in range(4) if mask & (1 << i))
            if name == "tmem":
                for port in ("q", "q2", "q3"):
                    mask = int(r[port+"_mask"], 16)
                    word = r[port+"_addr"]
                    r[port+"_addr"] = tuple(int(word[-8*(i+1):len(word)-8*i], 16)
                                            for i in range(8) if mask & (1 << i))
            yield {k: v for k, v in r.items() if k not in ("ns", "sample_ns")}


def compare(root, left, right, name, last_case):
    a, b = [list(transactions(root/d, name, last_case)) for d in (left, right)]
    if not a or len(a) != len(b):
        raise ValueError(f"{left}/{right} {name} counts {len(a)}, {len(b)}")
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            raise ValueError(f"{left}/{right} {name} transaction {i}: {x} != {y}")
    print(f"PASS {left} vs {right}: {len(a)} {name} transactions")


def check_schedule(rows, stores, seed):
    """Reconstruct the grant stimulus and all outstanding deadlines independently."""
    def advance(x):
        return ((x << 1) & 0xffff) | ((x & 0xb400).bit_count() & 1)

    start = int(rows[0]["ns"])
    if rows[0]["start"] != "1" or rows[0]["rdy"] != "1":
        raise ValueError("missing initial handshake")
    bus = ack = seed
    deadline = start - 10
    done = None
    delays = []
    accepted = []
    for i, row in enumerate(rows):
        t = int(row["ns"])
        if t != start+10*i or (i and row["start"] != "0"):
            raise ValueError(f"{t} ns: missing cycle or repeated start")
        if i:
            if int(row["allow_read"]) != bool(bus & 3) or int(row["allow_sw"]) != bool(bus & 128):
                raise ValueError(f"{t} ns: readiness differs from seed")
            bus = advance(bus)
        if int(row["accepted"]) != (row["a_req"] == "1" and row["allow_sw"] == "1"):
            raise ValueError(f"{t} ns: missing or spurious write acceptance")
        if row["accepted"] == "1":
            delay = 1 + (ack & 31)
            if int(row["ack_delay"]) != delay:
                raise ValueError(f"{t} ns: invalid write acceptance or delay")
            ack = advance(ack)
            delays.append(delay)
            accepted.append(t)
            deadline = max(deadline, t + 10*delay)
        elif row["accepted"] != "0" or row["ack_delay"] != "0":
            raise ValueError(f"{t} ns: invalid idle beat")
        if int(row["wr_idle"]) != (t > deadline):
            raise ValueError(f"{t} ns: wrong global idle, pending through {deadline} ns")
        if row["done"] == "1":
            if done is not None or t <= deadline or row["a_req"] != "0":
                raise ValueError(f"{t} ns: duplicate or early done")
            done = t
    if accepted != stores or done is None or (accepted and done <= deadline):
        raise ValueError("missing completion, write mismatch or completion before drain")
    return (done-start)//10, (deadline+10-accepted[-1])//10 if accepted else "", delays


def check_reads(rows, reads):
    """Each granted Q/Q2/Q3 group must have exactly one record at that edge."""
    grants = []
    for r in rows:
        if r["reading"] not in ("0", "1") or r["gnt"] not in ("0", "1"):
            raise ValueError(f"{r['ns']} ns: unknown read request or grant")
        if r["reading"] == "1" and r["gnt"] == "1":
            if r["allow_read"] != "1":
                raise ValueError(f"{r['ns']} ns: TMEM read without permission")
            grants.append((int(r["ns"]), int(r["t_ren"], 16)))
    if reads != grants:
        raise ValueError("TMEM group time or source mask differs from grant log")


def compare_pair(root, seed):
    """Check all paired traces, including the relative stimuli and mask-qualified reads."""
    results = {}
    for unit in ("opentpu", "hsa"):
        out = root/unit
        log = (out/"xsim.txt").read_text(errors="replace").splitlines()
        if f"PAIRED seed={seed}" not in log or "QUANT_COMPLETE cases=26" not in log:
            raise ValueError(f"{unit}: missing replay markers")
        if int((out/"commands.mem").read_text().splitlines()[-1], 16) != seed:
            raise ValueError(f"{unit}: wrong seed in command file")
        writes = {n: [] for n in range(1, 27)}
        with (out/"qst.csv").open() as src:
            for entry in csv.DictReader(src):
                writes[int(entry["case"])].append(int(entry["ns"]))
        reads = {n: [] for n in range(1, 27)}
        with (out/"tmem.csv").open() as src:
            for entry in csv.DictReader(src):
                masks = [int(entry[k+"_mask"], 16) for k in ("q", "q2", "q3")]
                if not any(masks) or masks[0] > 255 or masks[1] > 255 or masks[2] > 1:
                    raise ValueError(f"{unit}: bad TMEM masks at {entry['ns']} ns")
                reads[int(entry["case"])].append((int(entry["ns"]), masks[0]))
        metrics = {}
        with (out/"cycles.csv").open() as src:
            for case, rows in groupby(csv.DictReader(src), key=lambda r: int(r["case"])):
                if case != len(metrics)+1:
                    raise ValueError(f"{unit}: unexpected case {case}")
                try:
                    samples = list(rows)
                    check_reads(samples, reads[case])
                    metrics[case] = check_schedule(samples, writes[case], seed)
                except ValueError as exc:
                    raise ValueError(f"{unit} case {case}: {exc}") from exc
        if len(metrics) != 26:
            raise ValueError(f"{unit}: incomplete replay")
        results[unit] = metrics
    for name in ("inputs.mem", "commands.mem"):
        if (root/"opentpu"/name).read_bytes() != (root/"hsa"/name).read_bytes():
            raise ValueError(f"Different {name} files")
    for stream in ("tmem", "writes", "readback", "qst"):
        compare(root, "opentpu", "hsa", stream, 26)
    compare_isa(root/"hsa")
    delays = [d for _, _, ds in results["hsa"].values() for d in ds]
    with (root/"comparison.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["case", "seed", "opentpu_cycles", "hsa_cycles", "qst_writes",
                         "opentpu_last_to_idle", "hsa_last_to_idle"])
        for n, (cycles, idle, ds) in results["hsa"].items():
            orig, orig_idle, orig_ds = results["opentpu"][n]
            if ds != orig_ds:
                raise ValueError(f"case {n}: delays differ")
            writer.writerow([n, hex(seed), orig, cycles, len(ds), orig_idle, idle])
    print(f"PASS paired 0x{seed:04x}: {len(delays)} writes, {len(set(delays))} delays "
          f"({min(delays)}..{max(delays)} cycles), {root/'comparison.csv'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT/"output")
    parser.add_argument("--paired", type=lambda s: int(s, 0), metavar="SEED")
    args = parser.parse_args()
    root = args.out
    if args.paired is not None:
        compare_pair(root/f"paired-{args.paired:04x}", args.paired)
        return
    for unit, count in (("actram", 46), ("hsa-actram", 86), ("quant", 14),
                        ("quant-actram", 11), ("hsa-quant", 26), ("hsa-quant-actram", 26)):
        marker = f"ACTRAM_PASS checks={count}" if "quant" not in unit else f"QUANT_COMPLETE cases={count}"
        if marker not in (root/unit/"xsim.txt").read_text(errors="replace").splitlines():
            raise ValueError(f"{unit} missing completion marker {marker}")
    compare(root, "actram", "hsa-actram", "readback", 9)
    for stream in ("writes", "qst"):
        compare(root, "quant", "hsa-quant", stream, 14)
        compare(root, "hsa-quant", "hsa-quant-actram", stream, 26)
    compare(root, "quant-actram", "hsa-quant-actram", "writes", 11)
    compare(root, "quant-actram", "hsa-quant-actram", "readback", 11)
    compare_isa(root/"hsa-quant-actram")


if __name__ == "__main__":
    main()
