"""E4-A bridge to the existing LFM3 adapter and real OpenTPU ISA execution.

Supports checkpoint arrays without PyTorch and a labelled reduced random fixture.
Does not modify the existing adapter, compiler, simulator or target configuration.
"""

from dataclasses import replace
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[2]


def adapter():
    name = "_lsn_lfm3_adapter"
    if name not in sys.modules:
        path = ROOT / "boards/zcu102/lfm3_opentpu_baseline.py"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


class NumpyCheckpoint:
    """Lazy F32/F16/BF16 safetensors reader; large matrices are not cached.

    The team adapter validates tensor shapes. Files remain read-only memmaps.
    This avoids installing a GPU framework just to pack a CPU ISA image.
    """

    def __init__(self, folder):
        self.tensors = {}
        self.files = {}
        for path in sorted(Path(folder).glob("*.safetensors")):
            with path.open("rb") as stream:
                length = int.from_bytes(stream.read(8), "little")
                if not 0 < length <= min(64 << 20, path.stat().st_size - 8):
                    raise ValueError(f"Invalid safetensors header: {path.name}")
                header = json.loads(stream.read(length))
            self.files[path] = np.memmap(path, mode="r", dtype=np.uint8)
            for key, desc in header.items():
                if key == "__metadata__":
                    continue
                key = key.replace("model.language_model.", "model.", 1)
                if key in self.tensors:
                    raise ValueError(f"Duplicate tensor: {key}")
                self.tensors[key] = (path, 8 + length, desc)
        if not self.tensors:
            raise FileNotFoundError("No .safetensors checkpoint files in supplied model directory")

    def __getitem__(self, key):
        path, base, desc = self.tensors[key]
        dtype = {"F32": "<f4", "F16": "<f2", "BF16": "<u2"}.get(desc["dtype"])
        if dtype is None:
            raise ValueError(f"Unsupported checkpoint dtype: {desc['dtype']}")
        start, end = desc["data_offsets"]
        shape = tuple(desc["shape"])
        size = int(np.prod(shape)) * np.dtype(dtype).itemsize
        if start < 0 or end - start != size or base + end > len(self.files[path]):
            raise ValueError(f"Invalid tensor span: {key}")
        result = self.files[path][base + start:base + end].view(dtype).reshape(shape)
        if desc["dtype"] == "BF16":
            result = (result.astype(np.uint32) << 16).view(np.float32)
        else:
            result = result.astype(np.float32, copy=True)
        if not np.isfinite(result).all():
            raise ValueError(f"Non-finite checkpoint values: {key}")
        return result

    def close(self):
        for mapped in self.files.values():
            mapped._mmap.close()
        self.files.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def reduced_architecture():
    """Scaled numerical fixture, explicitly not the official 2B configuration."""
    B = adapter()
    return B.Architecture(128, 256, 2, 1, 128, 128,
                          ("conv", "full_attention", "sliding_attention"),
                          7, 1e-5, 8, 1e6, 1e4, 0.5)


class RandomWeights:
    def __init__(self, architecture, seed=17):
        B = adapter()
        self.schema = object.__new__(B.Weights)
        self.schema.architecture = architecture
        self.seed = seed

    def __getitem__(self, key):
        key = key.replace("q_layernorm.weight", "q_norm.weight")
        key = key.replace("k_layernorm.weight", "k_norm.weight")
        key = key.replace("self_attn.out_proj.weight", "self_attn.o_proj.weight")
        shape = self.schema.shape(key)
        digest = hashlib.sha256(f"{self.seed}:{key}".encode()).digest()
        rng = np.random.default_rng(int.from_bytes(digest[:8], "little"))
        if "norm.weight" in key:
            return (1 + 0.02 * rng.normal(size=shape)).astype(np.float32)
        scale = 0.2 if key == "model.embed_tokens.weight" else 0.04
        return (scale * rng.normal(size=shape)).astype(np.float32)


