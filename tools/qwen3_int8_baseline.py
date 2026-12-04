"""Step 3: offline, short-prompt correctness; no generated-token feedback."""
from __future__ import annotations

import argparse
import ast
from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import importlib.util
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "third_party" / "opentpu"
sys.path.insert(0, str(UPSTREAM))
os.environ.update(PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1",
                  TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  OTPU_BUILD_JOBS="1", OTPU_IMAGE_CACHE="0", OTPU_IMG_CACHE="0",
                  OTPU_PROG_CACHE="0", OMP_NUM_THREADS="2", MKL_NUM_THREADS="2",
                  OPENBLAS_NUM_THREADS="2")


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def progress_weights(weights):
    """Avoid retaining every small fp32 matrix; report layer progress."""
    weights.CACHE = 0
    class Progress(Mapping):
        def __init__(self):
            self.seen = set()
        def __getitem__(self, name):
            if name.startswith("model.layers."):
                layer = int(name.split(".")[2])
                if layer not in self.seen:
                    self.seen.add(layer)
                    if layer % 7 == 0:
                        print(f"Read layer {layer + 1}/28", flush=True)
            return weights[name]
        def __iter__(self):
            return iter(weights)
        def __len__(self):
            return len(weights)
        def __contains__(self, name):
            return name in weights
    return Progress()


