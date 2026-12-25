"""A3: isolated rank-8 distillation, merged weights, legacy OpenTPU image audit."""

import json
import math
import os
import random
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import load_file, save_file
from torch.nn import functional as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import lfm3_p0_3_ffn_pruning as a2  # noqa: E402

a1, board, gpu, DATA, legacy, need = a2.a1, a2.board, a2.gpu, a2.DATA, a2.legacy, a2.need
A2 = ROOT / "output/lfm3-p0-3-ffn-pruning-20261224T120614951745Z"
PIN = "af32697511d0d2fbdd9a8746dcf8d269b763f98980fd6fd1cee3a2fae32bebc8"
SEED = 2403
RANK = 8
LR = 0.00015
EPOCHS = 3
TEMP = 1.5


def frozen():
    need(board.sha(A2 / "report.json") == PIN, "A2 changed")
    r = board.load(A2 / "report.json")
    need(board.sha(A2 / "indices.json") == r["indices_sha256"], "A2 indices")
    need(board.sha(DATA / "manifest.json") == r["manifest_sha256"], "M3b changed")
    need(board.sha(board.GPU / "tb-constrained.jsonl") == r["tb_sha256"], "TB changed")
    need(board.sha(a2.WIKI) == r["wiki_sha256"], "PPL input changed")
    return r


def fragments():
    # Independent, unlabeled prose and fictional inventory requests.
    topics = [
        ("古籍修复", "纸张纤维", "酸度", "装订线"),
        ("陶瓷烧制", "窑温", "釉色", "冷却曲线"),
        ("山谷气象", "风向", "气压", "云层厚度"),
        ("海岸观察", "潮位", "盐度", "浪高"),
        ("草木染色", "染料浓度", "水温", "浸泡时长"),
        ("琴弦制作", "张力", "弦长", "共振频率"),
        ("暗房冲洗", "曝光", "显影时间", "底片密度"),
        ("植物标本", "叶脉", "花序", "种子形状"),
        ("天文摄影", "焦距", "星等", "曝光时间"),
        ("声音档案", "采样率", "背景噪声", "动态范围"),
        ("木版刻印", "墨量", "压力", "纸张湿度"),
        ("洞穴地质", "矿物成分", "岩层角度", "沉积年代"),
        ("食物发酵", "温度", "酵母比例", "酸度"),
        ("桥梁模型", "跨度", "载荷", "形变量"),
        ("手工造纸", "浆料", "厚度", "干燥速度"),
        ("纺织工艺", "经线密度", "纬线密度", "图案"),
    ]
    for i, (topic, a, b, c) in enumerate(topics):
        yield (
            f"第{i+1}次{topic}笔记。我们把{a}和{b}分别记在表格的两列，另用曲线记录{c}的变化。"
            f"前两次记录来自同一批材料，第三次更换了仪器。为了让后来的读者知道差异从何而来，"
            f"还要注明原始读数的单位、时间和测量方法。如何研究{a}与{c}的关系？"
        )
        yield (
            f"档案馆有两份关于{topic}的手稿。第一份提到{a}，第二份详细描述了{b}。"
            f"编者找到了关于{c}的旁注，却没有找到日期。请列出整理这两份手稿时需要核实的事项。"
        )
        yield (
            f"An editor is preparing volume {i+1} of a bilingual field journal. Its subject is {topic}. "
            f"The columns are labeled {a}, {b} and {c}. Some entries are missing, and the units "
            "change halfway down the page. Describe how to document uncertainty without inventing values."
        )
        yield (
            f"虚构展馆“松果{i+31}”只提供三种档案操作：查目录、比版本、读摘要。"
            f"可用胶片编号为H{i+11}和L{i+37}。前者仅有{topic}的{a}条目，后者包含{b}与{c}。"
            f"本次允许使用的操作次数为{i % 4 + 1}。访客要求查询关于{b}的内容，请列出需要使用的操作。"
        )


