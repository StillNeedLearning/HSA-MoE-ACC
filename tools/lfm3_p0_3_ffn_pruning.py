"""P0-3 structured pruning with frozen A1 probes and legacy ZCU102 compilation."""

import csv
import json
import math
import struct
import sys
from dataclasses import replace
from pathlib import Path

import torch
from torch.nn import functional as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import lfm3_p0_1_sensitivity as a1  # noqa: E402
from boards.zcu102 import lfm3_opentpu_baseline as legacy  # noqa: E402

board, gpu, DATA = a1.board, a1.gpu, a1.DATA
A1 = ROOT / "output/lfm3-p0-1-sensitivity-20261223T080659982353Z"
WIKI = ROOT / "third_party/opentpu/tools/offload/sessions/wiki1.txt"
WIDTHS = (7680, 6912, 6144)
RULES = ("norm", "activation")
GATES = dict(top1=0.95, ppl_ratio=1.05, intent=10, low_battery="good")
need = board.need


def aligned(n):
    need(n in WIDTHS and n % 768 == 0, "unsupported FFN width")
    return n // 768


def select(weights, keep):
    w1, w3, w2 = weights
    return w1.index_select(0, keep), w3.index_select(0, keep), w2.index_select(1, keep)


def equivalent(weights, keep, x):
    def apply(w):
        gate, up, down = w
        return F.linear(F.silu(F.linear(x, gate)) * F.linear(x, up), down)

    mask = torch.ones(weights[0].shape[0], dtype=torch.bool, device=x.device)
    mask[keep] = False
    zero = [v.clone() for v in weights]
    zero[0][mask] = 0
    zero[1][mask] = 0
    zero[2][:, mask] = 0
    full, small = apply(zero), apply(select(weights, keep))
    torch.testing.assert_close(full, small, atol=1e-10, rtol=1e-10)
    return float((full - small).abs().max())


def calibrate(model, mats, probes):
    sums = [torch.zeros(7680, device="cuda") for _ in range(24)]
    samples = []

    def accumulate(i, x):
        sums[i].add_(x.float().square().sum((0, 1)))

    hooks = [
        mats[f"{i}.w2"][-1].register_forward_pre_hook(lambda m, args, i=i: accumulate(i, args[0]))
        for i in range(24)
    ]
    hooks.append(
        mats["2.w1"][-1].register_forward_pre_hook(lambda m, args: samples.append(args[0][0, :4].clone()))
    )
    for ids in probes:
        model(torch.tensor([ids], device="cuda"))
    for hook in hooks:
        hook.remove()
    order = {r: [] for r in RULES}
    checks = {}
    for i in range(24):
        w = [mats[f"{i}.{n}"][-1].weight for n in ("w1", "w3", "w2")]
        g, u, d = [v.float().square().sum(axis) for v, axis in zip(w, [1, 1, 0])]
        scores = [(g + u + d).sqrt(), (sums[i] / sum(map(len, probes))).sqrt() * d.sqrt()]
        for rule, score in zip(RULES, scores):
            need(bool(torch.isfinite(score).all()), "invalid ranking")
            idx = torch.argsort(score, descending=True, stable=True)
            order[rule].append(idx.tolist())
            if i == 2:
                for width in WIDTHS[1:]:
                    checks[f"{rule}-{width}"] = equivalent(
                        [v.double() for v in w], idx[:width].sort().values, samples[0].double()
                    )
    return order, checks


def plans():
    with (A1 / "heatmap.csv").open(encoding="utf8") as stream:
        rows = list(csv.DictReader(stream))

    def sensitivity(i):
        values = [1 - float(r["cos"]) for r in rows if int(r["layer"]) == i and r["op"] == "FFN"]
        need(len(values) == 3, "missing A1 rows")
        return sum(values) / 3

    light = sorted(range(2, 22), key=sensitivity)[:10]
    yield "base", "norm", [7680] * 24
    for width in WIDTHS[1:]:
        for rule in RULES:
            yield f"{rule}-{width}", rule, [width] * 24
    yield "selective", "activation", [6912 if i in light else 7680 for i in range(24)]


def quantized(w, fmt):
    y = torch.empty_like(w)
    for src, dst in zip(w.split(512), y.split(512)):
        dst.copy_(a1.qdq(src, fmt))
    return y


