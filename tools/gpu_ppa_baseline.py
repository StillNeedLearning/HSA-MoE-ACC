"""Local-only IF-01 CUDA baseline; raw hardware timings and artificial delays stay separate."""

import argparse
import copy
import csv
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import benchmark_agent_ppa as B  # noqa: E402

IF = B.if01
MODEL = Path("D:/workspace/moe_lab/model_assets/Qwen3-0.6B/c1899de289a04d12100db370d81485cdf75e47ca")
REF = "origin/codex/campus-sim-harness-v2"
STUDY = ROOT / "output/qwen3-quant-study-20261218T032905964746Z"


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return None


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    spec.loader.exec_module(result)
    return result


def apply_delay(result, request, started, clock=time.perf_counter, sleep=time.sleep):
    """IF-01 completion-release throttling; hardware TTFT and TPOT are immutable."""
    result.unthrottled_total_ms = (clock() - started) * 1000
    if request.simulated_tok_per_s is not None:
        result.throttled = True
        result.simulated_tok_per_s = request.simulated_tok_per_s
        delay = max(0, result.completion_tokens / request.simulated_tok_per_s - (clock() - started))
        before = clock()
        if delay:
            sleep(delay)
        result.throttle_delay_ms = (clock() - before) * 1000
        result.notes.append("Artificial completion-release delay; not slowed GPU computation")
    result.total_ms = (clock() - started) * 1000
    result.effective_tok_per_s = result.completion_tokens * 1000 / result.total_ms if result.total_ms else None
    return result


def finish_tokens(result, request, started, arrivals, device_ms, input_ids, output_ids):
    result.prompt_tokens, result.completion_tokens = len(input_ids), len(output_ids)
    result.ttft_ms = (arrivals[0] - started) * 1000 if arrivals else None
    intervals = [(b - a) * 1000 for a, b in zip(arrivals, arrivals[1:])]
    result.tpot_ms = statistics.mean(intervals) if intervals else None
    result.tok_per_s = 1000 / result.tpot_ms if result.tpot_ms else None
    result.backend_metrics.update(prompt_token_ids=input_ids, output_token_ids=output_ids,
                                  inter_token_ms=intervals, device_forward_ms=device_ms,
                                  do_sample=False, thinking=False)
    result.metric_sources.update(ttft_ms="synchronized host wall: request to first selected token",
                                 tpot_ms="synchronized host wall between selected tokens",
                                 tok_per_s="(N-1)/(last-selected minus first-selected)",
                                 peak_vram_mb="torch.cuda.max_memory_allocated / 2**20; process allocations",
                                 power_w="not per-request sampled; separate continuous batch window",
                                 total_ms="host wall including optional artificial completion-release delay")
    try:
        stripped = result.text.strip()
        if stripped.startswith("```json\n") and stripped.endswith("```"):
            stripped = stripped[8:-3].strip()
        value = IF._strict_json(stripped)
        if isinstance(request.grammar_or_schema, dict):
            IF._validate_json(value, request.grammar_or_schema)
        elif request.grammar_or_schema == "json" and not isinstance(value, dict):
            raise ValueError("JSON object required")
        result.parsed_json = value
    except (ValueError, RecursionError):
        if request.grammar_or_schema is not None:
            result.ok = False
            result.error = {"code": "invalid_model_json_or_schema", "message": "Raw output retained for audit"}
    return apply_delay(result, request, started)


