"""Offline Qwen3 boundary, KV state, logical reset and capacity regression."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import argparse
import hashlib
import json
from pathlib import Path
import sys
import traceback

from tiny_qwen_baseline import ROOT, UPSTREAM, build_tiny_model, git
import numpy as np
from opentpu.llm.qwen3 import Engine, device_config
from opentpu.compiler import k_scale_bytes


def same(a, b):
    a, b = np.asarray(a), np.asarray(b)
    return a.shape == b.shape and bool(np.isfinite(a).all() and np.isfinite(b).all()
                                     and np.array_equal(a.view(np.uint32), b.view(np.uint32)))


def kv_state(engine, count):
    """Canonical active INT8 KV bytes, independent of host/device table placement.

    Deliberately supports this test's Qwen3 single-slice WG=1 layout only.
    Future cache bytes are excluded: a logical reset need not erase them.
    """
    cfg, img, spec = engine.cfg, engine.image, engine.spec
    assert cfg.S == cfg.WG == 1 and count <= engine.cap
    chunks = []
    for layer in range(spec.layers):
        base = img._off(layer).const
        lofs = img.bofs[img.lf[layer]]
        for head in lofs["kv"]:
            for kind, size in (("k", count * spec.head_dim),
                               ("ks", count * k_scale_bytes(spec.head_dim, cfg.D)),
                               ("vs", 4 * count)):
                chunks.append(engine.backend.read(0, base + head[kind], size))
            vt = engine.backend.read(0, base + head["vt"], spec.head_dim * engine.cap)
            chunks.append(vt.reshape(spec.head_dim, engine.cap)[:, :count].copy().ravel())
    return np.concatenate(chunks)


def hash_array(a):
    return hashlib.sha256(a.tobytes()).hexdigest()


def run(out, report):
    _, weights, spec, torch, transformers = build_tiny_model()
    cap, rows = 384, 8
    def make(resident=False):
        cfg = device_config(spec, cap, S=1, rows=rows, lookup=resident)
        return Engine(spec, weights, cap=cap, cfg=cfg, rows=rows,
                      pipeline=False, resident=resident)

    def save():
        report["passed"] = bool(report["cases"]) and all(c["passed"] for c in report["cases"])
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    arrays = {}
    def record(name, checks, **facts):
        passed = all(bool(v) for v in checks.values())
        report["cases"].append(dict(name=name, checks=checks, passed=passed, **facts))
        save()
        print(f"{name}: {'PASS' if passed else 'FAIL'}", flush=True)

    tokens = [int(t) for t in np.random.default_rng(19).integers(0, spec.vocab, cap)]
    report.update(torch=torch.__version__, transformers=transformers.__version__,
                  numpy=np.__version__, spec=asdict(spec), token_seed=19, token_ids=tokens,
                  capacity=cap, rows=rows, state_format="INT8 KV, S=1, WG=1")
    weight_hash = hashlib.sha256()
    for name, value in sorted(weights.items()):
        weight_hash.update(name.encode()); weight_hash.update(value.tobytes())
    report["weights_sha256"] = weight_hash.hexdigest()
    reference = make()
    report["config"] = asdict(reference.cfg)
    report["attention_block"] = reference.block
    expected, states = [], {}
    checkpoints = (7, 8, 9, 255, 256, 257, 259, cap)
    for i, token in enumerate(tokens):
        expected.append(reference.step(token).copy())
        if i + 1 in checkpoints:
            states[i + 1] = kv_state(reference, i + 1)
        if (i + 1) % 32 == 0:
            print(f"Reference: {i + 1}/{cap} tokens", flush=True)
    expected = np.stack(expected)
    arrays["reference_logits"] = expected

    for length in (7, 8, 9, 255, 256, 257):
        candidate = make()
        got = candidate.prefill(tokens[:length])
        arrays[f"prefill_{length}"] = got
        cache = kv_state(candidate, length)
        record(f"prefill_length_{length}",
               dict(logits_bitwise=same(got, expected[length - 1]),
                    active_kv_bytes_equal=bool(np.array_equal(cache, states[length])),
                    correct_position=candidate.pos == length),
               kv_sha256=hash_array(cache), input_length=length)

    # One program per attention bucket rather than per token position.
    resident = make(True)
    got = resident.prefill(tokens[:249])
    boundary = []
    for pos in range(249, 259):
        boundary.append(resident.step(tokens[pos]).copy())
    arrays["resident_boundary_logits"] = np.stack(boundary)
    record("resident_decode_crosses_256",
           dict(resident_active=resident.resident,
                prefill_bitwise=same(got, expected[248]),
                decode_bitwise=same(boundary, expected[249:259]),
                active_kv_bytes_equal=bool(np.array_equal(kv_state(resident, 259), states[259])),
                both_program_buckets_compiled=sorted(resident._decodes) == [1, 2],
                correct_position=resident.pos == 259),
           positions=list(range(249, 259)), compiled_buckets=sorted(resident._decodes))

    # Compare reset reuse with a genuinely fresh session and with a no-reset control.
    session_b = [int(t) for t in np.random.default_rng(29).integers(0, spec.vocab, 9)]
    report["session_b_token_ids"] = session_b
    fresh = make()
    b_logits = np.stack([fresh.step(t).copy() for t in session_b])
    full_cache_before = kv_state(resident, cap).copy()
    resident.reset()
    position_after_reset = resident.pos
    cache_retained = bool(np.array_equal(full_cache_before, kv_state(resident, cap)))
    reset_logits = np.stack([resident.step(t).copy() for t in session_b])
    arrays["fresh_session_b"] = b_logits
    arrays["reset_session_b"] = reset_logits
    record("reset_after_long_session",
           dict(position_reset_to_zero=position_after_reset == 0,
                kv_bytes_physically_retained=cache_retained,
                logits_bitwise_fresh=same(reset_logits, b_logits),
                active_kv_bytes_equal=bool(np.array_equal(kv_state(resident, 9), kv_state(fresh, 9))),
                correct_position=resident.pos == 9))
    # Long context in reference remains live; it must influence B without reset.
    # Use another engine because reference is already full.
    control = make()
    control.prefill(tokens[:32])
    no_reset = np.stack([control.step(t).copy() for t in session_b])
    arrays["no_reset_session_b"] = no_reset
    record("negative_control_without_reset",
           dict(history_has_observable_effect=not same(no_reset, b_logits),
                correct_position=control.pos == 41),
           max_abs_difference=float(np.max(np.abs(no_reset - b_logits))))

    # Last legal token + rejected extra step; no accidental extra state writes.
    resident_full = make(True)
    resident_full.prefill(tokens[:cap - 2])
    last = [resident_full.step(t).copy() for t in tokens[cap - 2:]]
    before = [s.dram.copy() for s in resident_full.backend.machine.slices]
    error = None
    try:
        resident_full.step(5)
    except RuntimeError as exc:
        error = str(exc)
    record("capacity_384_and_overflow",
           dict(last_legal_logits_bitwise=same(last, expected[cap - 2:]),
                final_active_kv_equal=bool(np.array_equal(kv_state(resident_full, cap), states[cap])),
                clear_overflow_error=error == "KV cache full",
                position_unchanged=resident_full.pos == cap,
                dram_unchanged=all(np.array_equal(a, s.dram) for a, s in zip(before, resident_full.backend.machine.slices))),
           overflow_error=error, compiled_buckets=sorted(resident_full._decodes))
    np.savez_compressed(out / "outputs.npz", **arrays)
    save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    out = (args.output or ROOT / "output" / "qwen-state" / now.strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(created_utc=now.isoformat(), backend="isa", random_weights=True,
                  hardware_performance_measured=False, python=sys.version,
                  cases=[], passed=False, completed=False)
    try:
        # Shared git() returns None for missing Git or failed metadata commands.
        report.update(git_commit=git("rev-parse", "HEAD"), git_status=git("status", "--short"),
                      git_branch=git("branch", "--show-current"))
        paths = [*sorted((ROOT / "tools").glob("*.py")),
                 *sorted((UPSTREAM / "opentpu").rglob("*.py"))]
        manifest = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        (out / "source-sha256.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        run(out, report)
        report["completed"] = True
    except Exception:
        report.update(passed=False, error=traceback.format_exc())
        print(report["error"], flush=True)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] and report["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