def install(mats, original, order, widths, mixed, cache):
    # Row-wise selection commutes with quantization for gate/up only.
    for k, (i, n, _, layer) in mats.items():
        idx = torch.tensor(sorted(order[i][: widths[i]]), device="cuda")
        w = original[k]
        if mixed and n != "w2":
            if k not in cache:
                fmt = "int8" if n in a1.ATTN else "fp4"
                cache[k] = quantized(w.cuda(), fmt).cpu()
            w = cache[k]
        w = w.cuda()
        if n in a1.FFN:
            w = w.index_select(1 if n == "w2" else 0, idx)
        if mixed and n == "w2":
            w = quantized(w, "fp4")
        layer.weight.data = w
        layer.out_features, layer.in_features = w.shape


def perplexity(model, ids):
    states = []
    h = model.layers[-1].register_forward_hook(lambda mod, args, y: states.append(y))
    x = torch.tensor([ids], device="cuda")
    model(x[:, :-1])
    h.remove()
    z = F.linear(model.embedding_norm(states[0]), model.embed_tokens.weight).float()
    return math.exp(F.cross_entropy(z[0], x[0, 1:]).item())


@torch.no_grad()
def evaluate(out):
    b = gpu.LFM3GPUBackend()
    m = board.load(DATA / "manifest.json")
    tb = board.GPU / "tb-constrained.jsonl"
    board.need(
        board.sha(tb) == m["gpu_reference_sha256"] and m["frozen"]["commit"] == board.PIN, "freeze"
    )
    board.need(b.source["files_sha256"]["model.safetensors"] == m["weights_sha256"], "model")
    for name, digest in m["files"].items():
        if name.endswith((".py", ".json")):
            board.need(board.sha(DATA / name) == digest, name)
    suite = {
        r["case_id"]: r["response"]["backend_metrics"]["prompt_token_ids"]
        for r in map(json.loads, tb.read_text(encoding="utf8").splitlines())
    }
    probes = board.load(A1 / "report.json")["probes"]
    need(
        list(map(len, probes)) == [16, 64, 128, 256, 384]
        and all(p == m["shared_prefix_ids"][: len(p)] for p in probes[1:]),
        "A1 probes",
    )
    pieces = {int(k): bytes.fromhex(v) for k, v in board.load(DATA / "pieces.json").items()}
    gs = [board.Grammar(x, pieces, m["eos_ids"]) for x in board.load(DATA / "grammars.json")]
    scorer = board.official(DATA)
    ids = m["subvocab_ids"]
    model = b.model
    dtype = torch.bfloat16
    head = model.embed_tokens.weight[ids]
    h8 = a1.qdq(head, "int8").to(dtype)
    hidden = []
    model.embedding_norm.register_forward_hook(lambda mod, args, y: hidden.append(y))

    def forward(seq, cache=None):
        hidden.clear()
        y = model(torch.tensor([seq], device="cuda"), past_key_values=cache)
        return y.logits[0, -1], y.past_key_values

    def accept(bf):
        pred = {}
        cases = {}
        for item in m["cases"]:
            case = item["case"]
            g = gs[item["grammar_index"]]
            state = g.start
            seq = item["prompt_ids"]
            board.need(seq == suite[case["id"]], "prompt")
            tokens = []
            cache = None
            finish = "length"
            trace = []
            for _ in range(m["max_new_tokens"]):
                _, cache = forward(seq, cache)
                z = torch.nn.functional.linear(hidden[-1], head if bf else h8).flatten().float().tolist()
                options = g.allowed(state)
                choices = sorted(options, key=lambda t: (-z[ids.index(t)], t))
                token = choices[0]
                if case["id"] == "TB-021":
                    trace.append([[t, z[ids.index(t)]] for t in choices[:3]])
                if token in g.eos:
                    finish = "stop"
                    break
                tokens.append(token)
                state = options[token]
                seq = [token]
            raw = b"".join(pieces[t] for t in tokens).decode()
            status, decision = board.grade(*scorer, case, raw, finish)
            cases[case["id"]] = dict(status=status, decision=decision, text=raw, trace=trace)
        for key, seq in suite.items():
            pred[key] = forward(seq)[0].argmax().item()
        return dict(
            pred=pred,
            cases=cases,
            matched=sum(v["status"] in ("good", "refused") for v in cases.values()),
        )

    mats = dict(a1.matrices(model, b.config["layer_types"]))
    wiki = b.tokenizer.encode(WIKI.read_text(encoding="utf8").strip(), add_special_tokens=False)
    order, checks = calibrate(model, mats, probes)
    indices = {
        name: [sorted(order[rule][i][:width]) for i, width in enumerate(widths)]
        for name, rule, widths in plans()
    }
    board.save(out / "indices.json", dict(order=order, keep=indices))
    report = dict(
        schema="lfm3-p0-3-v1",
        environment=b.environment,
        source=b.source,
        gates=GATES,
        probes=probes,
        checks=checks,
        quant_check=a1.check(mats["2.w2"][-1].weight[:8]),
        wiki_sha256=board.sha(WIKI),
        targets=len(wiki) - 1,
        tb_sha256=board.sha(tb),
        manifest_sha256=board.sha(DATA / "manifest.json"),
        heatmap_sha256=board.sha(A1 / "heatmap.csv"),
        indices_sha256=board.sha(out / "indices.json"),
        runs={},
    )
    print("calibrated", checks, len(wiki), flush=True)
    original = {k: v[-1].weight.cpu() for k, v in mats.items()}
    cache = {}
    runs = report["runs"]
    for name, rule, widths in plans():
        for mixed in (False, True):
            key = name + ("/mixed-attn" if mixed else "/BF16")
            print("starting", key, flush=True)
            install(mats, original, order[rule], widths, mixed, cache)
            result = accept(not mixed)
            runs[key] = result
            ref = runs["base/BF16"]
            result.update(
                widths=widths, ppl=perplexity(model, wiki), rule=rule if name != "base" else None
            )
            result["agree"] = sum(v == ref["pred"][k] for k, v in result["pred"].items())
            result["pass_gate"] = passed(result, ref)
            print(
                key,
                result["agree"],
                result["matched"],
                result["ppl"],
                result["cases"]["TB-021"]["status"],
                flush=True,
            )
            board.save(out / "quality.json", report)