def disjoint(train, held):
    def grams(row):
        return {tuple(row[j:j + 16]) for j in range(len(row) - 15)}

    bans = set()
    for seq in held:
        need(len(seq) >= 16, "short evaluation input")
        bans.update(grams(seq))
    for seq in train:
        need(len(seq) >= 16 and not bans.intersection(grams(seq)), "overlap")


def dataset(b):
    texts = list(fragments())

    def tok(x):
        return b.tokenizer.encode(x, add_special_tokens=False)

    train = [tok(t) for t in texts]
    rows = [
        json.loads(line)
        for line in (board.GPU / "tb-constrained.jsonl").read_text(encoding="utf8").splitlines()
    ]
    suite = {r["case_id"]: r["response"]["backend_metrics"]["prompt_token_ids"] for r in rows}
    items = board.load(DATA / "manifest.json")["cases"]
    need(len(suite) == 240 and len(items) == 12 and len(set(texts)) == 64, "coverage")
    need(all(suite[x["case"]["id"]] == x["prompt_ids"] for x in items), "not a subset")
    disjoint(train, list(suite.values()) + [tok(a2.WIKI.read_text(encoding="utf8").strip())])
    for r in rows:
        question = r["messages"][-1]["content"].strip()
        need(question and all(question not in t for t in texts), "request leak")
    return texts, train


def prune(b):
    indices = board.load(A2 / "indices.json")
    keep = indices["keep"]["activation-6912"]
    need(len(keep) == 24, "layer count")
    mats = dict(a1.matrices(b.model, b.config["layer_types"]))
    for i, ids in enumerate(keep):
        need(len(set(ids)) == 6912 and ids == sorted(indices["order"]["activation"][i][:6912]), "index")
        layers = [mats[f"{i}.{name}"][-1] for name in ("w1", "w3", "w2")]
        weights = a2.select([layer.weight for layer in layers], torch.tensor(ids, device="cuda"))
        for layer, w in zip(layers, weights):
            layer.weight.data = w
            layer.out_features, layer.in_features = w.shape
    return mats


class Adapter(torch.nn.Module):
    def __init__(self, layer):
        super().__init__()
        self.base = layer.requires_grad_(False)
        self.a = torch.nn.Parameter(torch.empty(RANK, layer.in_features, device=layer.weight.device))
        torch.nn.init.kaiming_uniform_(self.a, a=math.sqrt(5))
        self.b = torch.nn.Parameter(torch.zeros(layer.out_features, RANK, device=layer.weight.device))

    def forward(self, x):
        return (self.base(x).float() + F.linear(F.linear(x.float(), self.a), self.b)).to(x.dtype)

    def merged(self):
        return self.base.weight.float() + self.b @ self.a


def attach(model):
    model.requires_grad_(False)
    result = {}
    for name, layer in list(model.named_modules()):
        path, _, leaf = name.rpartition(".")
        if leaf in a1.FFN and isinstance(layer, torch.nn.Linear):
            adapter = Adapter(layer)
            setattr(model.get_submodule(path), leaf, adapter)
            result[name] = adapter
    return result


@torch.no_grad()
def merge(model, modules):
    max_round = max_delta = max_forward = 0.0
    for name, adapter in modules.items():
        base = adapter.base
        w = adapter.merged()
        x = torch.linspace(-1, 1, base.in_features, device=w.device).unsqueeze(0)
        explicit = F.linear(x, base.weight.float()) + F.linear(F.linear(x, adapter.a), adapter.b)
        merged = F.linear(x, w)
        torch.testing.assert_close(explicit, merged, rtol=2e-4, atol=2e-5)
        max_delta = max(max_delta, float((explicit - merged).abs().max()))
        rounded = w.to(base.weight.dtype)
        max_round = max(max_round, float((w - rounded.float()).abs().max()))
        y = x.to(base.weight.dtype)
        max_forward = max(
            max_forward, float((adapter(y).float() - F.linear(y, rounded).float()).abs().max())
        )
        base.weight.copy_(rounded)
        path, _, leaf = name.rpartition(".")
        setattr(model.get_submodule(path), leaf, base)
    return dict(
        fp32_projection_max=max_delta, bf16_weight_round_max=max_round, bf16_projection_max=max_forward
    )