class LocalTransformersGPUBackend(IF.InferenceBackend):
    """Greedy CUDA forward loop with real per-token synchronization, no CPU fallback."""

    def __init__(self, model_path=MODEL, precision="fp16", gpu_index=0):
        import torch
        import transformers

        path = Path(model_path).resolve()
        if not path.is_dir() or precision not in ("fp16", "bf16"):
            raise ValueError("Existing local model directory and fp16/bf16 required")
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA unavailable; no synthetic GPU fallback")
        self.torch, self.device = torch, f"cuda:{gpu_index}"
        self.precision_mode, self.model_id = precision, str(path)
        self.prefix_ids, self.prefix_cache, self.selector, self.output_prefix = [], None, None, ""
        self.load_started = time.perf_counter()
        self.tokenizer = transformers.AutoTokenizer.from_pretrained(path, local_files_only=True,
                                                                    trust_remote_code=False)
        dtype = torch.float16 if precision == "fp16" else torch.bfloat16
        if precision == "bf16" and not torch.cuda.is_bf16_supported():
            raise RuntimeError("BF16 unsupported on this CUDA device")
        self.model = transformers.AutoModelForCausalLM.from_pretrained(
            path, local_files_only=True, trust_remote_code=False, torch_dtype=dtype,
            attn_implementation="sdpa").to(self.device).eval()
        torch.cuda.synchronize(self.device)
        self.load_ms = (time.perf_counter() - self.load_started) * 1000
        self.environment = {"torch": torch.__version__, "transformers": transformers.__version__,
                            "cuda": torch.version.cuda, "python": platform.python_version(),
                            "gpu": torch.cuda.get_device_name(gpu_index), "attention": "sdpa"}
        self.source = {"path": str(path), "revision": path.name, "model_type": self.model.config.model_type,
                       "files_sha256": {p.name: sha(p) for p in sorted(path.iterdir())
                                        if p.suffix in (".safetensors", ".json")}}

    @property
    def capabilities(self):
        return IF.BackendCapabilities("local-transformers-cuda", streaming_observation=True,
                                      json_schema_mode="client-validation; optional board JSON-NFA mask")

    def prime(self, prefix_ids, selector, output_prefix):
        torch = self.torch
        self.prefix_ids, self.selector, self.output_prefix = list(prefix_ids), selector, output_prefix
        started = time.perf_counter()
        with torch.inference_mode():
            ids = torch.tensor([self.prefix_ids], device=self.device)
            self.prefix_cache = self.model(input_ids=ids, use_cache=True).past_key_values
        torch.cuda.synchronize(self.device)
        return (time.perf_counter() - started) * 1000

    def clear_prefix(self):
        self.prefix_ids, self.prefix_cache, self.selector, self.output_prefix = [], None, None, ""

    def generate(self, request):
        request.validate()
        if request.temperature != 0:
            raise ValueError("This baseline supports temperature=0 / do_sample=False only")
        torch = self.torch
        started = time.perf_counter()
        result = self._response(request)
        result.evidence = "gpu"
        try:
            text = request.prompt
            if text is None:
                text = self.tokenizer.apply_chat_template(request.messages, tokenize=False,
                                                          add_generation_prompt=True, enable_thinking=False)
            ids = self.tokenizer.encode(text, add_special_tokens=False)
            if self.prefix_ids and ids[:len(self.prefix_ids)] != self.prefix_ids:
                raise ValueError("Cached prefix differs from request")
            cache = copy.deepcopy(self.prefix_cache)
            remaining = ids[len(self.prefix_ids):]
            if not remaining:
                raise ValueError("Request must contain tokens after cached prefix")
            current = torch.tensor([remaining], device=self.device)
            torch.cuda.synchronize(self.device)
            torch.cuda.reset_peak_memory_stats(self.device)
            output, arrivals, device_ms = [], [], []
            state = self.selector[0].start if self.selector else None
            eos = self.model.generation_config.eos_token_id
            eos = set(eos if isinstance(eos, list) else [eos])
            with torch.inference_mode():
                for count in range(request.max_new_tokens):
                    begin, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
                    begin.record()
                    forward = self.model(input_ids=current, past_key_values=cache, use_cache=True)
                    end.record()
                    end.synchronize()
                    device_ms.append(begin.elapsed_time(end))
                    cache, logits = forward.past_key_values, forward.logits[0, -1]
                    if self.selector:
                        grammar, choose = self.selector
                        token, state, _ = choose(grammar, state, request.max_new_tokens - count,
                                                 logits.float().cpu().numpy())
                    else:
                        token = int(logits.argmax().item())
                    output.append(token)
                    arrivals.append(time.perf_counter())
                    if (self.selector and self.selector[0].accept in state) or token in eos:
                        break
                    current = torch.tensor([[token]], device=self.device)
            result.text = self.output_prefix + self.tokenizer.decode(output, skip_special_tokens=True)
            result.peak_vram_mb = torch.cuda.max_memory_allocated(self.device) / 2**20
            result.backend_metrics.update(constrained_decoding=bool(self.selector),
                                          cached_prefix_tokens=len(self.prefix_ids),
                                          termination="grammar/eos" if count + 1 < request.max_new_tokens else "limit")
            return finish_tokens(result, request, started, arrivals, device_ms, ids, output)
        except (RuntimeError, ValueError, OSError) as exc:
            result.ok = False
            result.error = {"code": type(exc).__name__, "message": str(exc)}
            result.total_ms = (time.perf_counter() - started) * 1000
            return result