def passed(r, ref):
    return (
        r["agree"] / 240 >= GATES["top1"]
        and r["matched"] >= GATES["intent"]
        and r["ppl"] <= ref["ppl"] * GATES["ppl_ratio"]
        and r["cases"]["TB-021"]["status"] == GATES["low_battery"]
    )


TARGET = ROOT / "configs/zcu102-qwen3-d128.toml"


def inspect_program(program, chunk, blocks):
    """Expand immediate nested loops. Count the LOOP issue once per entry."""
    from opentpu import isa

    stack = []
    dynamic = 0
    peak = 0
    down = up = macs = 0
    loops = []
    for pc, ins in enumerate(program):
        while stack and stack[-1][0] < pc:
            stack.pop()
        mult = math.prod(x[1] for x in stack)
        dynamic += mult
        if ins.op == isa.LOOP:
            size, count = ins.w[:2]
            need(ins.ra == 0 and pc + size < len(program) and count > 0, "runtime or invalid LOOP")
            stack.append((pc + size, count))
            loops.append(dict(pc=pc, body=size, count=count, entered=mult))
        elif ins.op == isa.MM:
            n = ins.w[3] & 65535
            k = ((ins.w[3] >> 16) & 255) * 128
            batch = (ins.w[5] >> 16) & 255
            macs += n * k * batch * mult
            if (n, k) in ((2048, chunk), (chunk, 2048)):
                need((ins.flags >> 4) & 3 == isa.W4F and batch == 1, "FFN format")
                if n == 2048:
                    down += mult
                else:
                    up += mult
        elif ins.op == isa.QACT:
            desc = ins.w[1]
            peak = max(peak, ((desc >> 8) & 255) + (desc >> 16))
    need(down == blocks * 24 and up == 2 * down, "FFN dynamic MM mismatch")
    inner = [
        v
        for v in loops
        if any(
            x.op == isa.MM and x.w[3] & 65535 == 2048 and (x.w[3] >> 16) & 255 == chunk // 128
            for x in program[v["pc"]+1:v["pc"]+1+v["body"]]
        )
        and not any(x.op == isa.LOOP for x in program[v["pc"]+1:v["pc"]+1+v["body"]])
    ]
    need(sum(v["entered"] for v in inner) == 24, "FFN LOOP coverage")
    reps = {v["count"] for v in inner}
    need(len(reps) == 1 and 2 * next(iter(reps)) in (blocks - 2, blocks - 3), "unexpected pipelining")
    return dict(
        static=len(program),
        dynamic=dynamic,
        loops=loops,
        inner_reps=next(iter(reps)),
        down_mm=down,
        gate_up_mm=up,
        all_mm_macs=macs,
        act_high_water=peak,
    )