def kl(student, teacher):
    p = F.log_softmax(student.float() / TEMP, dim=-1)
    q = F.log_softmax(teacher.float() / TEMP, dim=-1)
    return F.kl_div(p, q, log_target=True, reduction="batchmean") * TEMP**2


def features(model, ids):
    states = []
    h = model.layers[-1].register_forward_hook(lambda mod, args, y: states.append(y))
    try:
        model(torch.tensor([ids], device="cuda"))
    finally:
        h.remove()
    z = model.embedding_norm(states[0])[0]
    return z[torch.linspace(0, len(ids) - 1, 32, device="cuda").long()]


def train(out):
    frozen_data = frozen()
    torch.manual_seed(SEED)
    rng = random.Random(SEED)
    b = gpu.LFM3GPUBackend()
    need(b.source == frozen_data["source"], "checkpoint")
    texts, ids = dataset(b)
    board.save(
        out / "train_inputs.json",
        dict(source="original unlabeled synthetic fragments", texts=texts, ids=ids),
    )
    model = b.model.requires_grad_(False)
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    torch.cuda.synchronize()
    start = time.perf_counter()
    with torch.no_grad():
        teacher = [features(model, x).detach() for x in ids]
        prune(b)
    modules = attach(model)
    params = [p for p in model.parameters() if p.requires_grad]
    need(len(modules) == 72 and len(params) == 144, "LoRA scope")
    optim = torch.optim.AdamW(params, lr=LR, weight_decay=0.0)
    head = model.embed_tokens.weight
    trace = []
    torch.cuda.synchronize()
    t0 = time.perf_counter()
    print("teacher ready", len(ids), sum(map(len, ids)), flush=True)
    for epoch in range(EPOCHS):
        for j in rng.sample(range(len(ids)), len(ids)):
            step = len(trace)
            lr = (
                LR
                * min(1.0, (step + 1) / 10)
                * (0.55 + 0.45 * math.cos(math.pi * step / (len(ids) * EPOCHS)))
            )
            optim.param_groups[0]["lr"] = lr
            optim.zero_grad(set_to_none=True)
            z = features(model, ids[j])
            loss = kl(F.linear(z, head), F.linear(teacher[j], head))
            feature = 1 - F.cosine_similarity(z.float(), teacher[j].float()).mean()
            (loss + feature).backward()
            grad = torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
            optim.step()
            trace.append(
                dict(
                    step=step, sample=j, kl=loss.item(), feature=feature.item(), grad=float(grad), lr=lr
                )
            )
            if step % 24 == 0:
                print(trace[-1], flush=True)
    torch.cuda.synchronize()
    end = time.perf_counter()
    result = dict(
        environment=b.environment,
        seed=SEED,
        epochs=EPOCHS,
        rank=RANK,
        alpha=RANK,
        lr=LR,
        temp=TEMP,
        trace=trace,
        tokens=sum(map(len, ids)),
        params=sum(p.numel() for p in params),
        seconds=end - t0,
        teacher_and_prune_seconds=t0 - start,
        peak_allocated=torch.cuda.max_memory_allocated(),
        peak_reserved=torch.cuda.max_memory_reserved(),
        train_sha=board.sha(out / "train_inputs.json"),
        indices_sha=frozen_data["indices_sha256"],
    )
    state = {k: p.detach().cpu() for k, p in model.named_parameters() if p.requires_grad}
    need(all(torch.isfinite(v).all() and v.abs().max() > 0 for v in state.values()), "empty adapter")
    save_file(state, str(out / "lora.safetensors"))
    result["adapter_sha"] = board.sha(out / "lora.safetensors")
    board.save(out / "training.json", result)
    print("trained", result["seconds"], result["peak_reserved"], flush=True)