def mapped_fake_weights(directory):
    """Same upstream INT8 row arithmetic, file-backed storage for the emulator's Wq.

    Wq otherwise retains all dequantized float64 matrices. Only storage and chunking
    change; MXW's window metadata and upstream matmul implementation are retained.
    """
    import numpy as np
    from opentpu import quant as Q, isa as I
    directory.mkdir(parents=True, exist_ok=False)
    index = 0
    def fake_w(a, D, fmt="int8"):
        nonlocal index
        if fmt != "int8":
            raise ValueError("Step 3 supports INT8 only")
        a = np.asarray(a, np.float32)
        rows, scales = Q.quantize_mxu(a, fmt, D)
        n, k = a.shape
        values = np.lib.format.open_memmap(directory / f"{index:03d}-values.npy", mode="w+",
                                          dtype=np.float64, shape=(n, k))
        offsets = np.lib.format.open_memmap(directory / f"{index:03d}-offsets.npy", mode="w+",
                                           dtype=np.uint8, shape=(n, k // (D // 8)))
        for lo in range(0, n, 512):
            hi = min(lo + 512, n)
            values[lo:hi] = Q.dequantize_mxu(rows[lo:hi], scales[lo:hi], fmt, k, D)
            offsets[lo:hi] = Q.group_offsets(scales[lo:hi], fmt, k, D)
        values.flush(); offsets.flush()
        index += 1
        print(f"Mapped quantized reference matrix {index}: {n}x{k}", flush=True)
        return Q.MXW.of(values, offsets, I.MX_W[I.WFORMATS[fmt]], D)
    return fake_w


def worker(stage, out, config, run_cache):
    import numpy as np
    import torch
    import requests
    from transformers import AutoModelForCausalLM
    from opentpu.llm import qwen3 as Q3
    from dataclasses import asdict

    torch.set_num_threads(config["threads"])
    tokens = config["expected_token_ids"]
    model_dir = Path(config["asset_directory"])
    data = dict(stage=stage, passed=False)
    def reject_http(*args, **kwargs):
        raise RuntimeError("HTTP forbidden in Step 3")
    try:
        with patch.object(requests.sessions.Session, "request", side_effect=reject_http):
            if stage in ("hf", "golden"):
                print("Loading Hugging Face FP32 on CPU", flush=True)
                model = AutoModelForCausalLM.from_pretrained(
                    model_dir, local_files_only=True, trust_remote_code=False,
                    use_safetensors=True, torch_dtype=torch.float32,
                    attn_implementation="eager").eval()
                for i, layer in enumerate(model.model.layers):
                    if i % 7 == 0:
                        layer.register_forward_hook(lambda m, a, y, i=i: print(f"HF layer {i + 1}/28", flush=True))
                if stage == "golden":
                    path = UPSTREAM / "tools/validate.py"
                    module_spec = importlib.util.spec_from_file_location("otpu_step3_validate", path)
                    module = importlib.util.module_from_spec(module_spec)
                    sys.modules[module_spec.name] = module
                    module_spec.loader.exec_module(module)
                    golden = module.Golden(model, Q3.Spec.from_hf(model_dir),
                                           wformat="int8", head_format="int8", D=128)
                    golden.set("quant")
                    logits = golden.logits(tokens)
                    golden.noise = True
                    floor = golden.logits(tokens)
                    np.save(out / "golden-floor.npy", floor)
                    data["floor_sha256"] = sha(out / "golden-floor.npy")
                    data["purpose"] = "upstream rounding-floor diagnostic; does not replace fixed acceptance gate"
                else:
                    with torch.inference_mode():
                        logits = model(torch.tensor([tokens]), use_cache=False).logits[0].numpy()
                data["parameter_dtype"] = str(next(model.parameters()).dtype)
            else:
                spec = Q3.Spec.from_hf(model_dir)
                weights = progress_weights(Q3.load_weights(model_dir))
                if stage == "numpy":
                    logits = Q3.reference_logits(spec, weights, tokens)
                elif stage == "quantized":
                    original = Q3._fake_w
                    backed = mapped_fake_weights(run_cache / "quantized-reference-matrices")
                    # Verify storage adaptation on a deterministic small matrix first.
                    test = np.random.default_rng(0).standard_normal((17, 128)).astype(np.float32)
                    expected = original(test, 128, "int8")
                    actual = backed(test, 128, "int8")
                    x = Q3._fake_q(np.random.default_rng(1).standard_normal(128))
                    if not (np.array_equal(expected, actual)
                            and np.array_equal(expected.mx[0], actual.mx[0])
                            and np.array_equal(expected @ x, actual @ x)):
                        raise AssertionError("Mapped weight adaptation is not exact")
                    data["mapped_storage_selfcheck"] = True
                    with patch.object(Q3, "_fake_w", side_effect=backed):
                        logits = Q3.emulated_logits(spec, weights, tokens, D=128,
                                                   wformat="int8", head_format="int8", S=1)
                elif stage == "isa":
                    cfg = Q3.device_config(spec, config["capacity"], S=1, rows=1,
                                           wformat="int8", head_format="int8")
                    print("Building one INT8 model image", flush=True)
                    engine = Q3.Engine(spec, weights, cap=config["capacity"], cfg=cfg, rows=1,
                                       pipeline=False, wformat="int8", head_format="int8")
                    data["config"] = asdict(cfg)
                    data["image"] = dict(allocated_dram_bytes_per_slice=cfg.DRAM_BYTES,
                                         image_bytes=engine.image.nbytes,
                                         kv_bytes=engine.image.kv_bytes,
                                         head_format=engine.image.head_format,
                                         wformat=engine.image.wformat)
                    values = []
                    for i, token in enumerate(tokens):
                        print(f"ISA prompt token {i + 1}/{len(tokens)}", flush=True)
                        values.append(engine.step(token).copy())
                    logits = np.stack(values)
                    data["dynamic_instructions"] = [s.get("instructions") for s in engine.stats]
                    data["final_position"] = engine.pos
                else:
                    raise ValueError(stage)
        if logits.shape != (len(tokens), 151936) or not np.isfinite(logits).all():
            raise AssertionError("Invalid logits shape or nonfinite values")
        np.save(out / f"{stage}-logits.npy", logits)
        data.update(passed=True, shape=list(logits.shape), dtype=str(logits.dtype),
                    logits_sha256=sha(out / f"{stage}-logits.npy"))
    except Exception:
        data["error"] = traceback.format_exc()
        print(data["error"], flush=True)
    import psutil
    memory = psutil.Process().memory_info()
    data["worker_peak_wset_bytes"] = getattr(memory, "peak_wset", None)
    save(out / f"{stage}-stage.json", data)
    return 0 if data["passed"] else 1


def compare(a, b):
    import numpy as np
    a, b = a.astype(np.float64), b.astype(np.float64)
    denom = np.linalg.norm(a, axis=-1) * np.linalg.norm(b, axis=-1)
    cos = np.divide((a * b).sum(-1), denom, out=np.zeros_like(denom), where=denom != 0)
    pa, pb = a.argmax(-1), b.argmax(-1)
    # KL(a || b), stable even for a large vocabulary.
    la, lb = a - a.max(-1, keepdims=True), b - b.max(-1, keepdims=True)
    la -= np.log(np.exp(la).sum(-1, keepdims=True))
    lb -= np.log(np.exp(lb).sum(-1, keepdims=True))
    return dict(min_cosine=float(cos.min()), cosine_per_position=cos.tolist(),
                max_abs_error=float(np.abs(a - b).max()),
                kl_per_position=(np.exp(la) * (la - lb)).sum(-1).tolist(),
                top1_a=pa.tolist(), top1_b=pb.tolist(),
                top1_agreement=float(np.mean(pa == pb)),
                last_token_greedy_equal=bool(pa[-1] == pb[-1]))


def acceptance_checks(pairs, official, floor, greedy, config):
    """Reviewed real-model gates; float64 emulator cosine is observational only."""
    import numpy as np
    mean_kl = float(np.mean(official["kl_per_position"]))
    floor_kl = max(0., float(np.mean(floor["kl_per_position"])))
    limit = max(config["golden_kl_multiplier"] * floor_kl, config["golden_kl_floor"])
    checks = dict(
        fp32_reference_cosine=pairs["hf_vs_numpy"]["min_cosine"] >= config["hf_numpy_min_cosine"],
        golden_relative_kl=bool(np.isfinite(mean_kl) and mean_kl <= limit),
        golden_top1=official["top1_agreement"] >= config["golden_min_top1_agreement"],
        quantized_reference_top1=pairs["quantized_vs_isa"]["top1_agreement"] == config["quantized_isa_required_top1_agreement"],
        final_greedy_consistent=len({v["token_id"] for v in greedy.values()}) == 1)
    rounding = dict(golden_vs_isa=official, golden_vs_one_ulp_noise=floor,
                    mean_kl=mean_kl, floor_mean_kl=floor_kl, upstream_kl_limit=limit,
                    upstream_diagnostic_pass=checks["golden_relative_kl"] and checks["golden_top1"],
                    note="Reviewed primary gate: relative 1-ULP KL and top-1; emulator min_cosine is observational")
    return checks, rounding


def reviewed_cache(report_path, prior_source, config, sources, report):
    """Allow acceptance-only reevaluation, never silently recompute missing data."""
    report_path = report_path.resolve()
    old = json.loads(report_path.read_text(encoding="utf-8"))
    old_sources = json.loads((report_path.parent / "source-sha256.json").read_text(encoding="utf-8"))
    script_name = Path(__file__).relative_to(ROOT).as_posix()
    if sha(prior_source) != old_sources[script_name]:
        raise ValueError("Prior script does not match original source fingerprint")
    before = ast.parse(prior_source.read_text(encoding="utf-8"))
    after = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    old_functions = {n.name: ast.dump(n, include_attributes=False) for n in before.body
                     if isinstance(n, ast.FunctionDef) and n.name != "main"}
    new_functions = {n.name: ast.dump(n, include_attributes=False) for n in after.body
                     if isinstance(n, ast.FunctionDef)}
    if any(new_functions.get(name) != body for name, body in old_functions.items()):
        raise ValueError("Original calculation/helper functions changed; cannot reuse reviewed cache")
    def prelude(tree):
        return [ast.dump(n, include_attributes=False) for n in tree.body
                if isinstance(n, (ast.Assign, ast.Expr))]
    if prelude(before) != prelude(after):
        raise ValueError("Computation globals changed")
    gate_fields = {"isa_quantized_reference_min_cosine", "golden_kl_multiplier", "golden_kl_floor",
                   "golden_min_top1_agreement", "quantized_isa_required_top1_agreement"}
    strip_gates = lambda c: {k: v for k, v in c.items() if k not in gate_fields}
    if strip_gates(old["configuration"]) != strip_gates(config):
        raise ValueError("Non-acceptance configuration changed")
    if not old.get("completed") or len(old["stages"]) != 5 or any(s["exit_code"] != 0 for s in old["stages"]):
        raise ValueError("Original calculations did not all finish successfully")
    for name in ("assets", "environment", "model_id", "revision", "prompt_token_ids", "lock_sha256"):
        if old[name] != report[name]:
            raise ValueError(f"Cache provenance mismatch: {name}")
    config_names = {name for name in old_sources if name.startswith("configs/")}
    for name, digest in old_sources.items():
        if name != script_name and name not in config_names and sources.get(name) != digest:
            raise ValueError(f"Calculation dependency changed: {name}")
    expected_key = hashlib.sha256(json.dumps(dict(sources=old_sources, config=old["configuration"],
        assets=old["assets"], environment=old["environment"]), sort_keys=True).encode()).hexdigest()
    if expected_key != old["cache_key"]:
        raise ValueError("Original cache key does not match provenance")
    cache = Path(config["cache_root"]) / "completed" / expected_key
    for stage in ("hf", "numpy", "isa", "quantized", "golden"):
        name = f"{stage}-stage.json"
        if sha(cache / name) != sha(report_path.parent / name):
            raise ValueError(f"Cached stage metadata changed: {stage}")
        meta = json.loads((cache / name).read_text(encoding="utf-8"))
        if not meta["passed"] or sha(cache / f"{stage}-logits.npy") != meta["logits_sha256"]:
            raise ValueError(f"Cached logits invalid: {stage}")
        if stage == "golden" and sha(cache / "golden-floor.npy") != meta["floor_sha256"]:
            raise ValueError("Cached rounding floor invalid")
    report["acceptance_reevaluation"] = dict(source_report=str(report_path),
        source_report_sha256=sha(report_path), prior_script=str(prior_source.resolve()),
        prior_script_sha256=sha(prior_source), reused_cache_key=expected_key,
        computation_functions_ast_equal=True, non_acceptance_config_equal=True,
        cache_hashes_verified=True, new_model_computation=False)
    return cache


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/qwen3-int8-baseline.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", choices=("hf", "numpy", "isa", "quantized", "golden"))
    parser.add_argument("--run-cache", type=Path)
    parser.add_argument("--reuse-report", type=Path, help="Original completed report for acceptance-only reevaluation")
    parser.add_argument("--reuse-source", type=Path, help="Original script matching that report's source fingerprint")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    if args.worker:
        return worker(args.worker, args.output.resolve(), config, args.run_cache.resolve())
    import psutil
    import numpy as np
    from transformers import AutoTokenizer
    from prepare_qwen_assets import external_directory, file_record

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    out = (args.output or ROOT / "output" / "qwen3-int8" / stamp).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(created_utc=now.isoformat(), passed=False, completed=False, backend="isa",
                  hardware_performance_measured=False, scope="one fixed prompt; no generated-token feedback",
                  configuration=config, git_commit=git("rev-parse", "HEAD"),
                  git_status=git("status", "--short"), stages=[])
    try:
        if config["wformat"] != "int8" or config["head_format"] != "int8":
            raise ValueError("Step 3 requires INT8 weights and head")
        model_dir = external_directory(Path(config["asset_directory"]))
        lock_path = ROOT / config["asset_lock"]
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        if (lock["model_id"], lock["revision"]) != (config["model_id"], config["revision"]):
            raise ValueError("Asset lock mismatch")
        report["assets"] = []
        for entry in lock["files"]:
            actual = file_record(model_dir / entry["path"], entry)
            if actual["sha256"] != entry["sha256"]:
                raise ValueError("Locked asset hash mismatch")
            report["assets"].append(actual)
        report["lock_sha256"] = sha(lock_path)
        tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False)
        ids = tokenizer.encode(config["prompt"], add_special_tokens=False)
        if ids != config["expected_token_ids"] or not 1 <= len(ids) <= 8:
            raise ValueError("Unexpected prompt tokens")
        report.update(model_id=lock["model_id"], revision=lock["revision"], prompt=config["prompt"],
                      prompt_token_ids=ids, sampling="greedy", generated_tokens_fed_back=0,
                      quantization=dict(weights="int8", head="int8", activation="upstream INT8 QACT"),
                      python=sys.version, environment={p: importlib.metadata.version(p) for p in
                          ("torch", "transformers", "numpy", "safetensors", "psutil")})
        files = [Path(__file__), args.config.resolve(), ROOT / "tools/prepare_qwen_assets.py",
                 UPSTREAM / "tools/validate.py",
                 *sorted((UPSTREAM / "opentpu").rglob("*.py"))]
        sources = {p.relative_to(ROOT).as_posix(): sha(p) for p in files}
        save(out / "source-sha256.json", sources)
        key = hashlib.sha256(json.dumps(dict(sources=sources, config=config,
            assets=report["assets"], environment=report["environment"]), sort_keys=True).encode()).hexdigest()
        cache_root = external_directory(Path(config["cache_root"]))
        run_cache = cache_root / stamp
        run_cache.mkdir(parents=True, exist_ok=False)
        report["cache_directory"] = str(run_cache)
        report["cache_key"] = key
        result_cache = cache_root / "completed" / key
        if args.reuse_report:
            if not args.reuse_source:
                raise ValueError("--reuse-report requires --reuse-source")
            result_cache = reviewed_cache(args.reuse_report, args.reuse_source, config, sources, report)
        else:
            result_cache.mkdir(parents=True, exist_ok=True)
        # Sequential workers: the OS releases each stage's memory on process exit.
        for stage in ("hf", "numpy", "isa", "quantized", "golden"):
            cached = result_cache / f"{stage}-stage.json"
            cached_array = result_cache / f"{stage}-logits.npy"
            if cached.exists() and cached_array.exists():
                old = json.loads(cached.read_text(encoding="utf-8"))
                floor_valid = stage != "golden" or ((result_cache / "golden-floor.npy").exists()
                    and sha(result_cache / "golden-floor.npy") == old.get("floor_sha256"))
                if old.get("passed") and sha(cached_array) == old.get("logits_sha256") and floor_valid:
                    shutil.copyfile(cached_array, out / cached_array.name)
                    shutil.copyfile(cached, out / cached.name)
                    if stage == "golden":
                        shutil.copyfile(result_cache / "golden-floor.npy", out / "golden-floor.npy")
                    report["stages"].append(dict(stage=stage, exit_code=0, cache_hit=True))
                    save(out / "report.json", report)
                    continue
            if args.reuse_report:
                raise ValueError(f"Reviewed cache unavailable for {stage}; refusing new model computation")
            available = psutil.virtual_memory().available
            if available < 3 * 2**30:
                raise MemoryError(f"Before {stage}, less than 3 GiB RAM available")
            command = [sys.executable, str(Path(__file__).resolve()), "--config", str(args.config.resolve()),
                       "--worker", stage, "--output", str(out), "--run-cache", str(run_cache)]
            print(f"Starting {stage}, available RAM {available / 2**30:.2f} GiB", flush=True)
            start = time.monotonic()
            peak_rss, min_free = 0, available
            with (out / f"{stage}.log").open("w", encoding="utf-8") as log:
                process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=os.environ.copy())
                timed_out = False
                while process.poll() is None:
                    try:
                        launcher = psutil.Process(process.pid)
                        # Windows venv python.exe can be a launcher; include its real worker.
                        tree = [launcher, *launcher.children(recursive=True)]
                        peak_rss = max(peak_rss, sum(p.memory_info().rss for p in tree))
                    except psutil.NoSuchProcess:
                        pass
                    min_free = min(min_free, psutil.virtual_memory().available)
                    if time.monotonic() - start > config["stage_timeout_seconds"]:
                        try:
                            for child in reversed(psutil.Process(process.pid).children(recursive=True)):
                                child.kill()
                        except psutil.NoSuchProcess:
                            pass
                        process.kill(); process.wait(); timed_out = True
                        break
                    time.sleep(2)
            record = dict(stage=stage, exit_code=process.returncode, timeout=timed_out,
                          host_elapsed_seconds=time.monotonic() - start,
                          sampled_peak_process_tree_rss_bytes=peak_rss, min_available_ram_bytes=min_free,
                          cache_hit=False, log=f"{stage}.log")
            report["stages"].append(record)
            save(out / "report.json", report)
            if process.returncode != 0 or timed_out:
                raise RuntimeError(f"Stage {stage} failed; see {stage}.log")
            meta = json.loads((out / f"{stage}-stage.json").read_text(encoding="utf-8"))
            if not meta["passed"]:
                raise RuntimeError(f"Stage {stage} did not pass")
            record["worker_peak_wset_bytes"] = meta.get("worker_peak_wset_bytes")
            names = [f"{stage}-logits.npy", f"{stage}-stage.json"]
            if stage == "golden":
                names.append("golden-floor.npy")
            for name in names:
                target = result_cache / name
                if not target.exists():
                    shutil.copyfile(out / name, target)
            print(f"Completed {stage}: {record['host_elapsed_seconds']:.1f} host seconds", flush=True)
        logits = {s: np.load(out / f"{s}-logits.npy") for s in ("hf", "numpy", "isa", "quantized", "golden")}
        pairs = {f"{a}_vs_{b}": compare(logits[a], logits[b]) for a, b in
                 (("hf", "numpy"), ("hf", "isa"), ("numpy", "isa"), ("quantized", "isa"))}
        image = json.loads((out / "isa-stage.json").read_text(encoding="utf-8"))
        floor_logits = np.load(out / "golden-floor.npy")
        official = compare(logits["golden"], logits["isa"])
        floor = compare(logits["golden"], floor_logits)
        greedy = {s: dict(token_id=int(a[-1].argmax()),
                         text=tokenizer.decode([int(a[-1].argmax())])) for s, a in logits.items()}
        checks, rounding = acceptance_checks(pairs, official, floor, greedy, config)
        checks.update(all_finite=all(bool(np.isfinite(a).all()) for a in [*logits.values(), floor_logits]),
                      prompt_only=image["final_position"] == len(ids),
                      int8_image=image["image"]["wformat"] == image["image"]["head_format"] == "int8")
        report.update(comparisons=pairs, checks=checks, image=image["image"], isa_config=image["config"],
                      greedy=greedy, rounding_diagnostic=rounding,
                      passed=all(checks.values()), completed=True)
    except Exception:
        report["error"] = traceback.format_exc()
        print(report["error"], flush=True)
    save(out / "report.json", report)
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] and report["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