def compile_width(width, out=None, positions=(16,)):
    blocks = aligned(width)
    arch = replace(legacy.Architecture.read(gpu.MODEL / "config.json"), ffn=width)
    u, Image = legacy.make_types(arch)
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    image = Image(cfg, "mixed-subvocab", 1024, 512)
    need(image.f_loc == width and image.dchunk == 768, "unexpected physical padding")
    macs = 512 * arch.hidden
    offsets = []
    for i, kind in enumerate(image.spec.kinds):
        layout = image.layouts[image.lf[i]]
        parts = layout.lofs[kind]["wd"]
        need(len(parts) == blocks and layout.dchunk == 768, "down layout")
        need(image.mats[kind]["wg"] == image.mats[kind]["wu"] == (width, 2048), "gate/up layout")
        offsets.append(
            dict(
                base=image._off(i).const,
                kind=kind,
                matrices={n: layout.lofs[kind][n] for n in ("wg", "wu", "wd")},
            )
        )
        macs += sum(n * k for n, k in image.mats[kind].values()) + arch.hidden * width
        if kind == "attn":
            macs += arch.hidden * arch.n_q
    gate = u.quant.grp_bytes(width, 2048, "fp4", 128, 1)
    down = u.quant.grp_bytes(2048, 768, "fp4", 128, 1)
    code, scale = [24 * (2 * g + blocks * d) for g, d in zip(gate, down)]
    programs = {}
    for pos in positions:
        program = image.compile(pos)
        legacy.check_limits(image.nbytes, len(program))
        stats = inspect_program(program, image.dchunk, blocks)
        need(stats["act_high_water"] <= cfg.ACT_BLOCKS, "ACT overflow")
        raw = u.np.asarray([x.encode() for x in program], dtype="<u4").tobytes()
        need(len(raw) == 32 * len(program), "instruction size")
        if out:
            path = out / f"mixed-{width}-p{pos}.bin"
            path.write_bytes(raw)
            stats.update(file=path.name, sha256=board.sha(path))
        programs[str(pos)] = stats
    return dict(
        width=width,
        chunk=image.dchunk,
        blocks=blocks,
        padding=image.f_loc - width,
        ddr=image.nbytes,
        ffn_code=code,
        ffn_scale=scale,
        ffn_mac=3 * 24 * 2048 * width,
        matrix_mac=macs,
        matrix_bytes=legacy.logical_matrix_traffic(image)["subset_total_matrix_bytes"],
        positions=programs,
        offsets=offsets,
    )


def compile_all(out):
    need(legacy.subset_ids() == board.load(DATA / "manifest.json")["subvocab_ids"], "subvocab order")
    data = {str(w): compile_width(w, out, (0, 6, 15, 16, 255, 256, 1023)) for w in WIDTHS}
    for w, x in data.items():
        p = x["positions"]["16"]
        print(
            w,
            x["blocks"],
            x["ddr"],
            x["matrix_bytes"],
            p["static"],
            p["dynamic"],
            p["inner_reps"],
            flush=True,
        )
    board.save(out / "compile.json", data)