def recovered(out):
    r = frozen()
    b = gpu.LFM3GPUBackend()
    need(b.source == r["source"], "model changed")
    b.model.requires_grad_(False)
    prune(b)
    modules = attach(b.model)
    data = board.load(out / "training.json")
    need(board.sha(out / "lora.safetensors") == data["adapter_sha"], "adapter hash")
    state = load_file(str(out / "lora.safetensors"))
    named = dict(b.model.named_parameters())
    need(set(state) == {n for n, p in named.items() if p.requires_grad}, "adapter scope")
    with torch.no_grad():
        for name, v in state.items():
            named[name].copy_(v)
    stats = merge(b.model, modules)
    return b, stats


def layout():
    u, Image = legacy.make_types(replace(legacy.Architecture.read(gpu.MODEL / "config.json"), ffn=6912))
    image = Image(u.target.config("configs/zcu102-qwen3-d128.toml"), "mixed-subvocab", 1024, 512)
    need(image.cfg.WG == 1 and not image.cfg.CHASH and image.dchunk == 768, "legacy layout")
    return image


class ImageWeights:
    def __init__(self, model, ids):
        self.state = dict(model.named_parameters())
        self.ids = ids

    def __getitem__(self, key):
        name = (
            key.removeprefix("model.").replace("q_layernorm", "q_norm").replace("k_layernorm", "k_norm")
        )
        name = name.replace("self_attn.out_proj", "self_attn.o_proj")
        w = self.state[name].detach()
        if name == "embed_tokens.weight":
            w = F.pad(w[self.ids], (0, 0, 0, 512 - len(self.ids)))
        return w.float().cpu().numpy()


def pack(out):
    os.environ["OTPU_IMAGE_CACHE"] = "0"
    os.environ["OTPU_BUILD_JOBS"] = "4"
    b, stats = recovered(out)
    image = layout()
    print("merging", stats, flush=True)
    ids = board.load(DATA / "manifest.json")["subvocab_ids"]
    need(ids == legacy.subset_ids(), "head")
    started = time.perf_counter()
    data = image.build(ImageWeights(b.model, ids))[0]
    need(data.nbytes == image.nbytes == frozen()["compile"]["6912"]["ddr"], "image")
    path = out / "merged-mixed.ddr"
    data.tofile(path)
    stats.update(
        ddr_bytes=path.stat().st_size,
        sha256=board.sha(path),
        matrix_bytes=legacy.logical_matrix_traffic(image)["subset_total_matrix_bytes"],
        pack_seconds=time.perf_counter() - started,
    )
    board.save(out / "pack.json", stats)
    print(stats, flush=True)


