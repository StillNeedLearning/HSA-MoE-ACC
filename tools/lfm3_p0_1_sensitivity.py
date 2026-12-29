"""P0-1 CUDA weight-only study with frozen M3b scoring."""

import csv
import json
import sys
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "third_party/opentpu")]
from opentpu import fp32, quant  # noqa: E402
from tools import lfm3_gpu_ppa_baseline as gpu  # noqa: E402
from boards.zcu102 import lfm3_board_eval12 as board  # noqa: E402

DATA = ROOT / "output/lfm3-board-eval12-20261222T062015727982Z/payload"
ATTN = {"q_proj", "k_proj", "v_proj", "o_proj", "gate_proj"}
FFN = {"w1", "w2", "w3"}
CONV = {"in_proj", "out_proj"}


def check(x):
    results = {}
    for fmt in ("int8", "fp4"):
        a = x.float().cpu().numpy()
        packed = quant.quantize_mxu(a, fmt, 128)
        ref = quant.dequantize_mxu(*packed, fmt, a.shape[1], 128)
        y = qdq(x, fmt).cpu().numpy()
        np.testing.assert_array_equal(y, ref)
        results[fmt] = dict(elements=y.size, max_abs=float(abs(y - ref).max()))
    return results


def w8(x):
    # Hardware reciprocal, including separate rounded Newton operations.
    a = x.abs().amax(-1)
    top = a.amax(-1, keepdim=True)
    bits = top.view(torch.int32)
    frac = (bits & 0x7FFFFF) | (127 << 23)
    z = frac.view(torch.float32)
    y = (int(fp32.RECIP_MAGIC) - frac).view(torch.float32)
    for _ in range(2):
        y = y * (2 - z * y)
    y = y * (1 - z * y) + y
    inv = torch.ldexp(y, 127 - (bits >> 23))
    inv = torch.where(top == 0, 0.0, inv) * 127
    b = a.view(torch.int32)
    d = (bits >> 23) - (b >> 23) - ((b & 0x7FFFFF) > (bits & 0x7FFFFF)).int()
    d = torch.where(a == 0, 0, d.clamp(0, 31))
    q = (x * torch.ldexp(inv, d).unsqueeze(-1)).round().clamp(-127, 127)
    return q.double() * torch.ldexp((top * (1 / 127)).double(), -d).unsqueeze(-1)


def fp4(x):
    x = x.double().unflatten(-1, (4, 32))
    sb = x.abs().amax(-1) / 6
    b = sb.amax(-1)
    top = b.amax(-1, keepdim=True)
    sw = torch.where(top == 0, 1.0, top / 63).float().double()
    d = torch.where(b == 0, 0.0, (63 * sw / b).log2().floor().clamp(0, 255))
    u = torch.ldexp(sw, -d.int()).unsqueeze(-1)
    grid = torch.as_tensor(quant.E2M1, device=x.device).double()
    a = x.abs()
    for f in quant.SEARCH:
        s = (u * (sb / u * float(f)).round().clamp(1, 63)).unsqueeze(-1)
        v = a / s
        idx = (
            (v > 0.25).int()
            + (v >= 0.75)
            + (v > 1.25)
            + (v >= 1.75)
            + (v > 2.5)
            + (v >= 3.5)
            + (v > 5)
        )
        q = grid[idx] * s
        e = (q - a).square().sum(-1, keepdim=True)
        if f == quant.SEARCH[0]:
            best, err = q, e
        else:
            best = torch.where(e < err, q, best)
            err = torch.minimum(e, err)
    return best * x.sign()


def qdq(x, fmt):
    if not x.is_cuda or fmt not in ("fp4", "int8"):
        raise ValueError(fmt)
    fn = fp4 if fmt == "fp4" else w8
    return fn(x.float().unflatten(1, (-1, 128))).reshape_as(x)


def matrices(model, kinds):
    if len(kinds) != 24 or kinds.count("conv") != 13:
        raise ValueError(kinds)
    for i, (layer, kind) in enumerate(zip(model.layers, kinds, strict=True)):
        items = [
            (n.split(".")[-1], m) for n, m in layer.named_modules() if isinstance(m, torch.nn.Linear)
        ]
        expected = FFN | (CONV if kind == "conv" else ATTN)
        if len(items) != len(expected) or {n for n, m in items} != expected:
            raise ValueError((i, items))
        for n, m in items:
            op = "FFN" if n in FFN else "gate" if n == "gate_proj" else kind
            yield f"{i}.{n}", (i, n, op, m)


def prepare(backend):
    mats = dict(matrices(backend.model, backend.config["layer_types"]))
    torch.manual_seed(2026)
    checks = {"random": check(torch.randn(16, 2048, device="cuda"))}
    for k in ("0.w2", "2.gate_proj", "4.q_proj", "23.in_proj"):
        checks[k] = check(mats[k][-1].weight[:8])
    print(checks, flush=True)
    bank = {}
    for j, (k, (_, _, _, m)) in enumerate(mats.items()):
        w = m.weight
        low = torch.empty_like(w, device="cpu")
        for x, t in zip(w.split(512), low.split(512)):
            t.copy_(qdq(x, "fp4").to(w.dtype))
            x.copy_(qdq(x, "int8"))
        bank[k] = (low, w.cpu())
        if j % 10 == 0:
            print("packed", j, k, flush=True)
    return mats, checks, bank