def external_cases(path):
    """Frozen exported IF-01 requests; never infer labels from model outputs."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = data["cases"] if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        raise ValueError("Nonempty cases list required")
    seen = set()
    for row in rows:
        if not {"case_id", "request", "expected_json"} <= row.keys() or row["case_id"] in seen:
            raise ValueError("Export case_id/request/expected_json; raw TB-240 must use its official exporter/scorer")
        seen.add(row["case_id"])
        IF.GenerateRequest(**row["request"])
    return rows


def external_row(backend, case, speed, budget):
    request = IF.GenerateRequest(**{**case["request"], "simulated_tok_per_s": speed})
    response = backend.generate(request)
    valid = response.ok and response.parsed_json is not None
    exact = valid and IF._json_equal(response.parsed_json, case["expected_json"])
    elapsed = response.total_ms
    return {"case_id": case["case_id"], "response": response.to_dict(), "schema_valid": valid,
            "agent_routing_correct": None, "exact_match": exact, "total_ms": elapsed,
            "budget_pass": valid and elapsed <= budget, "expected_json": case["expected_json"]}


def summary(rows):
    n = len(rows)
    ordered = sorted(r["total_ms"] for r in rows)
    result = {key: sum(bool(r[field]) for r in rows) / n for key, field in (
        ("schema_valid_rate", "schema_valid"), ("exact_match_rate", "exact_match"),
        ("budget_pass_rate", "budget_pass"))}
    routes = [r["agent_routing_correct"] for r in rows if r["agent_routing_correct"] is not None]
    result.update(cases=n, agent_routing_accuracy=statistics.mean(routes) if routes else None,
                  p50_total_ms=ordered[math.ceil(n * .5) - 1], p95_total_ms=ordered[math.ceil(n * .95) - 1])
    for key in ("ttft_ms", "tpot_ms", "tok_per_s", "peak_vram_mb"):
        values = [r["response"][key] for r in rows if r["response"][key] is not None]
        result["mean_" + key] = statistics.mean(values) if values else None
    peaks = [r["response"]["peak_vram_mb"] for r in rows if r["response"]["peak_vram_mb"] is not None]
    result["process_peak_vram_mib"] = max(peaks) if peaks else None
    return result


def steady_probe(backend, request, seconds, gpu_index):
    """Continuous unthrottled window, independently sampled whole-device power."""
    sampler = B.BatchSampler(gpu_index)
    backend.generate(request)
    start = time.perf_counter()
    sampler.thread.start()
    tokens = calls = 0
    try:
        while time.perf_counter() - start < seconds:
            result = backend.generate(request)
            if not result.completion_tokens:
                raise RuntimeError("Steady GPU request produced no tokens")
            tokens += result.completion_tokens
            calls += 1
    finally:
        end = time.perf_counter()
        reading = sampler.finish(start, end)
    power = reading["batch_mean_power_w"]
    reading.update(window_ms=(end - start) * 1000, tokens=tokens, requests=calls,
                   energy_j_per_token=power * (end - start) / tokens if power is not None and tokens else None,
                   energy_scope="estimate: mean instantaneous whole-card W * continuous window seconds / tokens; "
                   "not process energy, not a power-meter integral; includes prefill and host gaps")
    return reading


def history():
    paths = ["benchmarks/model-comparison/README.md", "benchmarks/testbench/review.md",
             "benchmarks/testbench/freeze.json"]
    result = {"ref": REF, "commit": None, "sources": {}}
    commit = git("rev-parse", REF)
    result["commit"] = commit.decode().strip() if commit else None
    for path in paths:
        raw = git("show", REF + ":campus-sim/" + path)
        if raw:
            result["sources"][path] = {"sha256": hashlib.sha256(raw).hexdigest(), "text": raw.decode("utf-8")}
    raw = git("show", REF + ":campus-sim/benchmarks/model-comparison/results.csv")
    result["cpu_runs"] = []
    if raw:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
        for run in dict.fromkeys(r["run"] for r in rows):
            group = [r for r in rows if r["run"] == run]
            warm = group[1:]
            result["cpu_runs"].append({"name": run, "count": len(group),
                                       "correct": sum(int(r["correct"]) for r in group),
                                       "p50_ms": statistics.median(float(r["elapsed_ms"]) for r in warm),
                                       "decode_tps_median": statistics.median(float(r["decode_tps"]) for r in warm)})
        result["cpu_csv_sha256"] = hashlib.sha256(raw).hexdigest()
    return result


def fpga_reference():
    files = sorted(STUDY.glob("evidence-*/run-*/validated-*/report.json"))
    if not files:
        return {"rows": [], "reason": "Validated board report missing; no guessed values"}
    path = files[-1]
    value = json.loads(path.read_text(encoding="utf-8"))
    if not value.get("passed") or value.get("evidence") != "board":
        raise ValueError("FPGA reference not validated")
    return {"source": str(path), "sha256": sha(path), "rows": [
        {"name": name, "image_mib": row["image_bytes"] / 2**20, **row["decode_metrics"],
         "intent_match_rate": row["intent_match_rate"], "power_w": None, "energy_j_per_token": None}
        for name, row in value["results"].items()]}


def markdown(report):
    lines = ["# Local CUDA baseline and scope-separated PPA", "",
             "FP16/BF16 GPU and quantized FPGA are different arithmetic; memory metrics are not interchangeable.", "",
             "| GPU run | rate cap | schema | routing | exact | p50 ms | p95 ms | 2s budget pass |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for run in report["runs"]:
        m = run["metrics"]
        values = [B.format_number(m[k]) for k in ("schema_valid_rate", "agent_routing_accuracy", "exact_match_rate",
                                                  "p50_total_ms", "p95_total_ms", "budget_pass_rate")]
        lines.append(f"| {run['suite']} | {run['simulated_tok_per_s']} | " + " | ".join(values) + " |")
    lines += ["", "## FPGA references: own greedy histories, same 12 prompts; no power/area measured", "",
              "| mode | DDR MiB | device ms | host ms | host step/s | intent | W |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for row in report["fpga"]["rows"]:
        lines.append(f"| {row['name']} | {row['image_mib']:.3f} | {row['device_ms']:.3f} | "
                     f"{row['step_host_ms']:.3f} | {row['host_step_per_second']:.3f} | "
                     f"{row['intent_match_rate']:.3f} | N/A |")
    lines += ["", "## Native CUDA request timing and memory", "",
              "| suite | mean TTFT ms | mean TPOT ms | decode tok/s | process peak MiB |",
              "|---|---:|---:|---:|---:|"]
    for run in report["runs"]:
        if run["simulated_tok_per_s"] is None:
            m = run["metrics"]
            fields = [B.format_number(m[k]) for k in ("mean_ttft_ms", "mean_tpot_ms", "mean_tok_per_s",
                                                      "process_peak_vram_mib")]
            lines.append("| " + run["suite"] + " | " + " | ".join(fields) + " |")
    if "gpu_steady_probe" in report:
        probe = report["gpu_steady_probe"]
        lines += ["", "Whole-card steady window: " + json.dumps({k: probe.get(k) for k in (
            "batch_mean_power_w", "batch_peak_vram_mb", "energy_j_per_token", "window_ms", "sample_count")}),
                  "", probe["energy_scope"]]
    return "\n".join(lines) + "\n"


def run(args):
    out = Path(args.output_dir) if args.output_dir else ROOT / "output" / ("gpu-ppa-" + stamp())
    out.mkdir(parents=True, exist_ok=False)
    report = {"passed": False, "evidence": "gpu", "runs": [], "output": str(out), "fpga": fpga_reference(),
              "history": history(), "budget_ms": args.latency_budget_ms, "git": B.git_info(),
              "source_sha256": {p: sha(ROOT / p) for p in (
                  "tools/gpu_ppa_baseline.py", "host/inference_backend.py", "tools/benchmark_agent_ppa.py")}}
    write(out / "report.json", report)
    (out / "gpu_ppa_baseline.py").write_bytes(Path(__file__).read_bytes())
    backend = None
    try:
        backend = LocalTransformersGPUBackend(args.model_path, args.precision, args.gpu_index)
        report.update(environment=backend.environment, model=backend.source, model_load_ms=backend.load_ms)
        speeds = [None] + B.parse_speeds(args.speed_sweep) if args.speed_sweep else [None]
        if args.suite in ("all", "hardware"):
            s = module("gpu_board_subset", ROOT / "boards/zcu102/qwen3_subvocab_board.py")
            m = json.loads((STUDY / "payload/manifest.json").read_text(encoding="utf-8"))
            grammar = s.A.ConstrainedJSON(json.loads((s.AGENT / "vocabulary.json").read_text(encoding="utf-8")))
            grammar.shortest(grammar.start)
            report["prefix_prepare_ms"] = backend.prime(m["prefix_ids"], (grammar, s.choose), s.A.ASSISTANT_PREFILL)
            warmup = backend.generate(IF.GenerateRequest(prompt=m["requests"][0]["prompt"],
                                                         grammar_or_schema="json", max_new_tokens=128))
            report["hardware_warmup"] = warmup.to_dict()
            rows = []
            for case in m["requests"]:
                request = IF.GenerateRequest(prompt=case["prompt"], grammar_or_schema="json", max_new_tokens=128)
                result = backend.generate(request)
                if result.backend_metrics.get("prompt_token_ids") != case["prompt_token_ids"]:
                    raise ValueError("GPU tokenizer IDs differ from frozen FPGA workload")
                exact = result.ok and result.parsed_json == case["expected"]
                rows.append({"text": case["text"], "expected": case["expected"], "response": result.to_dict(),
                             "total_ms": result.total_ms, "schema_valid": result.ok,
                             "agent_routing_correct": None, "exact_match": exact,
                             "budget_pass": result.ok and result.total_ms <= args.latency_budget_ms})
                report["hardware_rows"] = rows
                write(out / "report.json", report)
                print("hardware", len(rows), result.text, flush=True)
            report["runs"].append({"suite": "same-prefix-12", "simulated_tok_per_s": None, "metrics": summary(rows)})
            report["gpu_steady_probe"] = steady_probe(backend, request, args.probe_seconds, args.gpu_index)
            backend.clear_prefix()
        if args.suite in ("all", "agents"):
            external = external_cases(args.cases_file) if args.cases_file else None
            cases = external or B.dataset()
            report["cases_source"] = {"path": str(args.cases_file), "sha256": sha(args.cases_file)} if external else {
                "path": "tools/benchmark_agent_ppa.py:dataset", "cases": [asdict(c) for c in cases]}
            backend.generate(IF.GenerateRequest(messages=[{"role": "user", "content": 'Return {"ok":true}'}],
                                                max_new_tokens=32))
            for speed in speeds:
                rows = []
                for case in cases:
                    row = external_row(backend, case, speed, args.latency_budget_ms) if external else B.evaluate_case(
                        backend, case, speed, args.latency_budget_ms, args.max_new_tokens)
                    rows.append(row)
                    print("agents", speed, len(rows), "/", len(cases), flush=True)
                    write(out / "current-run.json", {"speed": speed, "rows": rows})
                report["runs"].append({"suite": "external-export" if external else "multi-agent-36",
                                       "simulated_tok_per_s": speed, "metrics": summary(rows), "rows": rows})
                write(out / "report.json", report)
            if args.extra_http_url:
                extra = IF.PCGPUBackend(args.extra_model, args.extra_http_url, precision_mode="server-reported")
                rows = [external_row(extra, c, None, args.latency_budget_ms) if external else B.evaluate_case(
                    extra, c, None, args.latency_budget_ms, args.max_new_tokens) for c in cases]
                report["runs"].append({"suite": "extra-http", "simulated_tok_per_s": None,
                                       "metrics": summary(rows), "rows": rows, "gpu_execution_verified": False})
        report["passed"] = True
    except Exception as exc:
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        write(out / "report.json", report)
        (out / "summary.md").write_text(markdown(report), encoding="utf-8")
        print(str(out / "report.json"), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-path", type=Path, default=MODEL)
    parser.add_argument("--precision", choices=("fp16", "bf16"), default="fp16")
    parser.add_argument("--suite", choices=("all", "hardware", "agents"), default="all")
    parser.add_argument("--speed-sweep", default="2.5,4.7,6.0,15.0")
    parser.add_argument("--max-new-tokens", type=int, default=128)
    parser.add_argument("--latency-budget-ms", type=float, default=2000)
    parser.add_argument("--gpu-index", type=int, default=0)
    parser.add_argument("--probe-seconds", type=float, default=8)
    parser.add_argument("--cases-file", type=Path)
    parser.add_argument("--extra-http-url")
    parser.add_argument("--extra-model")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.probe_seconds < 2 or args.latency_budget_ms <= 0 or not 1 <= args.max_new_tokens <= 32768:
        parser.error("probe >=2s, positive budget, max-new-tokens 1..32768 required")
    if args.extra_http_url and not args.extra_model:
        parser.error("--extra-http-url requires --extra-model")
    run(args)


if __name__ == "__main__":
    main()