def unpack(out, b):
    """Read the actual S=1, WG=1 DRAM bytes; validate sampled rows of every matrix."""
    q = a1.quant
    image = layout()
    path = out / "merged-mixed.ddr"
    info = board.load(out / "pack.json")
    need(path.stat().st_size == image.nbytes and board.sha(path) == info["sha256"], "DDR bytes")
    buf = np.memmap(path, mode="r", dtype=np.uint8)
    audit = {}
    names = dict(
        w1="wg",
        w2="wd",
        w3="wu",
        in_proj="win",
        out_proj="wout",
        q_proj="wq",
        k_proj="wk",
        v_proj="wv",
        o_proj="wo",
        gate_proj="wgate",
    )

    def decode(key, w, fmt, parts):
        n, k = w.shape
        c = k // len(parts)
        sample = w[:2].float().cpu().numpy()
        codes, scales = q.quantize_mxu(sample, fmt, 128)
        expected = q.dequantize_mxu(codes, scales, fmt, k, 128)
        for j, (d, s) in enumerate(parts):
            rd, rs = q.row_bytes(c, fmt, 128), q.scale_bytes(c, fmt, 128)
            rows = buf[d:d + n * rd].reshape(n, rd)
            sc = buf[s:s + n * rs].reshape(n, rs)
            np.testing.assert_array_equal(
                q.dequantize_mxu(rows[:2], sc[:2], fmt, c), expected[:, j * c:(j + 1) * c]
            )
            for lo in range(0, n, 256):
                hi = min(lo + 256, n)
                deq = q.dequantize_mxu(rows[lo:hi], sc[lo:hi], fmt, c)
                w[lo:hi, j * c:(j + 1) * c].copy_(torch.from_numpy(deq).float().bfloat16())
        audit[key] = dict(
            fmt=fmt, n=n, k=k, parts=len(parts), checked_rows=2, bytes=len(parts) * n * (rd + rs)
        )

    for key, (i, name, _, layer) in a1.matrices(b.model, b.config["layer_types"]):
        offset = image._off(i).const
        g = image.layouts[image.lf[i]]
        field = names[name]
        addr = g.lofs[image.spec.kinds[i]][field]
        pairs = addr if name == "w2" else [addr]
        fmt = g.mf[field]
        need(fmt == ("int8" if name in a1.ATTN else "fp4"), "mixed format")
        decode(key, layer.weight, fmt, [(offset + d, offset + s) for d, s in pairs])
    ids = board.load(DATA / "manifest.json")["subvocab_ids"]
    head = F.pad(b.model.embed_tokens.weight[ids], (0, 0, 0, 512 - len(ids)))
    ref = a1.qdq(head, "int8").bfloat16()
    decode("head", head, "int8", [image.head])
    need(torch.equal(head, ref), "head mismatch")
    need(
        len(audit) == 154 and sum(t["bytes"] for t in audit.values()) == info["matrix_bytes"],
        "coverage",
    )
    board.save(out / "readback.json", audit)
    return head[: len(ids)]


@torch.no_grad()
def evaluate(out):
    r = frozen()
    b, stats = recovered(out)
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
        return dict(
            pred=pred,
            cases=cases,
            matched=sum(v["status"] in ("good", "refused") for v in cases.values()),
        )

    rows = {}
    wiki = b.tokenizer.encode(a2.WIKI.read_text(encoding="utf8").strip(), add_special_tokens=False)
    need(len(wiki) == r["targets"] + 1, "PPL")

    def measure(key):
        x = accept(key.endswith("/BF16"))
        x["ppl"] = a2.perplexity(model, wiki)
        x["agree"] = sum(v == r["runs"]["base/BF16"]["pred"][k] for k, v in x["pred"].items())
        rows[key] = x
        print(key, x["matched"], x["cases"]["TB-021"]["status"], x["agree"], x["ppl"], flush=True)
        board.save(out / "scores.json", rows)

    measure("merged/BF16")
    h8 = unpack(out, b)
    print("readback ok", flush=True)
    measure("merged/mixed-attn")
    # Rerun all four controls from the frozen checkpoint, without adapters.
    for plan in ("base", "activation-6912"):
        import gc

        hidden.clear()
        model = b.model = None
        gc.collect()
        torch.cuda.empty_cache()
        fresh = gpu.build_text_model(
            b.config, gpu.official_layers(gpu.MODEL / "modeling_lfm3.py", torch), torch, dtype, "cuda"
        )
        gpu.load_language_weights(fresh, gpu.MODEL / "model.safetensors", "cuda", dtype)
        model = b.model = fresh.eval().requires_grad_(False)
        del fresh
        model.embedding_norm.register_forward_hook(lambda mod, args, y: hidden.append(y))
        if plan != "base":
            prune(b)
        measure(plan + "/BF16")
        for _, (_, n, _, layer) in a1.matrices(model, b.config["layer_types"]):
            layer.weight.copy_(a2.quantized(layer.weight, "int8" if n in a1.ATTN else "fp4"))
        measure(plan + "/mixed-attn")


def release(x, ref):
    return x["matched"] >= 10 and x["cases"]["TB-021"]["status"] == "good" and x["ppl"] <= ref["ppl"]


