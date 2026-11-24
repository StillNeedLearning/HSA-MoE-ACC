"""Offline, deterministic ISA correctness baseline; no FPGA or checkpoint required."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "third_party" / "opentpu"
sys.path.insert(0, str(UPSTREAM))

import numpy as np
from opentpu import Config, isa
from opentpu import reference as ref
from opentpu.kernels import attention_decode, mlp
from opentpu.runtime import Input, KVCache, Output, Weight, launch


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cases():
    # D=128 follows the project's quantization-block size; this is NOT a ZCU102 target.
    cfg = Config(S=1, D=128, DRAM_BYTES=1 << 22)
    for rows in (1, 4, 11):
        rng = np.random.default_rng(rows)
        h = rng.standard_normal((rows, 128)).astype(np.float32)
        gamma = (1 + .1 * rng.standard_normal(128)).astype(np.float32)
        wg, wu = [(rng.standard_normal((256, 128)) / np.sqrt(128)).astype(np.float32)
                  for _ in range(2)]
        wd = (rng.standard_normal((128, 256)) / 16).astype(np.float32)
        args = dict(h=Input(h), gamma=Input(gamma), w_gate=Weight(wg, 0),
                    w_up=Weight(wu, 0), w_down=Weight(wd, 0),
                    out=Output(h.shape), eps=1e-6)
        yield f"mlp_rows_{rows}", mlp, cfg, args, ref.mlp(h, gamma, wg, wu, wd, 1e-6), .02
    # At D=128, each subsequent K block must also start at a 128-byte boundary.
    # block=32 only appears to work while there is no second block; use block=128.
    for length in (1, 31, 32, 100, 127, 128, 129, 256):
        rng = np.random.default_rng(length)
        q = rng.standard_normal((8, 128)).astype(np.float32)
        k, v = [rng.standard_normal((2, length, 128)).astype(np.float32) for _ in range(2)]
        args = dict(q=Input(q), kv=KVCache(k, v, 256), out=Output(q.shape),
                    n_q_heads=8, n_kv_heads=2, seq_len=length, block=128)
        yield f"attention_length_{length}", attention_decode, cfg, args, ref.attention(q, k, v, 2), .03


def run_kernels(out):
    records = []
    for name, kernel, cfg, args, expected, tolerance in cases():
        entry = dict(name=name, config=asdict(cfg), relative_l2_limit=tolerance)
        try:
            first = launch(kernel, cfg, **args)
            second = launch(kernel, cfg, **args)
            actual = first.outputs["out"]
            error = float(np.linalg.norm(actual.astype(np.float64) - expected)
                          / max(np.linalg.norm(expected), np.finfo(float).tiny))
            repeat = bool(np.array_equal(actual.view(np.uint32),
                                         second.outputs["out"].view(np.uint32)))
            finite = bool(np.isfinite(actual).all())
            archive = out / f"{name}.npz"
            np.savez_compressed(archive, actual=actual, reference=expected)
            mix = Counter(isa.OPNAMES.get(i.op, str(i.op))
                          for p in first.compiled.programs for i in p)
            entry.update(relative_l2=error, max_abs_error=float(np.max(np.abs(actual - expected))),
                         finite=finite, repeat_bitwise_equal=repeat,
                         static_instruction_mix=dict(sorted(mix.items())),
                         dynamic_instructions=first.stats["instructions"],
                         output_sha256=hashlib.sha256(actual.tobytes()).hexdigest(),
                         arrays_file=archive.name, arrays_sha256=digest(archive),
                         passed=finite and repeat and error < tolerance)
        except Exception:
            entry.update(passed=False, error=traceback.format_exc())
        records.append(entry)
        print(f"{name}: {'PASS' if entry['passed'] else 'FAIL'}", flush=True)
    return records


def run_upstream(out):
    # These exact modules use no upstream conftest fixtures. Avoid Linux-only conftest
    # imports, RTL tests, and sparse files of 16 GiB on Windows. No fake fcntl module.
    nodes = ["tests/test_isa.py::" + name for name in (
        "test_encode_decode_roundtrip", "test_nested_loops_and_registers",
        "test_loop_zero_count_skips_body", "test_vop_broadcast_modes_and_reductions",
        "test_vop_hazard_is_detected", "test_mm_matches_integer_math",
        "test_gather_two_slices", "test_field_widths_raise_value_errors",
        "test_mm_needs_n_and_kb")]
    nodes += ["tests/test_waitw.py"]
    nodes += ["tests/test_waits.py::" + name for name in (
        "test_raw_across_units_and_none_without_overlap", "test_war_across_units",
        "test_waw_and_rank", "test_loop_carried_and_registers",
        "test_checker_finds_a_missing_wait")]
    command = [sys.executable, "-m", "pytest", "--noconftest", "-q", "-p", "no:cacheprovider",
               "--junitxml=" + str(out / "upstream-tests.xml"), *nodes]
    try:
        proc = subprocess.run(command, cwd=UPSTREAM, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180)
        log = proc.stdout + proc.stderr
        result = dict(returncode=proc.returncode, passed=proc.returncode == 0)
    except subprocess.TimeoutExpired as exc:
        log = str(exc)
        result = dict(returncode=None, passed=False, error="180-second timeout")
    (out / "upstream-tests.log").write_text(log, encoding="utf-8")
    return dict(result, command=command, cwd=str(UPSTREAM), log="upstream-tests.log")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New output directory (must not exist)")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    out = (args.output or ROOT / "output" / "software-baseline" / now.strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    source_hashes = {p.relative_to(ROOT).as_posix(): digest(p)
                     for folder in (UPSTREAM / "opentpu", UPSTREAM / "targets")
                     for p in sorted(folder.rglob("*")) if p.suffix in (".py", ".toml")}
    for name in ("test_isa.py", "test_waitw.py", "test_waits.py"):
        p = UPSTREAM / "tests" / name
        source_hashes[p.relative_to(ROOT).as_posix()] = digest(p)
    source_hashes[Path(__file__).relative_to(ROOT).as_posix()] = digest(Path(__file__))
    (out / "source-sha256.json").write_text(json.dumps(source_hashes, indent=2), encoding="utf-8")
    report = dict(schema_version=1, created_utc=now.isoformat(), backend="isa",
                  scope="synthetic kernel correctness and selected upstream unit tests",
                  hardware_performance_measured=False, full_model_validated=False,
                  source_identity="local source manifest; see git metadata when available",
                  python=sys.version, executable=sys.executable, platform=platform.platform(),
                  numpy=np.__version__, pytest=importlib.metadata.version("pytest"),
                  source_manifest_sha256=digest(out / "source-sha256.json"))
    try:
        report["git_commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        report["git_status"] = subprocess.check_output(["git", "status", "--short"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        report["git_commit"] = None
    report["kernels"] = run_kernels(out)
    report["upstream_tests"] = run_upstream(out)
    report["passed"] = all(r["passed"] for r in report["kernels"]) and report["upstream_tests"]["passed"]
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
