"""Offline random-weight Qwen3 integration check; never downloads a checkpoint."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "third_party" / "opentpu"
sys.path.insert(0, str(UPSTREAM))
for key in ("OTPU_IMAGE_CACHE", "OTPU_IMG_CACHE", "OTPU_PROG_CACHE"):
    os.environ[key] = "0"
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import numpy as np


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def cosine(a, b):
    a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
    denominator = np.linalg.norm(a, axis=-1) * np.linalg.norm(b, axis=-1)
    # A zero vector has no direction; score it 0 rather than NaN or a false match.
    scores = np.divide(np.sum(a * b, axis=-1), denominator,
                       out=np.zeros_like(denominator), where=denominator != 0)
    return float(np.min(scores))


def build_tiny_model():
    """Shared deterministic fixture for the integration and state regressions."""
    import torch
    import transformers
    from opentpu.llm.qwen3 import Spec

    torch.manual_seed(0)
    torch.set_num_threads(1)
    hc = transformers.Qwen3Config(
        hidden_size=256, num_hidden_layers=2, num_attention_heads=4,
        num_key_value_heads=2, head_dim=128, intermediate_size=512, vocab_size=1000,
        rms_norm_eps=1e-6, rope_theta=1e6, tie_word_embeddings=True,
        max_position_embeddings=4096, attention_dropout=0.0, bos_token_id=1, eos_token_id=2)
    model = transformers.Qwen3ForCausalLM(hc).float().eval()
    model.config._attn_implementation = "eager"
    with torch.no_grad():
        for name, value in model.named_parameters():
            if "norm" in name:
                value.copy_(1 + .1 * torch.randn_like(value))
    weights = {k: v.detach().float().numpy() for k, v in model.state_dict().items()}
    spec = Spec(256, 2, 4, 2, 128, 512, 1000, bos=1, eos=(2,))
    return model, weights, spec, torch, transformers


def run(out, report):
    from opentpu.llm.qwen3 import Engine, device_config, reference_logits, emulated_logits
    model, weights, spec, torch, transformers = build_tiny_model()
    weight_hash = hashlib.sha256()
    for name, value in sorted(weights.items()):
        weight_hash.update(name.encode())
        weight_hash.update(value.tobytes())
    def engine():
        cfg = device_config(spec, 256, S=1, rows=8)
        return Engine(spec, weights, cap=256, cfg=cfg, rows=8, pipeline=False)
    tokens = [int(t) for t in np.random.default_rng(0).integers(0, 1000, 12)]
    report.update(torch=torch.__version__, transformers=transformers.__version__,
                  numpy=np.__version__, seed=0, prompt_token_ids=tokens,
                  spec=asdict(spec), weights_sha256=weight_hash.hexdigest(),
                  parameter_count=sum(p.numel() for p in model.parameters()),
                  thresholds=dict(reference_hf_max_abs=1e-4, isa_hf_min_cosine=.998,
                                  isa_quantized_min_cosine=.9995,
                                  prefill_step_bitwise_equal_required=True,
                                  decode_step_bitwise_equal_required=True))

    with torch.no_grad():
        hf = model(torch.tensor([tokens])).logits[0].numpy()
    reference = reference_logits(spec, weights, tokens)
    step_engine = engine()
    step = np.stack([step_engine.step(t) for t in tokens])
    emulated = emulated_logits(spec, weights, tokens, S=step_engine.cfg.S)
    report["config"] = asdict(step_engine.cfg)
    results = dict(reference_hf_max_abs=float(np.max(np.abs(reference - hf))),
                   isa_hf_min_cosine=cosine(step, hf),
                   isa_quantized_min_cosine=cosine(step, emulated))
    checks = dict(reference_matches_hf=results["reference_hf_max_abs"] < 1e-4,
                  isa_matches_hf=results["isa_hf_min_cosine"] > .998,
                  isa_matches_quantized=results["isa_quantized_min_cosine"] > .9995)
    print("Reference and step checks:", checks, flush=True)

    # Upstream requires chunked prefill to agree bit for bit with token-wise steps.
    batch_engine = engine()
    prefill = batch_engine.prefill(tokens)
    prompt_logits = prefill.copy()
    results["prefill_step_min_cosine"] = cosine(prefill, step[-1])
    results["prefill_step_bitwise_equal"] = bool(np.array_equal(prefill.view(np.uint32), step[-1].view(np.uint32)))
    checks["prefill_matches_steps"] = results["prefill_step_bitwise_equal"]

    # Teacher-forced comparison: both paths receive exactly the same generated IDs.
    # No text quality claim: the model is randomly initialized.
    generated, decode, step_decode = [], [], []
    for _ in range(4):
        token = int(np.argmax(prefill))
        generated.append(token)
        prefill = batch_engine.step(token)
        other = step_engine.step(token)
        decode.append(prefill)
        step_decode.append(other)
    results["decode_step_min_cosine"] = cosine(decode, step_decode)
    checks["decode_matches_steps"] = bool(np.array_equal(np.asarray(decode).view(np.uint32),
                                                         np.asarray(step_decode).view(np.uint32)))
    checks["positions_advanced"] = batch_engine.pos == step_engine.pos == len(tokens) + 4

    replay = engine()
    repeated = np.stack([replay.step(t) for t in tokens])
    checks["fresh_engine_replay_bitwise_equal"] = bool(np.array_equal(step.view(np.uint32), repeated.view(np.uint32)))
    arrays = dict(hf=hf, reference=reference, isa_step=step, quantized_emulation=emulated,
                  prefill=prompt_logits, decode=np.stack(decode), step_decode=np.stack(step_decode))
    checks["all_outputs_finite"] = all(bool(np.isfinite(v).all()) for v in arrays.values())
    np.savez_compressed(out / "outputs.npz", **arrays)
    report.update(results=results, checks=checks, generated_token_ids=generated,
                  final_position=batch_engine.pos, passed=all(checks.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    out = (args.output or ROOT / "output" / "tiny-qwen" / now.strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(created_utc=now.isoformat(), backend="isa", random_weights=True,
                  checkpoint_downloaded=False, hardware_performance_measured=False,
                  python=sys.version, executable=sys.executable, platform=platform.platform(),
                  passed=False)
    try:
        report.update(git_commit=git("rev-parse", "HEAD"), git_branch=git("branch", "--show-current"),
                      git_status=git("status", "--short"))
        paths = [Path(__file__), *sorted((UPSTREAM / "opentpu").rglob("*.py"))]
        hashes = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        (out / "source-sha256.json").write_text(json.dumps(hashes, indent=2), encoding="utf-8")
        run(out, report)
    except Exception:
        report["error"] = traceback.format_exc()
        print(report["error"], flush=True)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