def validate(r):
    need(r.get("schema") == "lfm3-p0-2-v1", "schema")
    runs = r["runs"]
    ref = runs["base/BF16"]
    need(len(runs) == 6 and len(r["readback"]) == 154, "coverage")
    for plan in ("base", "activation-6912", "merged"):
        for mode in ("BF16", "mixed-attn"):
            x = runs[plan + "/" + mode]
            need(len(x["pred"]) == 240 and x["pred"].keys() == ref["pred"].keys(), "predictions")
            need(x["agree"] == sum(v == ref["pred"][k] for k, v in x["pred"].items()), "agreement")
            need(len(x["cases"]) == 12 and x["cases"].keys() == ref["cases"].keys(), "intent cases")
            need(
                x["matched"] == sum(c["status"] in ("good", "refused") for c in x["cases"].values()),
                "intent",
            )
            need(x["ppl"] > 0 and "TB-021" in x["cases"], "PPL or TB-021")
    train_data = r["training"]
    need(
        train_data["params"] == 72 * RANK * (2048 + 6912) and len(train_data["trace"]) == 64 * EPOCHS,
        "training",
    )
    need(train_data["peak_reserved"] < 7_000_000_000, "memory limit")
    need(all(x["kl"] >= 0 for x in train_data["trace"]), "negative KL")
    need(r["pack"]["ddr_bytes"] == r["capacity"]["6912"]["ddr"], "layout")
    need(sum(x["bytes"] for x in r["readback"].values()) == r["pack"]["matrix_bytes"], "traffic")
    need(r["release"] == release(runs["merged/mixed-attn"], runs["base/mixed-attn"]), "gate")
    json.dumps(r, allow_nan=False)


def finish(out):
    old = frozen()
    data = board.load(out / "training.json")
    need(board.sha(out / "train_inputs.json") == data["train_sha"], "train data")
    scores = board.load(out / "scores.json")
    for name, x in scores.items():
        if name.startswith("merged/"):
            continue
        ref = old["runs"][name]
        need(
            x["pred"] == ref["pred"]
            and x["cases"] == ref["cases"]
            and math.isclose(x["ppl"], ref["ppl"], rel_tol=1e-6),
            "control mismatch " + name,
        )
    cap = {k: {v: old["compile"][k][v] for v in ("ddr", "matrix_bytes")} for k in ("7680", "6912")}
    report = dict(
        schema="lfm3-p0-2-v1",
        a2_sha=PIN,
        source=old["source"],
        training=data,
        wiki_sha=old["wiki_sha256"],
        targets=old["targets"],
        tb_sha=old["tb_sha256"],
        m3b_sha=old["manifest_sha256"],
        runs=scores,
        capacity=cap,
        pack=board.load(out / "pack.json"),
        readback=board.load(out / "readback.json"),
        release=release(scores["merged/mixed-attn"], scores["base/mixed-attn"]),
        gate=dict(intent_min=10, tb021="good", ppl_max=scores["base/mixed-attn"]["ppl"]),
        snapshot=None,
    )
    validate(report)
    if report["release"]:
        b, stats = recovered(out)
        need(all(stats[k] == report["pack"][k] for k in stats), "merge reproducibility")
        dst = out / "merged_9block.safetensors"
        weights = {gpu.PREFIX + k: v.detach().cpu().contiguous() for k, v in b.model.named_parameters()}
        save_file(
            weights,
            str(dst),
            metadata={
                "intermediate_size": "6912",
                "scope": "language_model",
                "base_sha256": old["source"]["files_sha256"]["model.safetensors"],
                "adapter_sha256": data["adapter_sha"],
            },
        )
        report["snapshot"] = dict(file=dst.name, sha256=board.sha(dst))
    board.save(out / "report.json", report)
    print("A4 release", report["release"], flush=True)


def main():
    import gc

    out = ROOT / "output" / ("lfm3-p0-2-recovery-" + board.stamp())
    out.mkdir()
    print(out, flush=True)
    for stage in (train, pack, evaluate, finish):
        stage(out)
        gc.collect()
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main()