def cost(n, k, fmt, name=""):
    if fmt == "bf16":
        return n * k * 2
    # lfm2 S=1: W_down is stored in separate column parts.
    if name == "w2":
        from opentpu.kernels.mlp import _chunk

        c = _chunk(k, 128, 128 if fmt == "int8" else 256)
    else:
        c = k
    return k // c * sum(quant.grp_bytes(n, c, fmt, 128, 1))


def rank(rows):
    for r in rows:
        r["saved"] = r["w8"] - r["w4"]
        r["loss_per_mib"] = (1 - r["cos"]) * (1 << 20) / r["saved"]
    for field, key in [("sensitivity_rank", "cos"), ("drop_rank", "loss_per_mib")]:
        for i, r in enumerate(sorted(rows, key=lambda r: r[key]), 1):
            r[field] = i


def metrics(x, w, b):
    return dict(
        cos=torch.nn.functional.cosine_similarity(x, w).mean().item(),
        mae=(x - w).abs().mean().item(),
        top1_w8=(x.argmax(1) == w.argmax(1)).double().mean().item(),
        top1_bf16=(x.argmax(1) == b.argmax(1)).double().mean().item(),
    )


def frontier(items):
    return [
        a
        for a in items
        if not any(
            b["bytes"] <= a["bytes"]
            and b["loss"] <= a["loss"]
            and (b["bytes"] < a["bytes"] or b["loss"] < a["loss"])
            for b in items
        )
    ]


def validate(r):
    rows = r["matrices"]
    board.need(len(rows) == len({x["id"] for x in rows}) == 153, "matrix count")
    board.need(sorted(x["drop_rank"] for x in rows) == list(range(1, 154)), "rank")
    for x in rows:
        board.need(x["saved"] == x["w8"] - x["w4"] > 0 and -1 <= x["cos"] <= 1, "metrics")
    for name in ("BF16", "all-fp4", "mixed-attn", "sensitivity-mixed"):
        x = r["configs"][name]
        board.need(
            len(x["cases"]) == 12
            and "TB-021" in x["cases"]
            and len(x["pred"]) == 240
            and x["fits"] == (x["bytes"] <= board.LIMIT),
            "schema",
        )
    json.dumps(r, allow_nan=False)


def run(b, mats, checks, bank):
    out = ROOT / "output" / ("lfm3-p0-1-sensitivity-" + board.stamp())
    out.mkdir()
    print(out, flush=True)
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
    smoke = board.load(board.GPU / "report.json")["smoke"]["response"]["backend_metrics"][
        "prompt_token_ids"
    ]
    probes = [smoke] + [m["shared_prefix_ids"][:n] for n in (64, 128, 256, 384)]
    pieces = {int(k): bytes.fromhex(v) for k, v in board.load(DATA / "pieces.json").items()}
    gs = [board.Grammar(x, pieces, m["eos_ids"]) for x in board.load(DATA / "grammars.json")]
    scorer = board.official(DATA)
    ids = m["subvocab_ids"]
    model = b.model
    dtype = torch.bfloat16
    gpu.load_language_weights(model, gpu.MODEL / "model.safetensors", "cuda", dtype)
    head = model.embed_tokens.weight[ids]
    h8 = qdq(head, "int8").to(dtype)
    width = head.shape[1]
    hidden = []
    model.embedding_norm.register_forward_hook(lambda mod, args, y: hidden.append(y))

    def forward(seq, cache=None):
        hidden.clear()
        y = model(torch.tensor([seq], device="cuda"), past_key_values=cache)
        return y.logits[0, -1], y.past_key_values

    def probe(indices=()):
        states = {i: [] for i in indices}
        hooks = [
            model.layers[i].register_forward_hook(
                lambda mod, args, y, i=i: states[i].append(y.flatten().float())
            )
            for i in indices
        ]
        try:
            logits = torch.stack([forward(seq)[0] for seq in probes]).double()
        finally:
            for hook in hooks:
                hook.remove()
        return logits, {i: torch.cat(v) for i, v in states.items()}

    def install(keys):
        for k, (_, _, _, layer) in mats.items():
            layer.weight.copy_(bank[k][int(k in keys)])

    rows = []
    for k, (i, n, op, layer) in mats.items():
        shape = layer.weight.shape
        rows.append(
            dict(
                id=k,
                layer=i,
                matrix=n,
                op=op,
                w8=cost(*shape, "int8", n),
                w4=cost(*shape, "fp4", n),
                bf16=cost(*shape, "bf16"),
            )
        )

    def budget(keys, bf=False):
        return cost(512, width, "bf16" if bf else "int8") + sum(
            r["bf16" if bf else "w8" if r["id"] in keys else "w4"] for r in rows
        )

    def accept(name, keys):
        bf = name == "BF16"
        if not bf:
            install(keys)
        print("eval", name, budget(keys, bf), flush=True)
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
                z = (
                    torch.nn.functional.linear(hidden[-1], head if bf else h8)
                    .flatten()
                    .float()
                    .tolist()
                )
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
        total = budget(keys, bf)
        return dict(
            bytes=total,
            fits=total <= board.LIMIT,
            w8=sorted(keys),
            pred=pred,
            cases=cases,
            matched=sum(v["status"] in ("good", "refused") for v in cases.values()),
        )

    ref, _ = probe()
    configs = {"BF16": accept("BF16", set())}
    install(mats)
    base, states = probe(range(24))
    for j, r in enumerate(rows):
        k, i = r["id"], r["layer"]
        w = mats[k][-1].weight
        w.copy_(bank[k][0])
        x, s = probe([i])
        w.copy_(bank[k][1])
        r.update(metrics(x, base, ref))
        r["l2"] = ((s[i] - states[i]).norm() / states[i].norm()).item()
        if j % 20 == 0:
            print("scan", j, flush=True)
    rank(rows)
    with (out / "heatmap.csv").open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    att = {r["id"] for r in rows if r["matrix"] in ATTN}
    pool = []
    for ordering in ("sensitivity_rank", "drop_rank"):
        order = sorted(rows, key=lambda r: r[ordering], reverse=ordering == "drop_rank")
        for count in (0, 1, 3, 5, 8, 12, 15, 20, 24):
            keys = {r["id"] for r in order[:count]}
            if any(p["w8"] == sorted(keys) for p in pool):
                continue
            install(keys)
            y, _ = probe()
            pool.append(
                dict(
                    w8=sorted(keys),
                    bytes=budget(keys),
                    loss=1 - torch.nn.functional.cosine_similarity(y, ref).mean().item(),
                    **metrics(y, base, ref),
                )
            )
    front = frontier(pool)
    pick = min((p for p in front if p["bytes"] <= board.LIMIT), key=lambda p: p["loss"])
    for name, keys in [
        ("all-fp4", set()),
        ("mixed-attn", att),
        ("sensitivity-mixed", set(pick["w8"])),
    ]:
        configs[name] = accept(name, keys)
    for c in configs.values():
        c["agree"] = sum(v == configs["BF16"]["pred"][k] for k, v in c["pred"].items())
    report = dict(
        schema="lfm3-p0-1-v1",
        environment=b.environment,
        source=b.source,
        manifest_sha256=board.sha(DATA / "manifest.json"),
        tb_sha256=board.sha(tb),
        checks=checks,
        probes=probes,
        matrices=rows,
        configs=configs,
        candidates=pool,
        frontier=front,
    )
    validate(report)
    board.save(out / "report.json", report)
    print("done", out, flush=True)


