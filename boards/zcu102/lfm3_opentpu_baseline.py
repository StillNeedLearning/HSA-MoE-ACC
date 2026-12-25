"""External LFM3 language adapter for the immutable legacy OpenTPU target.

ISA results are software correctness evidence, never FPGA performance data.
"""

import argparse
import copy
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import time
from types import SimpleNamespace


sys.dont_write_bytecode = True
os.environ.setdefault("OTPU_BUILD_JOBS", "2")
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
ROOT = Path(__file__).resolve().parents[2]
MODEL = Path("D:/workspace/moe_lab/model_assets/LFM3-Omni-2B")
CANDIDATES = ROOT / "output/lfm3-gpu-ppa-20261221T083340712947Z/subvocab-candidates.json"
GPU_REPORT = CANDIDATES.parent / "report.json"
LIMIT = 1 << 30
IMEM = 4096
MODES = ("fp4-subvocab", "mixed-subvocab")
REVISION = "e3569193dfed56dedd2e514d2104d77391798ffa"


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(8 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git_info():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def aligned(value, quantum=128):
    return (value + quantum - 1) // quantum * quantum


def check_limits(image_bytes, instruction_count):
    need(0 < image_bytes <= LIMIT, "DDR image exceeds the physical 1 GiB reservation")
    need(0 < instruction_count <= IMEM, "Program exceeds 4096 instructions")


def subset_ids(path=CANDIDATES):
    row = load(path)["complete_gbnf"]
    ids = row["token_ids"]
    need(len(ids) == 385 and len(set(ids)) == 385, "Expected 385 distinct complete-E7 token IDs")
    need(all(type(i) is int and 0 <= i < 128000 for i in ids), "Invalid vocabulary index")
    return ids


def reference_config():
    """Small metadata fixture for tests, never a substitute for checkpoint config."""
    kinds = ["conv", "conv", "full_attention", "conv", "sliding_attention", "conv",
             "full_attention", "conv", "sliding_attention", "conv", "full_attention", "conv",
             "sliding_attention", "conv", "full_attention", "conv", "sliding_attention", "conv",
             "full_attention", "conv", "sliding_attention", "conv", "full_attention", "conv"]
    return {"text_config": {"hidden_size": 2048, "intermediate_size": 7680, "num_attention_heads": 16,
                            "num_key_value_heads": 4, "head_dim": 128, "vocab_size": 128000,
                            "layer_types": kinds, "conv_L_cache": 7, "norm_eps": 1e-5,
                            "sliding_window": 256, "tie_word_embeddings": True, "use_sandwich_norm": True,
                            "rope_parameters": {"full_attention": {"rope_theta": 1e6, "partial_rotary_factor": 0.5},
                                                "sliding_attention": {"rope_theta": 1e4}}}}


@dataclass(frozen=True)
class Architecture:
    hidden: int
    ffn: int
    n_q: int
    n_kv: int
    head_dim: int
    vocab: int
    layer_types: tuple
    conv_k: int
    eps: float
    window: int
    full_theta: float
    sliding_theta: float
    full_fraction: float

    @classmethod
    def read(cls, path):
        c = load(path)["text_config"]
        rope = c["rope_parameters"]
        result = cls(c["hidden_size"], c["intermediate_size"], c["num_attention_heads"],
                     c["num_key_value_heads"], c["head_dim"], c["vocab_size"], tuple(c["layer_types"]),
                     c["conv_L_cache"], c["norm_eps"], c["sliding_window"],
                     rope["full_attention"]["rope_theta"], rope["sliding_attention"]["rope_theta"],
                     rope["full_attention"]["partial_rotary_factor"])
        need((result.hidden, result.ffn, result.n_q, result.n_kv, result.head_dim, result.vocab,
              result.conv_k, result.window) == (2048, 7680, 16, 4, 128, 128000, 7, 256),
             "Unsupported LFM3 geometry")
        need([result.layer_types.count(k) for k in ("conv", "full_attention", "sliding_attention")]
             == [13, 6, 5] and len(result.layer_types) == 24, "Unexpected layer schedule")
        need((result.full_theta, result.sliding_theta, result.full_fraction) == (1e6, 1e4, 0.5),
             "Unexpected dual RoPE parameters")
        need(c["tie_word_embeddings"] and c["use_sandwich_norm"], "Expected tied head and sandwich norms")
        need(not c.get("conv_bias", False) and result.eps == 1e-5, "Unsupported bias/norm configuration")
        need(all(rope[k].get("rope_type", "default") == "default" for k in ("full_attention", "sliding_attention")),
             "Only the frozen default dual RoPE is supported")
        return result


def imports():
    sys.path.insert(0, str(ROOT / "third_party/opentpu"))
    import numpy as np
    from opentpu import target, language as ol, quant as quant
    from opentpu.compiler import Tensor, QTensor, trace_fit
    from opentpu.kernels.attention import Blocks
    from opentpu.llm import lfm2 as base, qwen3 as q
    return SimpleNamespace(np=np, target=target, ol=ol, quant=quant, Tensor=Tensor,
                           QTensor=QTensor, trace_fit=trace_fit, Blocks=Blocks, base=base, q=q)


def make_types(a):
    """Classes stay external: upstream modules and the target are never patched."""
    u = imports()
    np, base, q, ol = u.np, u.base, u.q, u.ol

    @dataclass(frozen=True)
    class Spec(base.Spec):
        semantic_types: tuple = ()

        @property
        def lkinds(self):
            return tuple(zip(self.kinds, self.semantic_types))

        def check(self, cfg):
            # The adapter explicitly splits G=4 queries into two MCOLS=2 groups.
            need(cfg.S == 1 and cfg.D == 128 and cfg.MCOLS == 2, "Requires the accepted S1/D128/MCOLS2 target")
            base.Spec.check(self, replace(cfg, MCOLS=4))

    class Image(base.Image):
        def __init__(self, cfg, mode, cap=1024, vocab=512):
            spec = Spec(a.hidden, tuple("conv" if k == "conv" else "attn" for k in a.layer_types),
                        a.n_q, a.n_kv, a.head_dim, a.ffn, vocab, conv_k=a.conv_k, eps=a.eps,
                        semantic_types=a.layer_types)
            rules = "attn=int8" if mode == "mixed-subvocab" else ""
            super().__init__(spec, cfg, cap, wformat="fp4", head_format="int8", formats=rules)
            self.mlp_loop = True
            self.io["slide_cos"] = aligned(self.nbytes)
            self.io["slide_sin"] = self.io["slide_cos"] + 256
            self.io["window_mask"] = self.io["slide_sin"] + 256
            self.io["hidden"] = aligned(self.io["window_mask"] + 4 * cap)
            self.nbytes = self.io["hidden"] + 4 * a.hidden
            need(self.nbytes <= cfg.DRAM_BYTES, "Image plus adapter I/O exceeds DDR")

        def _layout(self, group, mlp, mb):
            layout = super()._layout(group, mlp, mb)
            for kind in ("conv", "attn"):
                bump = q._Bump(layout.size[kind], q._align(self.cfg))
                offsets = layout.lofs[kind]
                offsets["g_operator_out"] = bump.alloc(4 * a.hidden)
                offsets["g_ffn_out"] = bump.alloc(4 * a.hidden)
                if kind == "attn":
                    offsets["wgate"] = tuple(bump.alloc(n) for n in mb(a.n_q, a.hidden, group[1]))
                    layout.mf["wgate"] = group[1]
                layout.size[kind] = aligned(bump.next, 4096)
            return layout

        def descriptors(self, sid):
            plain = copy.copy(self)
            plain.keys = tuple(zip(self.spec.kinds, self.lf))
            m = base.Image.descriptors(plain, sid)
            get_layer = m.layer

            def layer(li, it=None):
                lw = get_layer(li, it)
                off = self._off(li, it)
                layout = self.layouts[self.lf[li]]
                offsets = layout.lofs[self.spec.kinds[li]]
                for name in ("g_operator_out", "g_ffn_out"):
                    setattr(lw, name, u.Tensor(off + offsets[name], (a.hidden,), (1,)))
                lw.sliding = a.layer_types[li] == "sliding_attention"
                if lw.kind == "attn":
                    da, sa = offsets["wgate"]
                    lw.wgate = u.QTensor.weight(off + da, off + sa, a.n_q, a.hidden,
                                                layout.mf["wgate"], 128, grp=1)
                return lw

            m.layer = layer
            m.slide_cos = q._tdesc(self.io["slide_cos"], (64,))
            m.slide_sin = q._tdesc(self.io["slide_sin"], (64,))
            m.mask_addr = self.io["window_mask"]
            m.hidden = q._tdesc(self.io["hidden"], (1, a.hidden))
            return m

        def build(self, weights):
            images = super().build(weights)
            image = images[0]

            def put(addr, value):
                raw = np.ascontiguousarray(value).view(np.uint8).reshape(-1)
                image[addr:addr + raw.size] = raw

            for i, kind in enumerate(self.spec.kinds):
                off = self._off(i).const
                layout = self.layouts[self.lf[i]]
                offsets = layout.lofs[kind]
                for dst, src in (("g_operator_out", "post_operator_norm"), ("g_ffn_out", "post_ffn_norm")):
                    put(off + offsets[dst], weights[f"model.layers.{i}.{src}.weight"])
                if kind == "attn":
                    w = weights[f"model.layers.{i}.self_attn.gate_proj.weight"]
                    qw, sc = u.quant.quantize_mxu(w, layout.mf["wgate"], 128)
                    values = u.quant.grouped(qw, sc, layout.mf["wgate"], a.hidden, 1, 128)
                    for addr, value in zip(offsets["wgate"], values):
                        put(off + addr, value)
            return images

        def compile(self, pos, part="whole", descriptor=None):
            need(0 <= pos < self.cap, "Position outside KV capacity")

            def bound():
                return {"m": descriptor or q.step_descriptors(self, 0), "pos": pos, "part": part}

            return u.trace_fit(step, self.cfg, 0, bound).finish()

    def conv(x, lw, pos):
        taps = ol.load(lw.taps)
        before, put = base._ring_rows(a.conv_k, pos)
        past = min(a.conv_k - 1, pos)
        prev = [(ol.load(lw.state[r:r + 1, :]), taps[a.conv_k - 1 - j:a.conv_k - j, :])
                for j, r in zip(range(1, past + 1), before)]
        xs = ol.quantize(q.rmsnorm(x, ol.load(lw.g_in), a.eps))
        bcx = ol.dot(xs, lw.win)
        h = a.hidden
        bx = bcx[:, :h] * bcx[:, 2 * h:3 * h]
        for r in put:
            ol.store(lw.state[r:r + 1, :], bx)
        y = bx * taps[a.conv_k - 1:a.conv_k, :]
        for state, tap in prev:
            y = y + state * tap
        return ol.all_gather(ol.dot(ol.all_gather(y * bcx[:, h:2 * h]), lw.wout))

    def attention(x, lw, c, s, pos):
        kv, d, group = lw.kv, a.head_dim, a.n_q // a.n_kv
        xs = ol.quantize(q.rmsnorm(x, ol.load(lw.g_in), a.eps))
        k, v = ol.dot(xs, lw.wk), ol.dot(xs, lw.wv)
        gate = q.sigmoid(ol.dot(xs, lw.wgate))
        qn, kn = ol.load(lw.qn), ol.load(lw.kn)
        heads = list(kv.owned_heads(a.n_kv))
        queries = [ol.dot(xs, lw.wq[j * group * d:(j + 1) * group * d, :]) for j in range(len(heads))]
        kh = q._rope_padded(q._norm_heads(k.reshape(len(heads), d), kn, a.eps), c, s)
        vh = v.reshape(len(heads), d)
        for j, head in enumerate(heads):
            ol.kv_append(kv, head, pos, kh[j:j + 1, :], None)
        groups = {}

        def query(j, g0, g1):
            def emit():
                if j not in groups:
                    ol.kv_append(kv, heads[j], pos, None, vh[j:j + 1, :])
                    groups[j] = q._rope_padded(q._norm_heads(queries[j].reshape(group, d), qn, a.eps), c, s)
                tile = groups.pop(j) if g1 == group else groups[j]
                return tile[g0:g1, :]
            return emit

        parts = [(j, g0, min(group, g0 + 2)) for j in range(len(heads)) for g0 in range(0, group, 2)]
        seq = pos + 1
        if lw.sliding and pos >= a.window:
            lo = pos + 1 - a.window
            items = []
            for start in range(lo // 128 * 128, pos + 1, 128):
                n = min(128, pos + 1 - start)
                mask = u.Tensor(lw.mask_addr + 4 * start, (n,), (1,)) if start < lo else None
                items.append((start, n, mask))
            seq = u.Blocks(items)
        outs = q._attend_heads([query(*p) for p in parts], kv, [heads[j] for j, _, _ in parts],
                               seq, 128, ol.LOG2E / math.sqrt(d), depth=q.ATTN_DEPTH, ahead=2)
        row = ol.empty([1, a.n_q * d])
        dest = row.reshape(a.n_q, d)
        for (j, g0, g1), (acc, norm) in zip(parts, outs):
            r0, r1 = j * group + g0, j * group + g1
            dest[r0:r1, :].set((acc / norm[:, None]) * gate[0, r0:r1][:, None])
        return ol.all_gather(ol.dot(ol.all_gather(row), lw.wo))

    @ol.jit
    def step(m, pos, part="whole"):
        if part == "head":
            q._lm_head(ol.load(m.hidden), m, m.spec)
            return
        x, full_c, full_s = q._inputs(m, pos)
        slide_c, slide_s = ol.load(m.slide_cos), ol.load(m.slide_sin)
        for first, unit, reps in m.plan:
            for it in ol.range(reps):
                for e in range(len(unit)):
                    lw = m.layer(first + e, it)
                    lw.mask_addr = m.mask_addr
                    if lw.kind == "conv":
                        y = conv(x, lw, pos)
                    else:
                        c, s = (slide_c, slide_s) if lw.sliding else (full_c, full_s)
                        y = attention(x, lw, c, s, pos)
                    x.set(x + q.rmsnorm(y, ol.load(lw.g_operator_out), a.eps))
                    xs = ol.quantize(q.rmsnorm(x, ol.load(lw.g_post), a.eps))
                    z = q.swiglu_down(xs, lw.wg, lw.wu, lw.wd, loop=True)
                    x.set(x + q.rmsnorm(z, ol.load(lw.g_ffn_out), a.eps))
        ol.store(m.hidden, x)
        if part == "whole":
            q._lm_head(x, m, m.spec)

    return u, Image


class Weights:
    def __init__(self, q, model, ids=None):
        self.source = q.Weights(model)
        self.ids = ids
        self.architecture = Architecture.read(Path(model) / "config.json")

    def shape(self, key):
        a = self.architecture
        h, f, d = a.hidden, a.ffn, a.head_dim
        if key == "model.embed_tokens.weight":
            return a.vocab, h
        if key.endswith(("q_norm.weight", "k_norm.weight")):
            return (d,)
        if key.endswith("norm.weight"):
            return (h,)
        for suffix, shape in (("conv.in_proj.weight", (3 * h, h)), ("conv.out_proj.weight", (h, h)),
                              ("conv.conv.weight", (h, 1, a.conv_k)), ("self_attn.q_proj.weight", (a.n_q * d, h)),
                              ("self_attn.k_proj.weight", (a.n_kv * d, h)),
                              ("self_attn.v_proj.weight", (a.n_kv * d, h)),
                              ("self_attn.o_proj.weight", (h, a.n_q * d)),
                              ("self_attn.gate_proj.weight", (a.n_q, h)),
                              ("feed_forward.w1.weight", (f, h)), ("feed_forward.w3.weight", (f, h)),
                              ("feed_forward.w2.weight", (h, f))):
            if key.endswith(suffix):
                return shape
        raise KeyError("Unsupported language tensor: " + key)

    def __getitem__(self, key):
        key = key.replace("q_layernorm.weight", "q_norm.weight").replace("k_layernorm.weight", "k_norm.weight")
        key = key.replace("self_attn.out_proj.weight", "self_attn.o_proj.weight")
        value = self.source[key]
        if hasattr(self, "architecture"):
            need(value.shape == self.shape(key), "Checkpoint tensor shape mismatch: " + key)
        if key == "model.embed_tokens.weight" and self.ids is not None:
            import numpy as np
            rows = np.zeros((aligned(len(self.ids)), value.shape[1]), np.float32)
            rows[:len(self.ids)] = value[self.ids]
            return rows
        return value


def rope_rows(a, pos, sliding=False):
    import numpy as np
    theta = a.sliding_theta if sliding else a.full_theta
    inv = theta ** (-np.arange(0, a.head_dim, 2, dtype=np.float32) / a.head_dim)
    if not sliding:
        inv[int(a.head_dim * a.full_fraction) // 2:] = 0
    phase = np.float32(pos) * inv
    return np.cos(phase), np.sin(phase)


def new_output():
    from datetime import datetime, timezone
    path = ROOT / "output" / ("lfm3-opentpu-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    path.mkdir(parents=True, exist_ok=False)
    return path


def pack_program(program):
    import numpy as np
    return np.asarray([insn.encode() for insn in program], dtype="<u4").tobytes()


def state_regions(image):
    regions = []
    for i, kind in enumerate(image.spec.kinds):
        offsets = image.layouts[image.lf[i]].lofs[kind]
        base = image._off(i).const
        if kind == "conv":
            regions.append((base + offsets["state"], 8 * image.spec.conv_k * image.h_loc))
        else:
            for kv in offsets["kv"]:
                for name, size in (("k", image.cap * 128), ("ks", image.cap * 4),
                                   ("vt", image.cap * 128), ("vs", image.cap * 4)):
                    regions.append((base + kv[name], size))
    return regions


def state_sha(image, dram):
    digest = hashlib.sha256()
    for addr, size in state_regions(image):
        digest.update(dram[addr:addr + size])
    return digest.hexdigest()


def logical_matrix_traffic(image):
    """Layout-derived matrix bytes per token; excludes padding, KV and DMA overhead.

    One matrix row is streamed once per projection; this is an analytical byte
    accounting of the packed matrices, not a bus counter or timing estimate.
    """
    u = imports()
    main = 0
    for i, kind in enumerate(image.spec.kinds):
        layout = image.layouts[image.lf[i]]
        for name, (rows, cols) in image.mats[kind].items():
            main += sum(u.quant.grp_bytes(rows, cols, layout.mf[name], 128, 1))
        main += len(layout.lofs[kind]["wd"]) * sum(
            u.quant.grp_bytes(image.h_loc, layout.dchunk, layout.mf["wd"], 128, 1))
        if kind == "attn":
            main += sum(u.quant.grp_bytes(image.spec.n_q, image.spec.hidden, layout.mf["wgate"], 128, 1))
    full = sum(u.quant.grp_bytes(128000, image.spec.hidden, "int8", 128, 1))
    subset = sum(u.quant.grp_bytes(512, image.spec.hidden, "int8", 128, 1))
    return {"evidence": "packed-matrix-accounting", "scope": "Matrix bytes; excludes KV, norms and bus padding",
            "backbone_matrix_bytes": main, "full_head_bytes": full, "subset_head_bytes": subset,
            "head_saved_bytes": full - subset, "full_total_matrix_bytes": main + full,
            "subset_total_matrix_bytes": main + subset}


def instrument_matrix_reads(image, slice_):
    """Count actually executed ISA MM byte requests, including LOOP repetitions.

    Excludes LD/QST and controller beat overhead; not hardware DRAM_RD.
    """
    from opentpu import isa, quant
    spans = []
    for i, kind in enumerate(image.spec.kinds):
        g = image.layouts[image.lf[i]]
        off = image._off(i).const
        for name, (n, k) in image.mats[kind].items():
            start = off + g.lofs[kind][name][0]
            size = quant.grp_bytes(n, k, g.mf[name], 128, 1)[0]
            spans.append((start, start + size))
        for da, _ in g.lofs[kind]["wd"]:
            size = quant.grp_bytes(image.h_loc, g.dchunk, g.mf["wd"], 128, 1)[0]
            spans.append((off + da, off + da + size))
        if kind == "attn":
            start = off + g.lofs[kind]["wgate"][0]
            size = quant.grp_bytes(image.spec.n_q, image.spec.hidden, g.mf["wgate"], 128, 1)[0]
            spans.append((start, start + size))
    head_size = quant.grp_bytes(image.spec.vocab, image.spec.hidden, "int8", 128, 1)[0]
    counters = {"backbone_matrix_bytes": 0, "head_matrix_bytes": 0, "kv_matrix_bytes": 0}
    original = slice_._mm

    def counted(ins):
        addr = slice_.da(ins.ra, ins.w[0])
        rows, kb = ins.w[3] & 0xffff, ins.w[3] >> 16 & 255
        fmt = {isa.W8: "int8", isa.W4I: "int4", isa.W4F: "fp4", isa.WNV: "nvfp4"}[
            (ins.flags >> isa.WF_SHIFT) & 3]
        data = quant.grp_bytes(rows, kb * 128, fmt, 128, 1)[0]
        scale = 0 if ins.flags & isa.F_UNIT else rows * quant.scale_bytes(
            kb * 128, fmt, 128, rsc=bool(ins.flags & isa.F_RSC))
        category = "head_matrix_bytes" if image.head[0] <= addr < image.head[0] + head_size else (
            "backbone_matrix_bytes" if any(lo <= addr < hi for lo, hi in spans) else "kv_matrix_bytes")
        original(ins)
        counters[category] += data + scale

    slice_._mm = counted
    return counters


def parallel_mm(slice_, workers=4):
    """Partition independent output rows; all arithmetic remains upstream ISA.

    No partition for MM reductions, groups, split terms or K tails. Threads
    write disjoint TMEM words and read the same immutable instruction inputs.
    """
    from concurrent.futures import ThreadPoolExecutor
    from opentpu import isa
    if workers <= 1:
        return None
    pool = ThreadPoolExecutor(max_workers=workers)
    original = slice_._mm

    def threaded(ins):
        rows = ins.w[3] & 0xffff
        if (rows < 1024 or ins.rd or ins.flags & (isa.F_RMAX | isa.F_ASCALE)
                or ins.w[6] & isa.MM_SPL):
            return original(ins)
        jobs = []
        chunk = aligned((rows + workers - 1) // workers)
        for start in range(0, rows, chunk):
            n = min(chunk, rows - start)
            part = copy.copy(ins)
            part.w = list(ins.w)
            part.w[0] += start * ins.w[4]
            part.w[1] += start * ins.w[6]
            part.w[2] += start
            part.w[3] = ins.w[3] & ~0xffff | n
            jobs.append(pool.submit(original, part))
        for job in jobs:
            job.result()
    slice_._mm = threaded
    return pool


def put_inputs(image, dram, embedding, pos, a):
    import numpy as np

    def put(name, value):
        raw = np.ascontiguousarray(value, np.float32).view(np.uint8).reshape(-1)
        start = image.io[name]
        dram[start:start + len(raw)] = raw

    put("x", embedding)
    put("cos", rope_rows(a, pos)[0])
    put("sin", rope_rows(a, pos)[1])
    put("slide_cos", rope_rows(a, pos, True)[0])
    put("slide_sin", rope_rows(a, pos, True)[1])
    mask = np.full(image.cap, -np.inf, np.float32)
    mask[max(0, pos + 1 - a.window):pos + 1] = np.inf
    put("window_mask", mask)


def head_oracle(u, image, embedding, machine):
    """Full INT8 head only, in extra PC memory; never a deployable >1GiB image."""
    np = u.np
    qw, sc = u.quant.quantize_mxu(embedding, "int8", 128)
    data, scales = u.quant.grouped(qw, sc, "int8", image.spec.hidden, 1, 128)
    m = image.descriptors(0)
    addresses = []
    cursor = aligned(image.nbytes)
    for value in (data, scales):
        raw = np.ascontiguousarray(value).view(np.uint8).reshape(-1)
        addresses.append(cursor)
        machine.slices[0].dram[cursor:cursor + len(raw)] = raw
        cursor = aligned(cursor + len(raw))
    m.head = u.q._qdesc(*addresses, 128000, image.spec.hidden, 128, "int8", 1)
    m.spec = replace(image.spec, vocab=128000)
    m.v_loc = 128000
    m.logits = u.q._tdesc(cursor, (1, 128000))
    compiler_image = copy.copy(image)
    compiler_image.cfg = replace(image.cfg, DRAM_BYTES=machine.cfg.DRAM_BYTES)
    program = compiler_image.compile(0, "head", m)
    need(len(program) <= IMEM, "Full-head oracle exceeds IMEM")
    return program, cursor, {"scope": "PC-only full-head oracle; board DDR limit remains 1 GiB",
                             "head_bytes": int(data.nbytes + scales.nbytes), "end_offset": cursor + 512000,
                             "program_instructions": len(program)}


def validate_report(report):
    need(report.get("evidence") == "isa-pc" and report.get("hardware_performance") is None,
         "ISA software results must not contain hardware performance")
    if report.get("passed"):
        need(set(report["modes"]) == set(MODES), "Incomplete quantization coverage")
        for row in report["modes"].values():
            need(row["smoke_output_ids"] == [597, 5205], "Official smoke mismatch")
            need(row["subvocab_bitwise"] and row["reset_bitwise"], "Equivalence/replay not verified")
            need(row.get("representative_trace"), "Missing real-prefix representative ISA trace")
            trace = row["representative_trace"]
            need(len(trace["steps"]) == len(trace["prompt_ids"]) and trace["steps"][-1]["subvocab_bitwise"],
                 "Incomplete representative-prefix execution")
    return report


def isa_check(folder, args):
    """Run real instructions and raw logits; no NumPy forward-pass substitute."""
    m = load(folder / "manifest.json")
    selected_modes = MODES if args.mode == "all" else (args.mode,)
    need(all(mode + ".ddr" in m["files"] for mode in selected_modes), "Complete selected --prepare images first")
    current_weights_sha = sha(args.model / "model.safetensors")
    need(m.get("weights_sha256", current_weights_sha) == current_weights_sha, "Checkpoint fingerprint changed")
    ids = m["subvocab_ids"]
    a = Architecture.read(args.model / "config.json")
    u, Image = make_types(a)
    from opentpu.isasim import Machine
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    report = {"evidence": "isa-pc", "passed": False, "hardware_performance": None,
              "manifest_sha256": sha(folder / "manifest.json"), "source_sha256": sha(__file__),
              "prepared_source_sha256": m["source_sha256"], "modes": {}, "errors": []}
    import platform
    report.update(model_id=m["model_id"], revision=m["revision"], weights_sha256=current_weights_sha,
                  sampling="greedy", environment={"python": platform.python_version(), "numpy": u.np.__version__},
                  target_arch_hash=hex(u.target.arch_hash(cfg)), capacity=m["capacity"],
                  subprocess_pid=os.getpid(), isa_workers=args.isa_workers)
    report["upstream_sources"] = {name: sha(ROOT / "third_party/opentpu/opentpu" / name)
                                  for name in ("llm/lfm2.py", "llm/qwen3.py", "compiler.py", "isasim.py",
                                               "quant.py", "fp32.py", "kernels/attention.py", "kernels/mlp.py")}
    out = folder / ("isa-" + str(time.time_ns()))
    out.mkdir(exist_ok=False)
    save(out / "report.json", report)
    prior = load(GPU_REPORT)
    smoke_ids = prior["smoke"]["response"]["backend_metrics"]["prompt_token_ids"]
    need(len(smoke_ids) == 16, "Official template must have exactly 16 input tokens")
    embeddings = u.q.Weights(args.model)["model.embed_tokens.weight"]
    resumed = load(args.resume) if args.resume else None
    if resumed:
        need(resumed["manifest_sha256"] == sha(folder / "manifest.json"), "Resume manifest changed")
    for mode in selected_modes:
        image = Image(cfg, mode, m["capacity"])
        for pos, sealed in m["modes"][mode]["programs"].items():
            need(hashlib.sha256(pack_program(image.compile(int(pos)))).hexdigest() == sealed["sha256"],
                 "Compiler output changed since prepare")
        need(sha(folder / (mode + ".ddr")) == m["files"][mode + ".ddr"], "DDR image changed")
        packed = u.np.memmap(folder / (mode + ".ddr"), mode="r", dtype="u1")
        # Additional memory holds only the CPU full-vocabulary head oracle.
        machine = Machine(replace(cfg, DRAM_BYTES=2 << 30), [[]], [packed])
        dram = machine.slices[0].dram
        full_program, full_logits, oracle = head_oracle(u, image, embeddings, machine)
        pool = parallel_mm(machine.slices[0], args.isa_workers)
        counts = instrument_matrix_reads(image, machine.slices[0])
        row = {"smoke_input_ids": smoke_ids, "smoke_output_ids": [], "steps": [],
               "subvocab_bitwise": True, "reset_bitwise": False, "oracle": oracle,
               "image_bytes": image.nbytes, "logical_matrix_traffic": logical_matrix_traffic(image)}
        report["modes"][mode] = row
        programs = {}

        def execute(tokens, label, head_each=True):
            steps = []
            for pos, token in enumerate(tokens):
                start = time.perf_counter()
                part = "whole" if head_each or pos == len(tokens) - 1 else "body"
                key = (pos, part)
                if key not in programs:
                    programs[key] = image.compile(pos, part)
                program = programs[key]
                check_limits(image.nbytes, len(program))
                put_inputs(image, dram, embeddings[token], pos, a)
                prefix = f"{mode}-{label}-p{pos}"
                input_file = prefix + ".input"
                input_regions, input_data = [], bytearray()
                for name in ("x", "cos", "sin", "slide_cos", "slide_sin", "window_mask"):
                    size = 8192 if name == "x" else 4 * image.cap if name == "window_mask" else 256
                    addr = image.io[name]
                    input_regions.append({"address": addr, "length": size, "offset": len(input_data)})
                    input_data.extend(dram[addr:addr + size].tobytes())
                (out / input_file).write_bytes(input_data)
                program_file = prefix + ".bin"
                (out / program_file).write_bytes(pack_program(program))
                for counter in counts:
                    counts[counter] = 0
                machine.load([program]).run()
                traffic = dict(counts)
                dynamic = machine.slices[0].icount
                addr = image.io["logits"] if part == "whole" else image.io["hidden"]
                length = 2048 if part == "whole" else 8192
                subset = dram[addr:addr + length].copy().view("<f4")
                kvsha = state_sha(image, dram)
                same, argmax = None, None
                if part == "whole":
                    machine.load([full_program]).run()
                    full = dram[full_logits:full_logits + 512000].copy().view("<f4")
                    need(u.np.isfinite(full).all() and u.np.isfinite(subset).all(), "Nonfinite ISA logits")
                    same = subset[:385].tobytes() == full[ids].tobytes()
                    need(same, f"Subset logits differ: {mode}, {label}, position {pos}")
                    argmax = int(full.argmax())
                filename = prefix + (".logits" if part == "whole" else ".hidden")
                (out / filename).write_bytes(subset.tobytes())
                step_row = {"position": pos, "input_token_id": token, "argmax_full": argmax, "part": part,
                            "raw_logits_file": filename, "raw_logits_sha256": sha(out / filename),
                            "output_address": addr, "output_length": length,
                            "input_file": input_file, "input_regions": input_regions, "program_file": program_file,
                            "state_sha256": kvsha, "subvocab_bitwise": same,
                            "static_instructions": len(program), "dynamic_instructions": dynamic,
                            "isa_mm_logical_read_bytes": traffic,
                            "isa_wall_s": time.perf_counter() - start}
                steps.append(step_row)
                print(mode, label, pos, "argmax", step_row["argmax_full"],
                      "bitwise", same, "wall_s", round(step_row["isa_wall_s"], 2), flush=True)
                row.setdefault("traces", {})[label] = steps
                save(out / "report.json", report)
            return steps

        cached = resumed and resumed["modes"].get(mode)
        if cached:
            need(cached["smoke_output_ids"] == [597, 5205] and cached["reset_bitwise"], "Invalid smoke resume")
            for records in cached["traces"].values():
                for record in records:
                    need(sha(args.resume.parent / record["raw_logits_file"]) == record["raw_logits_sha256"],
                         "Resume raw output changed")
                    expected = pack_program(image.compile(record["position"], record["part"]))
                    need((args.resume.parent / record["program_file"]).read_bytes() == expected,
                         "Resume program changed")
            for path in args.resume.parent.iterdir():
                if path.is_file() and path.name.startswith(mode + "-"):
                    shutil.copyfile(path, out / path.name)
            row.update(copy.deepcopy(cached))
            row["resumed_from_sha256"] = sha(args.resume)
            first = row["steps"]
        else:
            first = execute(smoke_ids, "smoke")
            generated = [first[-1]["argmax_full"]]
            # The next full-vocabulary greedy token is consumed at position 16.
            for addr, size in state_regions(image):
                dram[addr:addr + size] = 0
            sequence = execute(smoke_ids + generated, "smoke-decode")
            generated.append(sequence[-1]["argmax_full"])
            row["smoke_output_ids"] = generated
            for addr, size in state_regions(image):
                dram[addr:addr + size] = 0
            replay = execute(smoke_ids + generated[:1], "reset")
            row["reset_bitwise"] = all(
                x["raw_logits_sha256"] == y["raw_logits_sha256"] and x["state_sha256"] == y["state_sha256"]
                for x, y in zip(sequence, replay))
        row["steps"] = first
        if args.representative:
            case = prior["tb_rows"]["constrained"][0]
            tokens = case["response"]["backend_metrics"]["prompt_token_ids"]
            need(len(tokens) < image.cap, "Representative prefix exceeds capacity")
            for addr, size in state_regions(image):
                dram[addr:addr + size] = 0
            row["representative_trace"] = {
                "case_id": case["case_id"], "prompt_ids": tokens,
                "scope": "All prompt positions; intermediate hidden states and final raw logits",
                "steps": execute(tokens, "tb", head_each=False)}
        save(out / "report.json", report)
        if pool:
            pool.shutdown()
        del machine, dram, packed, programs
    report["passed"] = set(report["modes"]) == set(MODES) and all(
        r["smoke_output_ids"] == [597, 5205] and r["reset_bitwise"] and r.get("representative_trace")
        for r in report["modes"].values())
    validate_report(report)
    report["source_current_sha256"] = sha(__file__)
    shutil.copyfile(__file__, out / "lfm3_opentpu_baseline.source.py")
    save(out / "report.json", report)
    print(out / "report.json", flush=True)
    return report


def prepare(args):
    if args.output_dir:
        folder = args.output_dir.resolve()
        need(folder.is_relative_to(ROOT / "output"), "Run products must remain under output/")
        folder.mkdir(parents=True, exist_ok=False)
    else:
        folder = new_output()
    a = Architecture.read(args.model / "config.json")
    ids = subset_ids(args.subvocab)
    u, Image = make_types(a)
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    report = {"evidence": "isa-pc", "passed": False, "model_id": "LFM3-Omni-2B", "revision": REVISION,
              "git": git_info(), "source_sha256": sha(__file__), "model_directory": str(args.model),
              "config_sha256": sha(args.model / "config.json"), "subvocab_sha256": sha(args.subvocab),
              "subvocab_ids": ids, "aligned_rows": 512, "capacity": args.capacity, "modes": {},
              "hardware_performance": None, "sampling": "greedy", "files": {}}
    save(folder / "manifest.json", report)
    for mode in MODES:
        image = Image(cfg, mode, args.capacity)
        row = {"image_bytes": image.nbytes, "image_mib": image.nbytes / 2**20,
               "logical_matrix_traffic": logical_matrix_traffic(image),
               "dram_limit": LIMIT, "programs": {}}
        report["modes"][mode] = row
        for pos in sorted(set((0, 6, 15, 16, 255, 256, args.capacity - 1))):
            if pos >= args.capacity:
                continue
            program = image.compile(pos)
            raw = u.np.asarray([insn.encode() for insn in program], dtype="<u4").tobytes()
            check_limits(image.nbytes, len(program))
            name = f"{mode}-p{pos}.bin"
            (folder / name).write_bytes(raw)
            row["programs"][str(pos)] = {"file": name, "instructions": len(program), "sha256": sha(folder / name)}
            print(mode, pos, len(program), image.nbytes, flush=True)
            save(folder / "manifest.json", report)
        if not args.layout_only:
            weights = Weights(u.q, args.model, ids)
            packed = image.build(weights)[0]
            name = mode + ".ddr"
            packed.tofile(folder / name)
            report["files"][name] = sha(folder / name)
            del packed, weights
        save(folder / "manifest.json", report)
    report["weights_sha256"] = sha(args.model / "model.safetensors")
    report["prepared"] = not args.layout_only
    save(folder / "manifest.json", report)
    print(folder, flush=True)
    return folder


def self_test():
    import unittest
    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        config_path = Path(directory) / "config.json"
        save(config_path, reference_config())
        a = Architecture.read(config_path)

    class Checks(unittest.TestCase):
        def test_limits(self):
            check_limits(LIMIT, IMEM)
            for image, program in ((LIMIT + 1, 1), (1, IMEM + 1), (0, 1), (1, 0)):
                with self.assertRaises(ValueError):
                    check_limits(image, program)

        def test_real_config_and_mapping(self):
            self.assertEqual(a.layer_types.count("conv"), 13)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "ids.json"
                save(path, {"complete_gbnf": {"token_ids": list(range(383)) + [124900, 125014]}})
                ids = subset_ids(path)
                self.assertEqual(aligned(len(ids)), 512)
                self.assertIn(124900, ids)

        def test_compile_and_formats(self):
            u, Image = make_types(a)
            cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
            for mode in MODES:
                image = Image(cfg, mode)
                check_limits(image.nbytes, len(image.compile(256)))
                mf = image.layouts[image.lf[2]].mf
                self.assertEqual(mf["wgate"], "int8" if mode.startswith("mixed") else "fp4")
                self.assertEqual(image.head_format, "int8")
                self.assertEqual(image.cfg.MCOLS, 2)

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Checks))
    return result.wasSuccessful()


def helper(name, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def verified_reference(folder):
    for path in sorted(folder.glob("isa-*/report.json"), reverse=True):
        report = load(path)
        if report.get("passed"):
            validate_report(report)
            need(report["manifest_sha256"] == sha(folder / "manifest.json"), "Reference manifest changed")
            audits = [load(p) for p in folder.glob("acceptance-*/report.json")]
            audits = [r for r in audits if r.get("passed") and r.get("isa_report_sha256") == sha(path)
                      and r.get("artifact_hashes")]
            need(audits, "Run --acceptance to audit input/program artifacts before staging")
            for name, digest in audits[-1]["artifact_hashes"].items():
                need(Path(name).name == name and sha(path.parent / name) == digest,
                     "Audited ISA artifact changed: " + name)
            return path, report
    raise ValueError("No complete passing ISA reference; staging/board execution is blocked")


def seal_board_package(folder):
    """Portable, precomputed input/program traces; board needs no compiler/weights."""
    reference_path, reference = verified_reference(folder)
    manifest = load(folder / "manifest.json")
    target = folder / ("payload-" + str(time.time_ns()))
    target.mkdir(exist_ok=False)
    package = {"evidence": "preparation-not-board", "reference_sha256": sha(reference_path),
               "model_id": manifest["model_id"], "revision": manifest["revision"],
               "weights_sha256": manifest["weights_sha256"], "modes": {}, "files": {}}
    u, Image = make_types(Architecture.read(Path(manifest["model_directory"]) / "config.json"))
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    need(u.target.arch_hash(cfg) == 0xc91f5dd6, "Compiler target differs from accepted FPGA")
    for mode in MODES:
        image = Image(cfg, mode, manifest["capacity"])
        row = {"image_file": mode + ".ddr", "image_bytes": image.nbytes,
               "state_regions": state_regions(image), "sessions": {}}
        package["modes"][mode] = row
        shutil.copyfile(folder / row["image_file"], target / row["image_file"])
        traces = reference["modes"][mode]["traces"]
        for name in ("smoke-decode", "reset", "tb"):
            need(name in traces, "Reference lacks deployable input/program trace: " + name)
            rows = copy.deepcopy(traces[name])
            for record in rows:
                for key in ("input_file", "program_file", "raw_logits_file"):
                    filename = record[key]
                    need(Path(filename).name == filename, "Unsafe reference filename")
                    shutil.copyfile(reference_path.parent / filename, target / filename)
            row["sessions"][name] = rows
    for name in (Path(__file__).name, "granitemoe_board.py", "linux_selftest.py", "power_monitor.py"):
        shutil.copyfile(Path(__file__).parent / name, target / name)
    shutil.copyfile(reference_path, target / "isa-reference.json")
    for path in target.iterdir():
        package["files"][path.name] = sha(path)
    save(target / "board-manifest.json", package)
    return target


def verify_package(folder):
    m = load(folder / "board-manifest.json")
    for name, digest in m["files"].items():
        need(Path(name).name == name and sha(folder / name) == digest, "Sealed payload changed: " + name)
    need(set(m["modes"]) == set(MODES), "Missing board mode")
    return m


def stage(folder):
    target = seal_board_package(folder)
    archive = folder / (target.name + ".tar")
    import tarfile
    with tarfile.open(archive, "w") as tar:
        for path in target.iterdir():
            tar.add(path, arcname=path.name)
    remote = "/home/ubuntu/opentpu-lfm3/" + folder.name + "-" + target.name
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "ubuntu@192.168.2.99"]
    subprocess.run(ssh + ["mkdir -p " + shlex.quote(remote)], check=True)
    subprocess.run(["scp", "-o", "BatchMode=yes", str(archive), "ubuntu@192.168.2.99:" + remote + "/payload.tar"],
                   check=True)
    subprocess.run(ssh + ["cd " + shlex.quote(remote) + " && tar xf payload.tar"], check=True)
    command = "sudo python3 -B " + remote + "/lfm3_opentpu_baseline.py --board " + remote
    save(folder / ("staging-" + str(time.time_ns()) + ".json"), {"remote": remote, "root_command": command})
    print(command)


def board(folder, allow_load):
    """Explicit root-only execution; uses existing accepted hardware and ioctl barriers."""
    need(hasattr(os, "geteuid") and os.geteuid() == 0, "Run in the user's board terminal with sudo")
    m = verify_package(folder)
    out = folder / ("run-" + str(time.time_ns()))
    out.mkdir(exist_ok=False)
    report = {"passed": False, "evidence": "board", "reference_sha256": m["reference_sha256"], "modes": {}}
    save(out / "report.json", report)
    b = helper("lfm3_board_transport", folder / "granitemoe_board.py")
    t, sampler = None, None
    try:
        reservation, loaded = b.hardware(folder, allow_load)
        t = b.Transport()
        report.update(hardware=b.identity(t), reservation=reservation, loaded_existing_hardware=loaded,
                      boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip())
        try:
            power = helper("lfm3_power", folder / "power_monitor.py")
            inventory = power.probe()
            report["power_inventory"] = inventory
            sampler = power.PowerSampler(inventory).start()
        except (OSError, ValueError, RuntimeError) as exc:
            report["power_unavailable_reason"] = str(exc)
        for mode, spec in m["modes"].items():
            t.stop()
            started = time.perf_counter()
            with (folder / spec["image_file"]).open("rb") as stream:
                at = 0
                for raw in iter(lambda: stream.read(8 << 20), b""):
                    t.put(at, raw)
                    at += len(raw)
            digest = hashlib.sha256()
            for at in range(0, spec["image_bytes"], 8 << 20):
                digest.update(t.read(at, min(8 << 20, spec["image_bytes"] - at)))
            need(digest.hexdigest() == m["files"][spec["image_file"]], "DDR readback SHA mismatch")
            result = {"model_load_and_sha_ms": (time.perf_counter() - started) * 1000, "sessions": {}}
            report["modes"][mode] = result
            program_at = aligned(spec["image_bytes"])
            for session, records in spec["sessions"].items():
                t.stop()
                for at, size in spec["state_regions"]:
                    t.put(at, bytes(size))
                result["sessions"][session] = []
                for record in records:
                    started = time.perf_counter()
                    t.stop()
                    raw = (folder / record["input_file"]).read_bytes()
                    for region in record["input_regions"]:
                        first, size = region["offset"], region["length"]
                        t.put(region["address"], raw[first:first + size])
                    program = (folder / record["program_file"]).read_bytes()
                    check_limits(program_at + len(program), len(program) // 32)
                    t.put(program_at, program)
                    need(t.read(program_at, len(program)) == program, "Program readback mismatch")
                    t.write(16, program_at)
                    t.write(20, len(program) // 32)
                    t.write(8, 2)
                    t.wait(4, 0)
                    t.write(8, 4)
                    before = t.snap(report["boot_id"])
                    t.write(8, 1)
                    t.wait(1, 1, seconds=180)
                    t.wait(8, 8)
                    after = t.snap(report["boot_id"])
                    need(t.reg(32) == record["dynamic_instructions"], "Retired instructions differ from ISA")
                    raw = t.read(record["output_address"], record["output_length"])
                    need(hashlib.sha256(raw).hexdigest() == record["raw_logits_sha256"], "Board/ISA raw output differs")
                    digest = hashlib.sha256()
                    for at, size in spec["state_regions"]:
                        digest.update(t.read(at, size))
                    need(digest.hexdigest() == record["state_sha256"], "Board/ISA state differs")
                    cycles = t.reg(24) | t.reg(28) << 32
                    result["sessions"][session].append({
                        "position": record["position"], "bitwise": True, "cycles": cycles,
                        "device_ms": cycles / report["hardware"]["clock_hz"] * 1000,
                        "step_host_ms": (time.perf_counter() - started) * 1000,
                        "counters": {key: after["values"][key] - before["values"][key] for key in b.COUNTERS}})
                    save(out / "report.json", report)
        report["passed"] = True
    except Exception as exc:
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        if sampler:
            try:
                report["power"] = sampler.stop()
            except (OSError, RuntimeError) as exc:
                report["power"] = None
                report["power_unavailable_reason"] = str(exc)
        else:
            report["power"] = None
        if t:
            try:
                t.stop()
            except Exception as exc:
                report["passed"] = False
                report["cleanup_error"] = str(exc)
            finally:
                os.close(t.fd)
        save(out / "report.json", report)
        print(out / "report.json", flush=True)
    return report


def collect(folder):
    stages = sorted(folder.glob("staging-*.json"))
    need(stages, "Stage a sealed payload first")
    remote = load(stages[-1])["remote"]
    need(remote.startswith("/home/ubuntu/opentpu-lfm3/lfm3-opentpu-") and ".." not in remote,
         "Unsafe remote evidence path")
    out = folder / ("collected-" + str(time.time_ns()))
    out.mkdir(exist_ok=False)
    subprocess.run(["scp", "-o", "BatchMode=yes", "-r", "ubuntu@192.168.2.99:" + remote + "/run-*", str(out)],
                   check=True)
    reports = list(out.glob("run-*/report.json"))
    need(reports and all(load(p).get("passed") and load(p).get("evidence") == "board" for p in reports),
         "Collected board run is incomplete or failed")
    print(out)


def probe_isa(reference_path, args):
    """Real-weight serial/threaded comparison, without running the long prefix."""
    reference = load(reference_path)
    folder = reference_path.parent.parent
    manifest = load(folder / "manifest.json")
    a = Architecture.read(args.model / "config.json")
    u, Image = make_types(a)
    from opentpu import isa
    from opentpu.isasim import Machine
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    mode = MODES[0]
    image = Image(cfg, mode, manifest["capacity"])
    record = reference["modes"][mode]["traces"]["smoke"][0]
    raw = (reference_path.parent / record["program_file"]).read_bytes()
    need(raw == pack_program(image.compile(0)), "Probe reference program changed")
    words = u.np.frombuffer(raw, "<u4").reshape(-1, 8)
    program = [isa.Instr.decode(row) for row in words]
    packed = u.np.memmap(folder / (mode + ".ddr"), dtype="u1", mode="r")
    machine = Machine(cfg, [program], [packed])
    input_data = (reference_path.parent / record["input_file"]).read_bytes()
    results = []
    for workers in (1, 4):
        for addr, size in state_regions(image):
            machine.slices[0].dram[addr:addr + size] = 0
        for region in record["input_regions"]:
            at, size, start = region["address"], region["length"], region["offset"]
            machine.slices[0].dram[at:at + size] = u.np.frombuffer(input_data[start:start + size], "u1")
        pool = parallel_mm(machine.slices[0], workers)
        start = time.perf_counter()
        try:
            machine.load([program]).run()
        finally:
            if pool:
                pool.shutdown()
        at, size = record["output_address"], record["output_length"]
        digest = hashlib.sha256(machine.slices[0].dram[at:at + size]).hexdigest()
        state = state_sha(image, machine.slices[0].dram)
        need(digest == record["raw_logits_sha256"] and state == record["state_sha256"],
             "Threaded real-weight probe differs from locked serial ISA")
        results.append({"workers": workers, "isa_wall_s": time.perf_counter() - start,
                        "output_sha256": digest, "state_sha256": state})
    out = folder / ("serial-threaded-" + str(time.time_ns()))
    out.mkdir(exist_ok=False)
    result = {"passed": True, "evidence": "isa-pc", "rows": results,
              "scope": "Real checkpoint, position 0; no hardware timing"}
    save(out / "report.json", result)
    print(json.dumps(results))
    print(out / "report.json")


def acceptance(reference_path, args):
    """Validate complete numeric evidence and emit a final immutable study report."""
    reference = validate_report(load(reference_path))
    need(reference.get("passed"), "ISA run has not finished successfully")
    folder = reference_path.parent.parent
    manifest = load(folder / "manifest.json")
    need(reference["manifest_sha256"] == sha(folder / "manifest.json"), "Manifest changed")
    candidate = load(args.subvocab)
    need(sha(args.subvocab) == manifest["subvocab_sha256"], "Frozen vocabulary artifact changed")
    need(candidate["weights_sha256"] == manifest["weights_sha256"] == sha(args.model / "model.safetensors"),
         "Model/subvocab provenance mismatch")
    need(candidate["tokenizer_sha256"] == sha(args.model / "tokenizer.json"), "Tokenizer changed")
    need(candidate["complete_gbnf"]["d128_aligned_rows"] == 512, "Frozen vocabulary alignment changed")
    need(candidate["frozen_source"]["commit"] == "5df138d157fc0f370f4346eb9237c46e1430267b",
         "B-neutral source is not the frozen commit")
    u, Image = make_types(Architecture.read(args.model / "config.json"))
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    tables, artifacts = {}, {}
    embedding = u.q.Weights(args.model)["model.embed_tokens.weight"]
    prior = load(GPU_REPORT)
    smoke = prior["smoke"]["response"]["backend_metrics"]["prompt_token_ids"]
    tb = prior["tb_rows"]["constrained"][0]
    tb_ids = tb["response"]["backend_metrics"]["prompt_token_ids"]

    class Capture:
        def __init__(self):
            self.regions = {}

        def __setitem__(self, region, value):
            self.regions[region.start] = value.tobytes()

    for mode, row in reference["modes"].items():
        image = Image(cfg, mode, manifest["capacity"])
        need(sha(folder / (mode + ".ddr")) == manifest["files"][mode + ".ddr"], "Packed image changed")
        compiled = {}
        need(row["representative_trace"]["case_id"] == tb["case_id"]
             and row["representative_trace"]["prompt_ids"] == tb_ids, "Representative frozen prompt changed")
        for session, records in row["traces"].items():
            expected_tokens = tb_ids if session == "tb" else smoke if session == "smoke" else smoke + [597]
            need([r["input_token_id"] for r in records] == expected_tokens, "Trace input sequence changed")
            for record in records:
                need(record["part"] in ("whole", "body"), "Unknown ISA trace part")
                key = record["position"], record["part"]
                if key not in compiled:
                    compiled[key] = pack_program(image.compile(*key))
                need((reference_path.parent / record["program_file"]).read_bytes() == compiled[key],
                     "Saved program differs from current compiler output")
                capture = Capture()
                put_inputs(image, capture, embedding[record["input_token_id"]], record["position"],
                           Architecture.read(args.model / "config.json"))
                raw, offset, regions = bytearray(), 0, []
                for name in ("x", "cos", "sin", "slide_cos", "slide_sin", "window_mask"):
                    address = image.io[name]
                    data = capture.regions[address]
                    raw.extend(data)
                    regions.append({"address": address, "length": len(data), "offset": offset})
                    offset += len(data)
                need(record["input_regions"] == regions
                     and (reference_path.parent / record["input_file"]).read_bytes() == raw,
                     "Saved host inputs differ from checkpoint embedding/RoPE/window")
                output = image.io["logits"] if record["part"] == "whole" else image.io["hidden"]
                need(record["output_address"] == output
                     and record["output_length"] == (2048 if record["part"] == "whole" else 8192),
                     "Trace output mapping changed")
                need(sha(reference_path.parent / record["raw_logits_file"]) == record["raw_logits_sha256"],
                     "Numeric trace output changed")
                for field in ("program_file", "input_file", "raw_logits_file"):
                    name = record[field]
                    need(Path(name).name == name, "Unsafe artifact path")
                    artifacts[name] = sha(reference_path.parent / name)
        print("Audited all input/program/output artifacts:", mode, flush=True)
        tables[mode] = {"image_bytes": image.nbytes, "image_mib": image.nbytes / 2**20,
                        "max_static_instructions": max(x["static_instructions"] for records in row["traces"].values()
                                                       for x in records),
                        "max_static_checked_instructions": max(p["instructions"] for p in
                                                               manifest["modes"][mode]["programs"].values()),
                        "smoke_output_ids": row["smoke_output_ids"], "reset_bitwise": row["reset_bitwise"],
                        "subvocab_bitwise": row["subvocab_bitwise"],
                        "logical_matrix_traffic": logical_matrix_traffic(image),
                        "representative_case": row["representative_trace"]["case_id"],
                        "representative_positions": len(row["representative_trace"]["steps"])}
    out = folder / ("acceptance-" + str(time.time_ns()))
    out.mkdir(exist_ok=False)
    report = {"passed": True, "evidence": "isa-pc", "hardware_performance": None,
              "isa_report": str(reference_path), "isa_report_sha256": sha(reference_path),
              "model_id": "LFM3-Omni-2B", "revision": REVISION, "weights_sha256": manifest["weights_sha256"],
              "capacity": manifest["capacity"], "target_arch_hash": hex(u.target.arch_hash(cfg)),
              "subvocab_ids": manifest["subvocab_ids"], "frozen_source": candidate["frozen_source"],
              "gpu_reference_sha256": sha(GPU_REPORT), "source_sha256": sha(__file__),
              "tables": tables, "artifact_hashes": artifacts,
              "scope": "Quantized ISA correctness; no FPGA execution or timing"}
    save(out / "report.json", report)
    shutil.copyfile(__file__, out / "lfm3_opentpu_baseline.source.py")
    print(out / "report.json")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=MODEL)
    parser.add_argument("--subvocab", type=Path, default=CANDIDATES)
    parser.add_argument("--capacity", type=int, default=1024)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--layout-only", action="store_true")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--isa-check", type=Path)
    parser.add_argument("--representative", action="store_true",
                        help="Also execute the complete first B-neutral prefix")
    parser.add_argument("--mode", choices=("all",) + MODES, default="all")
    parser.add_argument("--isa-workers", type=int, default=4, help="Independent ISA MM output-row workers; 1 is serial")
    parser.add_argument("--resume", type=Path, help="Reuse a fingerprinted successful smoke/replay report")
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--board", type=Path)
    parser.add_argument("--load-hardware", action="store_true")
    parser.add_argument("--collect", type=Path)
    parser.add_argument("--probe-isa", type=Path, help="Validate real-weight serial/threaded ISA equivalence")
    parser.add_argument("--acceptance", type=Path, help="Seal a completed full ISA report and capacity/traffic tables")
    args = parser.parse_args()
    need(not args.load_hardware or args.board, "--load-hardware is only valid with --board")
    if args.self_test:
        return 0 if self_test() else 1
    if args.prepare:
        prepare(args)
    elif args.isa_check:
        return 0 if isa_check(args.isa_check.resolve(), args)["passed"] else 1
    elif args.stage:
        stage(args.stage.resolve())
    elif args.board:
        return 0 if board(args.board.resolve(), args.load_hardware)["passed"] else 1
    elif args.collect:
        collect(args.collect.resolve())
    elif args.probe_isa:
        probe_isa(args.probe_isa.resolve(), args)
    elif args.acceptance:
        acceptance(args.acceptance.resolve(), args)
    else:
        parser.error("Select --prepare, --isa-check, or --self-test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