def validate(r):
    need(r["schema"] == "lfm3-p0-3-v1" and r["gates"] == GATES, "schema")
    need(len(r["checks"]) == 4 and max(r["checks"].values()) <= 1e-10, "equivalence")
    runs = r["runs"]
    need(len(runs) == 12, "incomplete ablations")
    ref = runs["base/BF16"]
    for name, _, widths in plans():
        for mode in ("BF16", "mixed-attn"):
            x = runs[name + "/" + mode]
            need(
                x["widths"] == widths
                and len(x["pred"]) == 240
                and x["pred"].keys() == ref["pred"].keys()
                and len(x["cases"]) == 12,
                "coverage",
            )
            need(x["agree"] == sum(t == ref["pred"][k] for k, t in x["pred"].items()), "agreement")
            need(
                x["matched"] == sum(c["status"] in ("good", "refused") for c in x["cases"].values()),
                "grade",
            )
            need(x["ppl"] > 0 and x["pass_gate"] == passed(x, ref), "quality")
    for width in WIDTHS:
        x = r["compile"][str(width)]
        need(x["blocks"] == aligned(width) and x["padding"] == 0 and x["ddr"] <= legacy.LIMIT, "geometry")
        need(set(x["positions"]) == {"0", "6", "15", "16", "255", "256", "1023"}, "positions")
        need(all(p["down_mm"] == 24 * x["blocks"] for p in x["positions"].values()), "MM count")
    json.dumps(r, allow_nan=False)


def verify_binary(path, program, blocks):
    """Independently expand the encoded program and check each accumulator reset."""
    from opentpu import isa

    def expand(code):
        j = 0
        while j < len(code):
            ins = code[j]
            yield ins
            if ins.op == isa.LOOP:
                size, count = ins.w[:2]
                need(ins.ra == 0 and j + size < len(code), "loop bounds")
                body = code[j+1:j+1+size]
                for _ in range(count):
                    yield from expand(body)
                j += size
            j += 1

    words = struct.iter_unpack("<8I", path.read_bytes())
    seq = list(expand([isa.Instr.decode(row) for row in words]))
    need(seq[-1].op == isa.HALT and len(seq) == program["dynamic"], "dynamic length")
    down = [i for i in seq if i.op == isa.MM and i.w[3] & 0xffffff == 2048 + (6 << 16)]
    starts = [i for i, x in enumerate(down) if not x.flags & isa.F_ACC]
    need(len(down) == blocks * 24 and starts == list(range(0, len(down), blocks)), "FFN boundaries")
    return [b - a for a, b in zip(starts, starts[1:] + [len(down)])]


def finish(out):
    r = board.load(out / "quality.json")
    r.update(compile=board.load(out / "compile.json"), target_sha256=board.sha(TARGET))
    validate(r)
    need(board.sha(out / "indices.json") == r["indices_sha256"], "indices hash")
    indices = board.load(out / "indices.json")
    for name, rule, widths in plans():
        for i, width in enumerate(widths):
            order = indices["order"][rule][i]
            need(sorted(order) == list(range(7680)), "invalid permutation")
            need(indices["keep"][name][i] == sorted(order[:width]), "selection mismatch")
    for data in r["compile"].values():
        for program in data["positions"].values():
            path = out / program["file"]
            need(path.stat().st_size == 32 * program["static"], "program size")
            need(board.sha(path) == program["sha256"], "binary hash")
            program["decoded_layer_blocks"] = verify_binary(path, program, data["blocks"])
    full, nine = (r["compile"][str(w)] for w in WIDTHS[:2])
    count = r["runs"]["selective/BF16"]["widths"].count(6912)
    r["selective_reference"] = {
        "scope": "sum of layer deltas, not a heterogeneous compile",
        "pruned_layers": count,
        "per_layer": {},
        "savings": {},
    }
    for field in ("matrix_bytes", "matrix_mac", "ffn_code", "ffn_scale"):
        delta, tail = divmod(full[field] - nine[field], 24)
        need(tail == 0, "nonuniform delta")
        r["selective_reference"]["per_layer"][field] = delta
        r["selective_reference"]["savings"][field] = delta * count
    r["a3_required"] = {
        key: not row["pass_gate"] for key, row in r["runs"].items() if not key.startswith("base/")
    }
    board.save(out / "report.json", r)


def main():
    out = ROOT / "output" / ("lfm3-p0-3-ffn-pruning-" + board.stamp())
    out.mkdir()
    print(out, flush=True)
    compile_all(out)
    evaluate(out)
    finish(out)


if __name__ == "__main__":
    main()
