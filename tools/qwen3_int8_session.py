"""Step 4: real INT8 prefill, autoregressive decode and independent-session reset."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import gc
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
from unittest.mock import patch

from qwen3_int8_baseline import ROOT, UPSTREAM, sha, save, git, compare, progress_weights

STAGES = ("isa", "hf", "golden")


def decode_isa(engine, initial_logits, limit, eos, label):
    """Last sampled token is deliberately not fed back at EOS or the length limit."""
    import numpy as np
    decisions, tokens = [], []
    logits = initial_logits
    for i in range(limit):
        decisions.append(logits.copy())
        token = int(np.argmax(logits))
        tokens.append(token)
        print(f"{label}: generated {i + 1}/{limit}, token={token}", flush=True)
        if token in eos or i + 1 == limit:
            break
        logits = engine.step(token)
    return tokens, np.stack(decisions)


def isa_session(out, config):
    import numpy as np
    from transformers import AutoTokenizer
    from opentpu.llm import qwen3 as Q3
    from opentpu import imgcache as IC
    from qwen_state_regression import same, kv_state

    # Imported helpers disable caches; enable only the upstream whole-image cache here.
    os.environ["OTPU_IMG_CACHE"] = str(Path(config["cache_root"]) / "images")
    os.environ["OTPU_IMG_CACHE_GB"] = "4"
    model_dir = Path(config["asset_directory"])
    tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
    spec = Q3.Spec.from_hf(model_dir)
    weights = progress_weights(Q3.load_weights(model_dir))
    weights.model_dir = model_dir
    cfg = Q3.device_config(spec, config["capacity"], S=1, rows=config["prefill_rows"],
                           wformat="int8", head_format="int8")
    image_builds = []
    def make():
        print("Opening fresh INT8 Engine", flush=True)
        e = Q3.Engine(spec, weights, cap=config["capacity"], cfg=cfg,
                      rows=config["prefill_rows"], wformat="int8", head_format="int8", pipeline=False)
        image_builds.append(dict(cache_result=IC.last[0], image_bytes=e.image.nbytes))
        return e

    arrays, checks, sessions = {}, {}, {}
    a, b = config["sessions"]["A"], config["sessions"]["B"]
    reference = make()
    print("A: token-wise reference prompt", flush=True)
    ref_logits = [reference.step(t).copy() for t in a["token_ids"]]
    prompt_kv = kv_state(reference, reference.pos).copy()
    ref_tokens, ref_decisions = decode_isa(reference, ref_logits[-1], a["max_new_tokens"], spec.eos, "A reference")
    ref_final_kv = kv_state(reference, reference.pos).copy()
    ref_position = reference.pos
    # Drop this 1 GiB simulator before opening the independent prefill path.
    del reference; gc.collect()

    candidate = make()
    print("A: chunked prefill", flush=True)
    prefill = candidate.prefill(a["token_ids"], chunk=config["chunk"])
    chunk_rows = [s.get("rows", 1) for s in candidate.stats]
    checks.update(A_prefill_logits_bitwise=same(prefill, ref_logits[-1]),
                  A_prefill_kv_equal=bool(np.array_equal(kv_state(candidate, candidate.pos), prompt_kv)),
                  A_actual_chunks=chunk_rows == [3, 2],
                  A_prefill_position=candidate.pos == len(a["token_ids"]))
    tokens, decisions = decode_isa(candidate, prefill, a["max_new_tokens"], spec.eos, "A chunked")
    checks.update(A_decode_logits_bitwise=same(decisions, ref_decisions),
                  A_generated_ids_equal=tokens == ref_tokens,
                  A_decode_kv_equal=bool(np.array_equal(kv_state(candidate, candidate.pos), ref_final_kv)),
                  A_decode_position=candidate.pos == ref_position == len(a["token_ids"]) + len(tokens) - 1,
                  A_multiple_generated_tokens=len(tokens) >= 2)
    arrays.update(A=decisions, A_step=ref_decisions, A_prefill=prefill, A_step_prefill=ref_logits[-1])
    sessions["A"] = dict(prompt=a["prompt"], prompt_token_ids=a["token_ids"],
        generated_token_ids=tokens, generated_text=tokenizer.decode(tokens),
        processed_history=a["token_ids"] + tokens[:-1], final_position=candidate.pos,
        stopped_on_eos=tokens[-1] in spec.eos, observed_prefill_chunks=chunk_rows)

    before = kv_state(candidate, config["capacity"]).copy()
    candidate.reset()
    checks["reset_position_zero"] = candidate.pos == 0
    retained = bool(np.array_equal(before, kv_state(candidate, config["capacity"])))
    print("B: fresh independent reference", flush=True)
    fresh = make()
    b_ref = [fresh.step(t).copy() for t in b["token_ids"]]
    b_kv = kv_state(fresh, fresh.pos).copy()
    b_tokens, b_decisions = decode_isa(fresh, b_ref[-1], b["max_new_tokens"], spec.eos, "B fresh")
    b_final_kv = kv_state(fresh, fresh.pos).copy()
    b_pos = fresh.pos
    # A no-reset negative control, reusing this engine rather than holding a third one.
    fresh.reset()
    fresh.prefill(a["token_ids"], chunk=config["chunk"])
    no_reset = [fresh.step(t).copy() for t in b["token_ids"]]
    checks["negative_control_history_detected"] = (bool(np.isfinite(no_reset).all())
                                                   and not same(no_reset[-1], b_ref[-1]))
    negative_difference = float(np.max(np.abs(no_reset[-1] - b_ref[-1])))
    del fresh; gc.collect()

    print("B: reused Engine after reset", flush=True)
    b_prefill = candidate.prefill(b["token_ids"], chunk=config["chunk"])
    checks.update(B_reset_prefill_logits_bitwise=same(b_prefill, b_ref[-1]),
                  B_reset_prefill_kv_equal=bool(np.array_equal(kv_state(candidate, candidate.pos), b_kv)))
    got_b, got_b_decisions = decode_isa(candidate, b_prefill, b["max_new_tokens"], spec.eos, "B reset")
    checks.update(B_reset_decode_logits_bitwise=same(got_b_decisions, b_decisions),
                  B_reset_generated_ids_equal=got_b == b_tokens,
                  B_reset_decode_kv_equal=bool(np.array_equal(kv_state(candidate, candidate.pos), b_final_kv)),
                  B_reset_position=candidate.pos == b_pos == len(b["token_ids"]) + len(got_b) - 1,
                  B_multiple_generated_tokens=len(got_b) >= 2)
    arrays.update(B=got_b_decisions, B_fresh=b_decisions, B_prefill=b_prefill, B_fresh_prefill=b_ref[-1])
    sessions["B"] = dict(prompt=b["prompt"], prompt_token_ids=b["token_ids"],
        generated_token_ids=got_b, generated_text=tokenizer.decode(got_b),
        processed_history=b["token_ids"] + got_b[:-1], final_position=candidate.pos,
        stopped_on_eos=got_b[-1] in spec.eos)
    checks["decoded_text_nonempty_no_replacement_char"] = all(
        s["generated_text"].strip() and "\ufffd" not in s["generated_text"] for s in sessions.values())
    return arrays, dict(checks=checks, sessions=sessions, config=asdict(cfg),
        image_bytes=candidate.image.nbytes, allocated_dram_bytes_per_slice=cfg.DRAM_BYTES,
        original_kv_bytes_retained_after_reset=retained,
        negative_control_max_abs_difference=negative_difference, image_builds=image_builds,
        note="Text decoding check is basic; quoted text remains available for human readability review")


def hf_session(out, config, golden_mode=False):
    import numpy as np
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from opentpu.llm.qwen3 import Spec

    tokenizer = AutoTokenizer.from_pretrained(config["asset_directory"], local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(config["asset_directory"], local_files_only=True,
        use_safetensors=True, trust_remote_code=False, dtype=torch.float32, attn_implementation="eager").eval()
    torch.set_num_threads(config["threads"])
    isa = json.loads((out / "isa-stage.json").read_text(encoding="utf-8"))
    arrays, details = {}, {}
    if golden_mode:
        spec = importlib.util.spec_from_file_location("step4_official_validate", UPSTREAM / "tools/validate.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        golden = module.Golden(model, Spec.from_hf(Path(config["asset_directory"])),
                               wformat="int8", head_format="int8", D=128)
        golden.set("quant")
    for name, session in isa["sessions"].items():
        print(f"{'Golden' if golden_mode else 'HF FP32'} session {name}", flush=True)
        history = session["processed_history"]
        start = len(session["prompt_token_ids"]) - 1
        if golden_mode:
            golden.noise = False
            arrays[name] = golden.logits(history)[start:]
            golden.noise = True
            arrays[name + "_floor"] = golden.logits(history)[start:]
            golden.noise = False
        else:
            with torch.inference_mode():
                arrays[name] = model(torch.tensor([history]), use_cache=False).logits[0, start:].numpy()
                # Independent HF greedy rollout, in addition to the common-history comparison.
                result = model(torch.tensor([session["prompt_token_ids"]]), use_cache=True)
                tokens = []
                eos = model.generation_config.eos_token_id
                eos = [eos] if isinstance(eos, int) else eos
                for i in range(config["sessions"][name]["max_new_tokens"]):
                    token = int(result.logits[0, -1].argmax())
                    tokens.append(token)
                    if token in eos or i + 1 == config["sessions"][name]["max_new_tokens"]:
                        break
                    result = model(torch.tensor([[token]]), past_key_values=result.past_key_values, use_cache=True)
            details[name] = dict(generated_token_ids=tokens, generated_text=tokenizer.decode(tokens),
                                 ids_equal_to_isa=tokens == session["generated_token_ids"])
    return arrays, dict(independent_hf_generation=details,
                        teacher_forcing="ISA prompt plus ISA generated IDs except the final unconsumed ID")


def worker(stage, out, config):
    import numpy as np
    import psutil
    import requests
    import torch
    torch.set_num_threads(config["threads"])
    meta = dict(stage=stage, passed=False)
    try:
        with patch.object(requests.sessions.Session, "request", side_effect=RuntimeError("HTTP forbidden")):
            arrays, facts = isa_session(out, config) if stage == "isa" else hf_session(out, config, stage == "golden")
        if not arrays or not all(np.isfinite(v).all() for v in arrays.values()):
            raise ValueError("Nonfinite or empty outputs")
        np.savez_compressed(out / f"{stage}.npz", **arrays)
        meta.update(facts, passed=True, output_sha256=sha(out / f"{stage}.npz"))
    except Exception:
        meta["error"] = traceback.format_exc()
        print(meta["error"], flush=True)
    meta["worker_peak_wset_bytes"] = getattr(psutil.Process().memory_info(), "peak_wset", None)
    save(out / f"{stage}-stage.json", meta)
    return 0 if meta["passed"] else 1


def assess(isa, hf, golden, meta, config):
    import numpy as np
    checks = dict(meta["checks"])
    comparisons = {}
    for name in config["sessions"]:
        raw = compare(hf[name], isa[name])
        quant = compare(golden[name], isa[name])
        floor = compare(golden[name], golden[name + "_floor"])
        mean_kl = float(np.mean(quant["kl_per_position"]))
        floor_kl = max(0., float(np.mean(floor["kl_per_position"])))
        limit = max(config["golden_kl_multiplier"] * floor_kl, config["golden_kl_floor"])
        checks[name + "_golden_relative_kl"] = bool(np.isfinite(mean_kl) and mean_kl <= limit)
        checks[name + "_golden_top1"] = quant["top1_agreement"] >= config["golden_min_top1_agreement"]
        comparisons[name] = dict(hf_fp32_vs_isa=raw, golden_vs_isa=quant,
            golden_vs_one_ulp_noise=floor, mean_kl=mean_kl, floor_mean_kl=floor_kl, kl_limit=limit)
    checks["all_saved_outputs_finite"] = all(np.isfinite(z[k]).all() for z in (isa, hf, golden) for k in z.files)
    return {k: bool(v) for k, v in checks.items()}, comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/qwen3-int8-session.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", choices=STAGES)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    if args.worker:
        return worker(args.worker, args.output.resolve(), config)
    import psutil
    import numpy as np
    from transformers import AutoTokenizer
    from prepare_qwen_assets import external_directory, file_record
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    out = (args.output or ROOT / "output" / "qwen3-session" / stamp).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(created_utc=now.isoformat(), passed=False, completed=False, backend="isa",
                  hardware_performance_measured=False, configuration=config, stages=[],
                  git_commit=git("rev-parse", "HEAD"), git_status=git("status", "--short"))
    try:
        if (config["wformat"], config["head_format"], config["slices"], config["sampling"]) != ("int8", "int8", 1, "greedy"):
            raise ValueError("Only the approved single-slice INT8 greedy configuration is supported")
        model_dir = external_directory(Path(config["asset_directory"]))
        cache_root = external_directory(Path(config["cache_root"]))
        lock_path = ROOT / config["asset_lock"]
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        if (lock["model_id"], lock["revision"]) != (config["model_id"], config["revision"]):
            raise ValueError("Asset lock mismatch")
        assets = []
        for f in lock["files"]:
            record = file_record(model_dir / f["path"], f)
            if record["sha256"] != f["sha256"]:
                raise ValueError("Asset SHA256 mismatch")
            assets.append(record)
        tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
        for session in config["sessions"].values():
            if tokenizer.encode(session["prompt"], add_special_tokens=False) != session["token_ids"]:
                raise ValueError("Fixed prompt tokenization changed")
        sources = {p.relative_to(ROOT).as_posix(): sha(p) for p in
            [*sorted((ROOT / "tools").glob("*.py")), *sorted((UPSTREAM / "opentpu").rglob("*.py")),
             UPSTREAM / "tools/validate.py", args.config.resolve()]}
        save(out / "source-sha256.json", sources)
        environment = {p: importlib.metadata.version(p) for p in ("torch", "numpy", "transformers", "safetensors", "psutil")}
        key = hashlib.sha256(json.dumps(dict(config=config, sources=sources, assets=assets,
                                              environment=environment), sort_keys=True).encode()).hexdigest()
        results = cache_root / "completed" / key
        results.mkdir(parents=True, exist_ok=True)
        report.update(model_id=config["model_id"], revision=config["revision"], assets=assets,
                      lock_sha256=sha(lock_path), python=sys.version, environment=environment,
                      cache_key=key, cache_directory=str(results), sampling="greedy",
                      quantization=dict(weights="int8", head="int8", activations="upstream INT8 QACT"))
        save(out / "report.json", report)
        for stage in STAGES:
            cached = results / f"{stage}-stage.json"
            payload = results / f"{stage}.npz"
            if cached.exists() and payload.exists():
                old = json.loads(cached.read_text(encoding="utf-8"))
                if old["passed"] and sha(payload) == old["output_sha256"]:
                    for p in (cached, payload):
                        shutil.copyfile(p, out / p.name)
                    report["stages"].append(dict(stage=stage, exit_code=0, cache_hit=True))
                    continue
            available = psutil.virtual_memory().available
            if available < 3 * 2**30:
                raise MemoryError(f"Less than 3 GiB available before {stage}")
            print(f"Starting {stage}; available RAM {available / 2**30:.2f} GiB", flush=True)
            start = time.monotonic()
            command = [sys.executable, str(Path(__file__).resolve()), "--config", str(args.config.resolve()),
                       "--output", str(out), "--worker", stage]
            with (out / f"{stage}.log").open("w", encoding="utf-8") as log:
                process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=os.environ.copy())
                timed_out = False
                while process.poll() is None:
                    if time.monotonic() - start > config["stage_timeout_seconds"]:
                        try:
                            for child in reversed(psutil.Process(process.pid).children(recursive=True)):
                                child.kill()
                        except psutil.NoSuchProcess:
                            pass
                        process.kill(); process.wait(); timed_out = True
                        break
                    time.sleep(2)
            report["stages"].append(dict(stage=stage, exit_code=process.returncode, timeout=timed_out,
                cache_hit=False, host_elapsed_seconds=time.monotonic() - start))
            save(out / "report.json", report)
            if process.returncode != 0 or timed_out:
                raise RuntimeError(f"{stage} failed; see {stage}.log")
            for name in (f"{stage}.npz", f"{stage}-stage.json"):
                if not (results / name).exists():
                    shutil.copyfile(out / name, results / name)
            print(f"Completed {stage}", flush=True)
        isa, hf, golden = [np.load(out / f"{stage}.npz") for stage in STAGES]
        meta = json.loads((out / "isa-stage.json").read_text(encoding="utf-8"))
        checks, comparisons = assess(isa, hf, golden, meta, config)
        report.update(checks=checks, comparisons=comparisons, sessions=meta["sessions"],
            independent_hf_generation=json.loads((out / "hf-stage.json").read_text(encoding="utf-8"))["independent_hf_generation"],
            image=dict(bytes=meta["image_bytes"], allocated_dram_bytes_per_slice=meta["allocated_dram_bytes_per_slice"],
                       builds=meta["image_builds"]),
            reset_observations=dict(original_kv_bytes_retained=meta["original_kv_bytes_retained_after_reset"],
                                    no_reset_max_abs_difference=meta["negative_control_max_abs_difference"]),
            completed=True, passed=all(checks.values()))
    except Exception:
        report["error"] = traceback.format_exc()
        print(report["error"], flush=True)
    save(out / "report.json", report)
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] and report["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
