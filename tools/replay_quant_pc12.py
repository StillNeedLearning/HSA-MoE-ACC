"""Rebuild just the first W8 QACT inputs from pinned LFM3 weights and trace."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.request import Request, urlopen

import numpy as np

if __package__:
    from .compare_quant_runs import Config, I, Machine, ROOT
    from .quant_golden import export_qact
    from .run_quant import simulate, verify
else:
    from compare_quant_runs import Config, I, Machine, ROOT
    from quant_golden import export_qact
    from run_quant import simulate, verify


TRACE = "7c1c32dd894022ef216bcf00db4868ea55f1affa"
WEIGHTS = "8a1db8d1217a2d50931d2b2e65038c9b362e2a83"
URL = f"https://huggingface.co/LiquidAI/LFM3-Omni-2B/resolve/{WEIGHTS}/model.safetensors"
# Absolute byte offsets include the 8-byte length and 84864-byte JSON header.
# Row -1 is model.language_model.layers.0.operator_norm.weight.
# Other rows are model.language_model.embed_tokens.weight[token].
HASHES = {
    -1: "26ccec081b5df823f6484ae588bb531ced187c076dcfe9a2aa6527234d494b7d",
    124894: "00e81d4ebe7f65754ea1c5db1f1ada79a2af5b394a95a389107326a0e0ecfcf9",
    124902: "7a198131a4a18fee938553187c456db4ee45d0cc04c5a212cca030702b489602",
    597: "b221ff51ff4aca528d7c2a2c7a2f577ef66be8caf03b021d023f6589e47e7b13",
}


def weight(row, args):
    dest = args.out / "assets" / f"row-{row}.bf16"
    offset = 84872 + (1149744128 if row == -1 else 497492992 + row * 4096)
    if args.weights:
        with args.weights.open("rb") as src:
            src.seek(offset)
            data = src.read(4096)
    elif dest.is_file():
        data = dest.read_bytes()
    elif args.fetch:
        span = f"{offset}-{offset+4095}"
        with urlopen(Request(URL, headers={"Range": f"bytes={span}"}), timeout=45) as src:
            if src.status != 206 or not src.headers.get("Content-Range", "").startswith(f"bytes {span}/"):
                raise ValueError(f"Server did not return byte range {span}")
            data = src.read(4097)
    else:
        raise FileNotFoundError(f"{dest}: supply --weights model.safetensors or --fetch")
    if len(data) != 4096 or hashlib.sha256(data).hexdigest() != HASHES[row]:
        raise ValueError(f"Wrong weight file or damaged slice for row {row} ({WEIGHTS})")
    if args.fetch and not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return (np.frombuffer(data, "<u2").astype("<u4") << 16).view("<f4")


def trace(name):
    path = f"{TRACE}:web/LFM3-Omni-2B-Visual/public/data/{name}.json"
    return json.loads(subprocess.check_output(["git", "show", path], cwd=ROOT))


def replay(args, pos, token, gamma):
    captured = trace(f"p{pos}")
    words = [entry["words"] for entry in captured["static"][:13]]
    regs = captured["dynamic"][12]["regs"]
    if (words[12] != [0x08000021, 22532, 0x100001, 2048, 0, 0, 0, 0]
            or any(regs[str(i)] != 0 for i in range(4))):
        raise ValueError(f"Unexpected PC12 operands at p{pos}")
    program = [I.Instr.decode(w) for w in words]
    inst = program[12]
    emb = weight(token, args)
    cfg = Config(D=128, MCOLS=4, ACT_ROWS=16, ACT_BLOCKS=128, PAIR=True,
                 TMEM_WORDS=32768, DRAM_BYTES=1 << 26)
    # PC4 also loads convolution history. PC6..11 do not consume it.
    dram = np.zeros(cfg.DRAM_BYTES, "u1")
    dram[:emb.nbytes] = emb.view("u1")
    dram[659968:659968+gamma.nbytes] = gamma.view("u1")
    machine = Machine(cfg, [program[:12]+[I.halt()]], [dram]).run()
    state = machine.slices[0]
    tmem = state.tget(np.arange(cfg.TMEM_WORDS))
    x = tmem[inst.w[0]:inst.w[0]+2048]
    ref = emb.astype("d") * gamma / np.sqrt(np.mean(emb.astype("d")**2) + 1e-5)
    np.testing.assert_allclose(x, ref, rtol=1e-5, atol=1e-7)
    out = args.out / f"p{pos}"
    out.mkdir(exist_ok=True, parents=True)
    np.savetxt(out/"inputs.mem", tmem.view("<u4"), fmt="%08x")
    np.savetxt(out/"commands.mem", [1, inst.op | inst.flags << 8, *inst.w, 0]+[0]*1014, fmt="%08x")
    meta = dict(trace=TRACE, weights=WEIGHTS, pos=pos, input_token=token, pc=12,
                words=words[12], regs=regs, tmem_word=inst.w[0], count=len(x),
                profile="B W8", tmem_words=cfg.TMEM_WORDS, act_rows=16, act_blocks=128,
                seed=0, row_factor=None, column_factor=None,
                act_initial="ISA zero, RTL reads only fully overwritten blocks",
                ddr_initial=dict(bytes=len(dram), fill=0, fp32_embedding=0, fp32_gamma=659968),
                source="ISA PC0..11, FP32 embedding and gamma, unused convolution history zeroed")
    (out/"source.json").write_text(json.dumps(meta, indent=2)+"\n", encoding="utf8")
    golden = export_qact(out/"golden", x, dup=True)
    simulate(out, True, args.bin.resolve(), 1, True)
    result, = verify(out, True, [(f"p{pos} PC12 DUP", golden)], hsa=True, make_html=False)
    with (out/"cycles.csv").open() as src:
        groups = [(int(r["t_addr0"]), int(r["t_ren"], 16)) for r in csv.DictReader(src)
                  if r["reading"] == "1" and r["gnt"] == "1"]
    if groups != [(addr, 255) for addr in range(inst.w[0], inst.w[0]+2048, 8)]:
        raise ValueError(f"Unexpected source addresses at p{pos} PC12")
    machine.load([[inst, I.halt()]]).run()
    code_diff = scale_diff = 0
    with (out/"readback.csv").open() as src:
        for r in csv.DictReader(src):
            row, b = int(r["row"]), int(r["block"])
            actual = bytes.fromhex(r["data"])[::-1]
            expect = state.act[row, 128*b:128*(b+1)].tobytes()
            code_diff += sum(a != e for a, e in zip(actual, expect, strict=True))
            scale = state.ascale[row, b].tobytes() + state.adoff[row, b].tobytes()
            scale_diff += bytes.fromhex(r["scale"])[::-1] != scale
    return dict(pos=pos, input_token=token, pc=12, rmsnorm_max_abs=f"{np.max(np.abs(x-ref)):.3g}",
                reads=len(groups), cycles=result["cycles"], blocks=result["blocks"], code_diff=code_diff,
                scale_diff=scale_diff)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT/"output/pc12")
    parser.add_argument("--bin", type=Path, default=Path("D:/Xilinx/Vivado/2018.3/bin"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--weights", type=Path, help="Local model.safetensors at the pinned revision")
    group.add_argument("--fetch", action="store_true", help="Download missing 4 KiB rows only")
    args = parser.parse_args()
    args.out = args.out.resolve()
    tokens = {x["pos"]: x["input_token"] for x in trace("manifest")["steps"]
              if x["pos"] in (0, 15, 16)}
    gamma = weight(-1, args)
    path = args.out/"isa-diff.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        for pos in (0, 15, 16):
            item = replay(args, pos, tokens[pos], gamma)
            if pos == 0:
                writer = csv.DictWriter(file, fieldnames=list(item))
                writer.writeheader()
            writer.writerow(item)
            if item["code_diff"] or item["scale_diff"]:
                raise ValueError(f"ISA mismatch at p{pos}, see {path}")
    print(f"PASS PC12 p0/p15/p16 vs Golden and ISA: {path}")


if __name__ == "__main__":
    main()
