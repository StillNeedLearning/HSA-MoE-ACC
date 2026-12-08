"""Step 5: controlled INT8 versus FP4/INT8-head comparison; ISA correctness only."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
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
from qwen3_int8_session import decode_isa

STAGES = ("isa_int8", "isa_fp4", "hf", "golden_int8", "golden_fp4")


class InstructionRecorder:
    """Observe the ISA backend without changing its program or result."""
    def __init__(self, backend):
        self.original = backend.run
        self.phase = "unassigned"
        self.runs = []
        self.programs = {}
        backend.run = self.run

    def run(self, programs, *args, **kwargs):
        import numpy as np
        from opentpu import isa as I
        ids, mix = [], Counter()
        for program in programs:
            words = np.asarray([i.encode() for i in program], np.uint32)
            key = hashlib.sha256(words.tobytes()).hexdigest()
            counts = Counter(I.OPNAMES.get(i.op, str(i.op)) for i in program)
            self.programs.setdefault(key, dict(static_instructions=len(program), static_mix=dict(counts)))
            ids.append(key)
            mix.update(counts)
        result = self.original(programs, *args, **kwargs)
        self.runs.append(dict(phase=self.phase, programs=ids, submitted_static_mix=dict(mix),
                              dynamic_instructions_per_slice=[int(n) for n in result["instructions"]]))
        return result

    def summary(self):
        phases = {}
        for run in self.runs:
            item = phases.setdefault(run["phase"], dict(runs=0, dynamic_instructions=0, submitted_static_mix={}))
            item["runs"] += 1
            item["dynamic_instructions"] += sum(run["dynamic_instructions_per_slice"])
            mix = Counter(item["submitted_static_mix"])
            mix.update(run["submitted_static_mix"])
            item["submitted_static_mix"] = dict(mix)
        return dict(phases=phases, runs=self.runs, unique_programs=self.programs,
                    definitions=dict(dynamic="actual retired instruction total; LOOP iterations included",
                        static="encoded instructions in submitted programs; LOOP body not expanded",
                        unique="deduplicated by encoded program SHA256; not a dynamic opcode breakdown"))


def configure_cache(config):
    root = Path(config["cache_root"])
    os.environ.update(OTPU_IMAGE_CACHE=str(root / "quantized-weights"), OTPU_IMAGE_CACHE_GB="4",
                      OTPU_IMG_CACHE=str(root / "images"), OTPU_IMG_CACHE_GB="4", OTPU_BUILD_JOBS="1")


def isa_run(out, config, fmt):
    import numpy as np
    from transformers import AutoTokenizer
    from opentpu.llm import qwen3 as Q3
    from opentpu import imgcache as IC
    configure_cache(config)
    path = Path(config["asset_directory"])
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    spec = Q3.Spec.from_hf(path)
    weights = progress_weights(Q3.load_weights(path))
    weights.model_dir = path
    # Deliberately size BOTH configurations using the INT8 image, including DRAM.
    cfg = Q3.device_config(spec, config["capacity"], rows=config["prefill_rows"],
                           wformat="int8", head_format="int8", **config["architecture"])
    print(f"Opening {fmt} model, common DRAM={cfg.DRAM_BYTES}", flush=True)
    engine = Q3.Engine(spec, weights, cap=config["capacity"], cfg=cfg, rows=config["prefill_rows"],
                       wformat=fmt, head_format="int8", pipeline=False)
    cache_result = IC.last[0]
    recorder = InstructionRecorder(engine.backend)
    arrays, sessions = {}, {}
    for name, entry in config["sessions"].items():
        engine.reset()
        recorder.phase = name + "/free_prefill"
        before = len(engine.stats)
        logits = engine.prefill(entry["token_ids"], chunk=config["chunk"])
        chunks = [s.get("rows", 1) for s in engine.stats[before:]]
        recorder.phase = name + "/free_decode"
        tokens, decisions = decode_isa(engine, logits, entry["max_new_tokens"], spec.eos, fmt + " " + name)
        arrays[name + "_free"] = decisions
        sessions[name] = dict(prompt=entry["prompt"], prompt_token_ids=entry["token_ids"],
            generated_token_ids=tokens, generated_text=tokenizer.decode(tokens),
            processed_history=entry["token_ids"] + tokens[:-1], final_position=engine.pos,
            prefill_chunks=chunks, stopped_on_eos=tokens[-1] in spec.eos)
        if fmt == "int8":
            arrays[name + "_common"] = decisions.copy()
    if fmt == "fp4":
        baseline = json.loads((out / "isa_int8-stage.json").read_text(encoding="utf-8"))
        for name, session in baseline["sessions"].items():
            engine.reset()
            recorder.phase = name + "/common_prefill"
            logits = engine.prefill(session["prompt_token_ids"], chunk=config["chunk"])
            values = [logits.copy()]
            recorder.phase = name + "/common_decode"
            for token in session["generated_token_ids"][:-1]:
                values.append(engine.step(token).copy())
            arrays[name + "_common"] = np.stack(values)
    observed = recorder.summary()
    engine_dynamic = sum(sum(s.get("instructions", [])) for s in engine.stats)
    recorder_dynamic = sum(sum(r["dynamic_instructions_per_slice"]) for r in recorder.runs)
    if engine_dynamic != recorder_dynamic:
        raise AssertionError("Instruction observer disagrees with engine stats")
    return arrays, dict(format=fmt, head_format=engine.image.head_format,
        actual_weight_format=engine.image.wformat, config=asdict(cfg), sessions=sessions,
        image=dict(bytes=engine.image.nbytes, allocated_dram_bytes_per_slice=cfg.DRAM_BYTES,
                   kv_bytes=engine.image.kv_bytes, cache_result=cache_result),
        statistics=observed, instruction_accounting_matches=True,
        common_history_source="int8 generated IDs, excluding last unconsumed ID")


def reference_run(out, config, fmt=None):
    import numpy as np
    import torch
    from transformers import AutoModelForCausalLM
    from opentpu.llm.qwen3 import Spec
    configure_cache(config)
    model = AutoModelForCausalLM.from_pretrained(config["asset_directory"], local_files_only=True,
        trust_remote_code=False, use_safetensors=True, dtype=torch.float32, attn_implementation="eager").eval()
    baseline = json.loads((out / "isa_int8-stage.json").read_text(encoding="utf-8"))
    arrays = {}
    if fmt:
        s = importlib.util.spec_from_file_location("step5_official_validate", UPSTREAM / "tools/validate.py")
        module = importlib.util.module_from_spec(s)
        sys.modules[s.name] = module
        s.loader.exec_module(module)
        golden = module.Golden(model, Spec.from_hf(Path(config["asset_directory"])),
                               wformat=fmt, head_format="int8", D=config["architecture"]["D"])
        golden.set("quant")
    for name, session in baseline["sessions"].items():
        print(f"Reference {fmt or 'FP32'}: common history {name}", flush=True)
        start = len(session["prompt_token_ids"]) - 1
        history = session["processed_history"]
        if fmt:
            golden.noise = False
            arrays[name] = golden.logits(history)[start:]
            golden.noise = True
            arrays[name + "_floor"] = golden.logits(history)[start:]
            golden.noise = False
        else:
            with torch.inference_mode():
                arrays[name] = model(torch.tensor([history]), use_cache=False).logits[0, start:].numpy()
    return arrays, dict(format=fmt or "FP32", teacher_forcing="identical INT8-derived history for every format")


def worker(stage, out, config):
    import numpy as np
    import torch
    import psutil
    import requests
    torch.set_num_threads(config["threads"])
    result = dict(stage=stage, passed=False)
    try:
        with patch.object(requests.sessions.Session, "request", side_effect=RuntimeError("HTTP forbidden")):
            if stage.startswith("isa_"):
                arrays, facts = isa_run(out, config, stage.split("_")[1])
            else:
                arrays, facts = reference_run(out, config, None if stage == "hf" else stage.split("_")[1])
        if not arrays or not all(np.isfinite(a).all() for a in arrays.values()):
            raise ValueError("Nonfinite or empty outputs")
        np.savez_compressed(out / f"{stage}.npz", **arrays)
        result.update(facts, passed=True, output_sha256=sha(out / f"{stage}.npz"))
    except Exception:
        result["error"] = traceback.format_exc()
        print(result["error"], flush=True)
    result["worker_peak_wset_bytes"] = getattr(psutil.Process().memory_info(), "peak_wset", None)
    save(out / f"{stage}-stage.json", result)
    return 0 if result["passed"] else 1


def generation_agreement(a, b):
    first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    if first is None and len(a) != len(b):
        first = min(len(a), len(b))
    return dict(exact_equal=a == b, first_different_index=first,
                equal_positions_in_overlap=sum(x == y for x, y in zip(a, b)),
                overlap_length=min(len(a), len(b)), lengths=[len(a), len(b)])


def assess(payloads, metadata, config):
    import numpy as np
    left, right = metadata["isa_int8"], metadata["isa_fp4"]
    checks = dict(same_architecture=left["config"] == right["config"],
                  head_stays_int8=left["head_format"] == right["head_format"] == "int8",
                  requested_formats=left["actual_weight_format"] == "int8" and right["actual_weight_format"] == "fp4",
                  finite_outputs=all(np.isfinite(z[k]).all() for z in payloads.values() for k in z.files),
                  instruction_accounting=left["instruction_accounting_matches"] and right["instruction_accounting_matches"])
    sessions = {}
    for name in config["sessions"]:
        item = dict(common_history=left["sessions"][name]["processed_history"],
            independent_generation=generation_agreement(left["sessions"][name]["generated_token_ids"],
                                                       right["sessions"][name]["generated_token_ids"]),
            int8_vs_fp4=compare(payloads["isa_int8"][name + "_common"], payloads["isa_fp4"][name + "_common"]),
            formats={})
        for fmt in config["formats"]:
            isa = payloads["isa_" + fmt][name + "_common"]
            golden = payloads["golden_" + fmt]
            comparison = compare(golden[name], isa)
            floor = compare(golden[name], golden[name + "_floor"])
            mean_kl = float(np.mean(comparison["kl_per_position"]))
            floor_kl = max(0., float(np.mean(floor["kl_per_position"])))
            limit = max(config["golden_kl_multiplier"] * floor_kl, config["golden_kl_floor"])
            item["formats"][fmt] = dict(hf_fp32_vs_isa=compare(payloads["hf"][name], isa),
                golden_vs_isa=comparison, golden_vs_one_ulp_noise=floor,
                mean_kl=mean_kl, floor_mean_kl=floor_kl, kl_limit=limit,
                per_prompt_gate_pass=bool(mean_kl <= limit and comparison["top1_agreement"] >= config["golden_min_top1_agreement"]))
        sessions[name] = item
    # Upstream tools/validate.py summary/report evaluates each format across all
    # prompts, weighted by decision positions; keep per-prompt diagnostics above.
    validation = {}
    for fmt in config["formats"]:
        isa = np.concatenate([payloads["isa_" + fmt][n + "_common"] for n in config["sessions"]])
        gold = np.concatenate([payloads["golden_" + fmt][n] for n in config["sessions"]])
        noisy = np.concatenate([payloads["golden_" + fmt][n + "_floor"] for n in config["sessions"]])
        agreement, floor = compare(gold, isa), compare(gold, noisy)
        mean_kl = float(np.mean(agreement["kl_per_position"]))
        floor_kl = max(0., float(np.mean(floor["kl_per_position"])))
        limit = max(config["golden_kl_multiplier"] * floor_kl, config["golden_kl_floor"])
        checks[fmt + "_relative_kl"] = bool(np.isfinite(mean_kl) and mean_kl <= limit)
        checks[fmt + "_top1"] = agreement["top1_agreement"] >= config["golden_min_top1_agreement"]
        validation[fmt] = dict(decision_positions=len(isa), mean_kl=mean_kl,
            floor_mean_kl=floor_kl, kl_limit=limit, top1_agreement=agreement["top1_agreement"],
            passed=checks[fmt + "_relative_kl"] and checks[fmt + "_top1"])
    a, b = left["image"]["bytes"], right["image"]["bytes"]
    return {k: bool(v) for k, v in checks.items()}, dict(sessions=sessions, format_validation=validation,
        validation_scope="each format over all configured prompts, weighted by decision positions, as upstream summary/report",
        image=dict(int8_bytes=a, fp4_int8_head_bytes=b, saved_bytes=a - b,
                   reduction_fraction=(a - b) / a),
        note="Format-to-format equality is observational, never a quality gate; Python time/instructions are not FPGA performance")


def reuse_results(path, prior_source, config, sources, report):
    """Reassess completed data only after checking immutable computation provenance."""
    old = json.loads(path.read_text(encoding="utf-8"))
    old_sources = json.loads((path.parent / "source-sha256.json").read_text(encoding="utf-8"))
    name = Path(__file__).relative_to(ROOT).as_posix()
    if sha(prior_source) != old_sources[name]:
        raise ValueError("Original source fingerprint mismatch")
    before, after = ast.parse(prior_source.read_text(encoding="utf-8")), ast.parse(Path(__file__).read_text(encoding="utf-8"))
    def computation(tree):
        return {n.name: ast.dump(n, include_attributes=False) for n in tree.body
                if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name not in ("assess", "main", "reuse_results")}
    if computation(before) != computation(after):
        raise ValueError("Calculation functions changed")
    old_globals = [ast.dump(n, include_attributes=False) for n in before.body if isinstance(n, ast.Assign)]
    new_globals = [ast.dump(n, include_attributes=False) for n in after.body if isinstance(n, ast.Assign)]
    if old_globals != new_globals:
        raise ValueError("Calculation globals changed")
    if not old.get("completed") or old["configuration"] != config:
        raise ValueError("Incomplete run or changed input configuration")
    if len(old["stages"]) != 5 or any(s["exit_code"] != 0 for s in old["stages"]):
        raise ValueError("Original computations failed")
    for field in ("assets", "environment", "model_id", "revision", "lock_sha256"):
        if old[field] != report[field]:
            raise ValueError(f"Changed provenance: {field}")
    if any(sources.get(p) != h for p, h in old_sources.items() if p != name):
        raise ValueError("Calculation dependencies changed")
    key = hashlib.sha256(json.dumps(dict(config=config, sources=old_sources, assets=old["assets"],
                                        environment=old["environment"]), sort_keys=True).encode()).hexdigest()
    if key != old["cache_key"]:
        raise ValueError("Original cache key mismatch")
    cache = Path(config["cache_root"]) / "completed" / key
    for stage in STAGES:
        meta = cache / f"{stage}-stage.json"
        if sha(meta) != sha(path.parent / meta.name):
            raise ValueError("Stage metadata changed")
        data = json.loads(meta.read_text(encoding="utf-8"))
        if not data["passed"] or sha(cache / f"{stage}.npz") != data["output_sha256"]:
            raise ValueError("Cached data hash mismatch")
    report["aggregation_reevaluation"] = dict(source_report=str(path.resolve()),
        source_report_sha256=sha(path), prior_source=str(prior_source.resolve()),
        prior_source_sha256=sha(prior_source), reused_cache_key=key,
        calculation_ast_unchanged=True, configuration_unchanged=True,
        thresholds_unchanged=True, new_model_computation=False)
    return cache


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/qwen3-quant-compare.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", choices=STAGES)
    parser.add_argument("--reuse-report", type=Path)
    parser.add_argument("--reuse-source", type=Path)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    if args.worker:
        return worker(args.worker, args.output.resolve(), config)
    import numpy as np
    import psutil
    from transformers import AutoTokenizer
    from prepare_qwen_assets import external_directory, file_record
    now = datetime.now(timezone.utc)
    out = (args.output or ROOT / "output" / "qwen3-quant-compare" / now.strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(created_utc=now.isoformat(), passed=False, completed=False, backend="isa",
                  hardware_performance_measured=False, configuration=config, stages=[],
                  git_commit=git("rev-parse", "HEAD"), git_status=git("status", "--short"))
    try:
        if config["formats"] != ["int8", "fp4"] or config["head_format"] != "int8" or config["sampling"] != "greedy":
            raise ValueError("Only the approved INT8 versus FP4/INT8-head comparison is supported")
        model_dir = external_directory(Path(config["asset_directory"]))
        cache_root = external_directory(Path(config["cache_root"]))
        lock_path = ROOT / config["asset_lock"]
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        if (lock["model_id"], lock["revision"]) != (config["model_id"], config["revision"]):
            raise ValueError("Model identity mismatch")
        assets = []
        for entry in lock["files"]:
            actual = file_record(model_dir / entry["path"], entry)
            if actual["sha256"] != entry["sha256"]:
                raise ValueError("Locked asset SHA256 mismatch")
            assets.append(actual)
        tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
        for entry in config["sessions"].values():
            if tokenizer.encode(entry["prompt"], add_special_tokens=False) != entry["token_ids"]:
                raise ValueError("Fixed prompt tokens changed")
        sources = {p.relative_to(ROOT).as_posix(): sha(p) for p in
            [*sorted((ROOT / "tools").glob("*.py")), *sorted((UPSTREAM / "opentpu").rglob("*.py")),
             UPSTREAM / "tools/validate.py", args.config.resolve()]}
        save(out / "source-sha256.json", sources)
        environment = {p: importlib.metadata.version(p) for p in ("torch", "numpy", "transformers", "safetensors", "psutil")}
        key = hashlib.sha256(json.dumps(dict(config=config, sources=sources, assets=assets,
                                              environment=environment), sort_keys=True).encode()).hexdigest()
        cache = cache_root / "completed" / key
        report.update(model_id=config["model_id"], revision=config["revision"], assets=assets,
                      lock_sha256=sha(lock_path), python=sys.version, environment=environment,
                      cache_key=key, cache_directory=str(cache), sampling="greedy")
        if args.reuse_report:
            if not args.reuse_source:
                raise ValueError("--reuse-report requires --reuse-source")
            cache = reuse_results(args.reuse_report, args.reuse_source, config, sources, report)
            report["reused_cache_directory"] = str(cache)
        else:
            cache.mkdir(parents=True, exist_ok=True)
        save(out / "report.json", report)
        for stage in STAGES:
            meta_path = cache / f"{stage}-stage.json"
            data_path = cache / f"{stage}.npz"
            if meta_path.exists() and data_path.exists():
                old = json.loads(meta_path.read_text(encoding="utf-8"))
                if old["passed"] and sha(data_path) == old["output_sha256"]:
                    for p in (meta_path, data_path):
                        shutil.copyfile(p, out / p.name)
                    report["stages"].append(dict(stage=stage, exit_code=0, cache_hit=True))
                    continue
            if args.reuse_report:
                raise ValueError("Reviewed cache unavailable; refusing new model computations")
            available = psutil.virtual_memory().available
            if available < 3 * 2**30:
                raise MemoryError(f"Less than 3 GiB available before {stage}")
            print(f"Starting {stage}; available RAM {available / 2**30:.2f} GiB", flush=True)
            start = time.monotonic()
            with (out / f"{stage}.log").open("w", encoding="utf-8") as log:
                command = [sys.executable, str(Path(__file__).resolve()), "--config", str(args.config.resolve()),
                           "--worker", stage, "--output", str(out)]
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
                if not (cache / name).exists():
                    shutil.copyfile(out / name, cache / name)
            print(f"Completed {stage}", flush=True)
        payloads = {s: np.load(out / f"{s}.npz") for s in STAGES}
        metadata = {s: json.loads((out / f"{s}-stage.json").read_text(encoding="utf-8")) for s in STAGES}
        checks, comparison = assess(payloads, metadata, config)
        report.update(checks=checks, comparison=comparison,
            formats={f: metadata["isa_" + f] for f in config["formats"]},
            completed=True, passed=all(checks.values()))
    except Exception:
        report["error"] = traceback.format_exc()
        print(report["error"], flush=True)
    save(out / "report.json", report)
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] and report["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