class LFM3ISATarget:
    """Single-row adapter; each feed really compiles and executes ISA instructions."""

    def __init__(self, architecture, weights, mode="fp4-subvocab", capacity=128,
                 vocab_ids=None, progress=None, packed_cache=None):
        B = self.B = adapter()
        self.a, self.weights = architecture, weights
        self.u, Image = B.make_types(architecture)
        # Upstream treats ':' as a target-variant separator, including Windows drives.
        cfg = self.u.target.config(os.path.relpath(ROOT / "configs/zcu102-qwen3-d128.toml"))
        # Software-only address budget; never presented as a deployable board image.
        cfg = replace(cfg, DRAM_BYTES=2 << 30)
        vocab = architecture.vocab if vocab_ids is None else B.aligned(len(vocab_ids))
        self.image = Image(cfg, mode, cap=capacity, vocab=vocab)
        self.cfg = replace(cfg, DRAM_BYTES=B.aligned(self.image.nbytes, 4096))
        self.programs = {}
        self.output_ids = tuple(range(architecture.vocab) if vocab_ids is None else vocab_ids)
        if len(set(self.output_ids)) != len(self.output_ids) or not self.output_ids:
            raise ValueError("Output vocabulary must be nonempty and unique")
        if any(type(t) is not int or not 0 <= t < architecture.vocab for t in self.output_ids):
            raise ValueError("Output token outside checkpoint vocabulary")
        # Entire embedding table is reusable for host lookup and tied output packing.
        self.embedding = weights["model.embed_tokens.weight"]
        if self.embedding.shape != (architecture.vocab, architecture.hidden):
            raise ValueError("Embedding geometry mismatch")

        class OutputWeights:
            def __getitem__(inner, key):
                if key == "model.embed_tokens.weight":
                    if vocab_ids is None:
                        return self.embedding
                    rows = np.zeros((vocab, architecture.hidden), np.float32)
                    rows[:len(self.output_ids)] = self.embedding[list(self.output_ids)]
                    return rows
                return weights[key]

        cache_path = Path(packed_cache) if packed_cache else None
        identity = None
        if cache_path:
            from dataclasses import asdict
            source = getattr(weights, 'source', None)
            if not isinstance(source, NumpyCheckpoint):
                raise ValueError('Persistent cache requires fingerprinted checkpoint files')
            files = {str(p): B.sha(p) for p in source.files}
            code = {str(p.relative_to(ROOT)): B.sha(p) for p in
                    [Path(__file__), ROOT / 'boards/zcu102/lfm3_opentpu_baseline.py',
                     *sorted((ROOT / 'third_party/opentpu/opentpu').rglob('*.py'))]}
            identity = hashlib.sha256(json.dumps({'architecture': asdict(architecture),
                'config': asdict(cfg), 'mode': mode, 'cap': capacity,
                'ids': self.output_ids, 'weights': files, 'code': code,
                'numpy': np.__version__}, sort_keys=True).encode()).hexdigest()
        meta = cache_path.with_suffix('.json') if cache_path else None
        if cache_path and cache_path.exists() and meta.exists():
            saved = json.loads(meta.read_text(encoding='utf-8'))
            if saved['identity'] != identity or cache_path.stat().st_size != self.image.nbytes or B.sha(cache_path) != saved['sha256']:
                raise ValueError('Packed cache differs from checkpoint/code/config; choose a new cache path')
            if progress:
                progress('Loading fingerprinted packed ISA image cache')
            self.packed = np.memmap(cache_path, mode='r', dtype=np.uint8)
        else:
            if progress:
                progress(f"Packing ISA image: {self.image.nbytes:,} bytes")
            self.packed = self.image.build(OutputWeights())[0]
            if cache_path:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                if cache_path.exists() or meta.exists():
                    raise FileExistsError('Incomplete cache already exists; choose a new path')
                self.packed.tofile(cache_path)
                meta.write_text(json.dumps({'identity': identity, 'sha256': B.sha(cache_path)}, indent=2), encoding='utf-8')
                if progress:
                    progress('Packed image cache saved and fingerprinted')
        self.progress = progress
        self.reset()

    @classmethod
    def from_checkpoint(cls, folder, **kwargs):
        B = adapter()
        architecture = B.Architecture.read(Path(folder) / "config.json")
        weights = object.__new__(B.Weights)
        weights.source = NumpyCheckpoint(folder)
        weights.ids = None
        weights.architecture = architecture
        return cls(architecture, weights, **kwargs)

    def reset(self):
        from opentpu.isasim import Machine
        self.machine = Machine(self.cfg, [[]], [self.packed])
        self.dram = self.machine.slices[0].dram
        self.position = 0
        self.records = []

    def feed(self, token, position):
        if type(token) is not int or not 0 <= token < self.a.vocab:
            raise ValueError("Input token outside vocabulary")
        if position != self.position or position >= self.image.cap:
            raise ValueError("Unexpected absolute input position")
        start = time.perf_counter()
        if position not in self.programs:
            self.programs[position] = self.image.compile(position)
        program = self.programs[position]
        if len(program) > 4096:
            raise ValueError("Program exceeds reference IMEM limit")
        self.B.put_inputs(self.image, self.dram, self.embedding[token], position, self.a)
        self.machine.load([program]).run()
        self.position += 1
        addr = self.image.io["logits"]
        logits = self.dram[addr:addr + 4 * len(self.output_ids)].copy().view("<f4")
        if not np.isfinite(logits).all():
            raise ValueError("Non-finite ISA logits")
        # Deterministic global-ID tie break, including a reordered subset.
        maximum = logits.max()
        decision = min(self.output_ids[i] for i in np.flatnonzero(logits == maximum))
        self.records.append({"position": position, "input_token": token, "decision": decision,
                             "logits_sha256": hashlib.sha256(logits.tobytes()).hexdigest(),
                             "state_sha256": self.state_digest(),
                             "static_instructions": len(program),
                             "dynamic_instructions": int(self.machine.slices[0].icount),
                             "isa_wall_s": time.perf_counter() - start})
        if self.progress:
            self.progress(f"ISA position {position}: input={token}, next={decision}, "
                          f"wall={self.records[-1]['isa_wall_s']:.2f}s")
        return decision

    def prefill(self, tokens):
        if not tokens:
            raise ValueError("Prompt cannot be empty")
        if self.position:
            raise ValueError("Prefill requires a reset Target")
        for token in tokens:
            result = self.feed(token, self.position)
        return result

    def state_digest(self):
        return self.B.state_sha(self.image, self.dram)

    def checkpoint(self):
        """CPU reference snapshot; full state copies, not a hardware transfer plan."""
        return {"position": self.position, "records": copy.deepcopy(self.records),
                "regions": [(addr, self.dram[addr:addr + size].copy())
                            for addr, size in self.B.state_regions(self.image)]}

    def restore(self, checkpoint):
        for addr, data in checkpoint["regions"]:
            self.dram[addr:addr + len(data)] = data
        self.position = checkpoint["position"]
        self.records = copy.deepcopy(checkpoint["records"])