@torch.no_grad()
def diagnose(report_path):
    """Post-selection TB-021 intervention, replaying identical cached steps."""
    report = board.load(report_path)
    validate(report)
    m = board.load(DATA / "manifest.json")
    item = next(x for x in m["cases"] if x["case"]["id"] == "TB-021")
    traces = [c["cases"]["TB-021"]["trace"] for c in report["configs"].values()]
    pos = next(i for i, steps in enumerate(zip(*traces)) if len({s[0][0] for s in steps}) > 1)
    prefix = [s[0][0] for s in traces[0][:pos]]
    ids = m["subvocab_ids"]
    b = gpu.LFM3GPUBackend()
    board.need(report["source"] == b.source, "model")
    mats, _, bank = prepare(b)
    for k, (_, _, _, layer) in mats.items():
        layer.weight.copy_(bank[k][0])
    head = qdq(b.model.embed_tokens.weight[ids], "int8").bfloat16()
    hidden = []
    b.model.embedding_norm.register_forward_hook(lambda mod, args, y: hidden.append(y))

    def margin():
        cache = None
        for seq in [item["prompt_ids"]] + [[t] for t in prefix]:
            hidden.clear()
            cache = b.model(torch.tensor([seq], device="cuda"), past_key_values=cache).past_key_values
        z = torch.nn.functional.linear(hidden[-1], head).flatten().float()
        return (z[ids.index(5192)] - z[ids.index(9806)]).item()

    baseline = margin()
    scores = {}
    for j, (k, (_, _, _, layer)) in enumerate(mats.items()):
        layer.weight.copy_(bank[k][1])
        scores[k] = margin()
        layer.weight.copy_(bank[k][0])
        if j % 25 == 0:
            print("replay", j, flush=True)
    for k, (_, name, _, layer) in mats.items():
        if name in ATTN:
            layer.weight.copy_(bank[k][1])
    mixed = margin()
    for name, value in [("all-fp4", baseline), ("mixed-attn", mixed)]:
        z = dict(report["configs"][name]["cases"]["TB-021"]["trace"][pos])
        board.need(value == z[5192] - z[9806], "replay mismatch")
    report["tb021_replay"] = dict(
        position=pos, prefix=prefix, all_fp4=baseline, mixed_attn=mixed, single_w8=scores
    )
    board.save(report_path, report)


def main():
    with torch.no_grad():
        b = gpu.LFM3GPUBackend()
        run(b, *prepare(b))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--diagnose":
        diagnose(Path(sys.argv[2]))
    else:
        main()
