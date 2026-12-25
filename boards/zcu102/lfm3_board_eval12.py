"""Frozen TB-240 twelve-case evaluation on the accepted legacy ZCU102.

PC prepares/stages; the user executes the printed root command on the board.
Shared-prefix restore is excluded from suffix TTFT and reported separately.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import statistics
import struct
import subprocess
import sys
import tarfile
import time
import types


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BASE = ROOT / "output/lfm3-opentpu-20261221T090932761887Z"
GPU = ROOT / "output/lfm3-gpu-ppa-20261221T083340712947Z"
MODEL = Path("D:/workspace/moe_lab/model_assets/LFM3-Omni-2B")
PIN = "5df138d157fc0f370f4346eb9237c46e1430267b"
HOST = "ubuntu@192.168.2.99"
MODES = ("fp4-subvocab", "mixed-subvocab")
CATEGORIES = ("navigation", "inspection-recharge", "cargo", "parallel", "state-low-battery", "refusal")
LIMIT = 1 << 30


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for raw in iter(lambda: stream.read(8 << 20), b""):
            digest.update(raw)
    return digest.hexdigest()


def helper(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def git_info():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def select_cases(cases):
    """ID order, no model scores: two devices; inspect/recharge; two carriers.

    Then two-device tasks, low-battery tasks and infeasible tasks, two each.
    The selection predicates are published with the resulting case IDs.
    """
    ordered = sorted(cases, key=lambda c: c["id"])
    chosen, used = [], set()

    def take(category, predicate):
        matches = [c for c in ordered if c["id"] not in used and predicate(c)]
        need(matches, "Missing category/subtype: " + category)
        case = matches[0]
        used.add(case["id"])
        chosen.append({"category": category, "case": case})

    for agent in ("drone-01", "rover-01"):
        take("navigation", lambda c, agent=agent: len(c["expect"]) == 1
             and c["expect"][0][0:2] == [agent, "navigate"] and min(c["battery"]) >= 20)
    for tool in ("inspect", "recharge"):
        take("inspection-recharge", lambda c, tool=tool: len(c["expect"]) == 1
             and c["expect"][0][1] == tool and min(c["battery"]) >= 20)
    for agent in ("rover-01", "drone-01"):
        take("cargo", lambda c, agent=agent: len(c["expect"]) == 1
             and c["expect"][0][0:2] == [agent, "deliver"] and min(c["battery"]) >= 20)
    for _ in range(2):
        take("parallel", lambda c: len({t[0] for t in c["expect"]}) == 2 and min(c["battery"]) >= 20)
    for _ in range(2):
        take("state-low-battery", lambda c: bool(c["expect"]) and min(c["battery"]) < 20)
    for _ in range(2):
        take("refusal", lambda c: not c["expect"])
    need(Counter(r["category"] for r in chosen) == Counter(dict.fromkeys(CATEGORIES, 2)), "Coverage changed")
    return chosen


def common_prefix(sequences):
    need(sequences and all(sequences), "Nonempty prompt sequences required")
    n = min(map(len, sequences))
    return next((i for i in range(n) if len({s[i] for s in sequences}) != 1), n)


class Grammar:
    """Exact serialized E7 character NFA, restricted only by the frozen BPE ID set."""

    def __init__(self, data, pieces, eos):
        self.edges = [{int(byte): set(dest) for byte, dest in row} for row in data["edges"]]
        self.eps = [set(row) for row in data["eps"]]
        self.start, self.accept = frozenset(data["start"]), data["accept"]
        self.pieces, self.eos = pieces, set(eos)
        self.cache, self.transitions = {}, {}

    def closure(self, states):
        result, todo = set(states), list(states)
        while todo:
            for following in self.eps[todo.pop()] - result:
                result.add(following)
                todo.append(following)
        return frozenset(result)

    def consume(self, state, piece):
        for byte in piece:
            key = state, byte
            if key not in self.transitions:
                following = set()
                for node in state:
                    following.update(self.edges[node].get(byte, ()))
                self.transitions[key] = self.closure(following)
            state = self.transitions[key]
            if not state:
                break
        return state

    def allowed(self, state):
        if state not in self.cache:
            options = {}
            for token, piece in self.pieces.items():
                if token in self.eos:
                    continue
                following = self.consume(state, piece)
                if following:
                    options[token] = following
            if self.accept in state:
                options.update((token, state) for token in self.eos)
            self.cache[state] = options
        return self.cache[state]

    def choose(self, logits, state, ids):
        need(len(logits) == 512 and len(ids) == len(set(ids)) == 385, "Expected 512 rows / 385 valid IDs")
        need(all(math.isfinite(x) for x in logits), "Nonfinite board logits")
        index = {token: row for row, token in enumerate(ids)}
        options = self.allowed(state)
        need(options and all(token in index for token in options), "Grammar/subvocab coverage failure")
        token = max(sorted(options), key=lambda token: (logits[index[token]], -token))
        return token, options[token], token in self.eos


def metrics(start_ns, selected_ns, device_ms, restore_ms):
    need(selected_ns and all(b >= a for a, b in zip([start_ns] + selected_ns, selected_ns)),
         "Invalid token timing")
    n = len(selected_ns)
    span = (selected_ns[-1] - selected_ns[0]) / 1e9
    ttft = (selected_ns[0] - start_ns) / 1e6
    return {"warm_ttft_ms": ttft, "restore_ms": restore_ms, "restore_plus_ttft_ms": restore_ms + ttft,
            "host_ms": (selected_ns[-1] - start_ns) / 1e6, "device_ms": sum(device_ms),
            "completion_tokens_including_eos": n,
            "decode_tok_per_s": (n - 1) / span if n > 1 and span > 0 else None,
            "scope": "Suffix input transfer/LOAD/prefill through first masked token selection; excludes restore"}


def aggregate(rows):
    def mean(field):
        values = [r[field] for r in rows if r.get(field) is not None]
        return statistics.mean(values) if values else None

    impossible = [r for r in rows if r["expected_refusal"]]
    n = len(rows)
    scored = all(r.get("status") is not None for r in rows)
    matched = sum(r["status"] in ("good", "refused") for r in rows)
    return {"cases": n, "intent_matches": matched if scored else None,
            "intent_match": f"{matched}/{n}" if n and scored else None,
            "official_scoring_complete": scored,
            "intent_match_rate": matched / n if n and scored else None,
            "syntax_valid_rate": sum(r["status"] != "parse" for r in rows) / n if n and scored else None,
            "impossible_cases": len(impossible),
            "proactive_refusal_rate": sum(r["status"] == "refused" for r in impossible) / len(impossible)
            if impossible and scored else None,
            "wrong_admission_rate": sum(r["status"] == "admitted" for r in rows) / n if n and scored else None,
            "impossible_wrong_admission_rate": sum(r["status"] == "admitted" for r in impossible) / len(impossible)
            if impossible and scored else None,
            "mean_warm_ttft_ms": mean("warm_ttft_ms"), "mean_device_ms": mean("device_ms"),
            "mean_host_ms": mean("host_ms"), "mean_decode_tok_per_s": mean("decode_tok_per_s"),
            "statuses": dict(Counter(r["status"] or "pending" for r in rows))}


def official(folder):
    f = folder / "frozen/campus-sim"
    if os.name == "nt" and "fcntl" not in sys.modules:
        def deny(*args):
            raise RuntimeError("Live simulator locking is forbidden")
        sys.modules["fcntl"] = types.SimpleNamespace(flock=deny, LOCK_EX=2, LOCK_NB=4)
    sys.path[:0] = [str(f / "benchmarks/testbench/compact"), str(f / "benchmarks/testbench"), str(f / "tools")]
    import candidates
    import protocol
    need(Path(protocol.__file__).resolve().is_relative_to(f.resolve()), "Scorer imported from another source")
    return protocol, candidates


def grade(protocol, candidates, case, text, finish):
    codec = candidates.Candidate(protocol.scene(case), "B-neutral")
    try:
        decision = codec.decode({"message": {"content": text}, "finish_reason": finish})
    except (protocol.Rejected, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        decision = None
    return protocol.grade(case, decision), decision


def freeze(out):
    archive = out / "frozen.tar"
    try:
        subprocess.run(["git", "archive", "-o", str(archive), PIN, "campus-sim"], cwd=ROOT,
                       check=True, capture_output=True)
        source = "git-archive-pinned-commit"
    except (OSError, subprocess.CalledProcessError):
        previous = load(GPU / "report.json")["frozen"]
        need(previous["commit"] == PIN and sha(GPU / "frozen.tar") == previous["archive_sha256"],
             "No Git and no verified frozen archive")
        shutil.copyfile(GPU / "frozen.tar", archive)
        source = "verified-existing-git-archive"
    destination = out / "payload/frozen"
    suffixes = (".py", ".json", ".csv", ".md", ".sdf", ".yaml", ".yml")
    with tarfile.open(archive) as tar:
        for member in tar:
            if not member.isfile() or Path(member.name).suffix not in suffixes:
                continue
            path = destination / member.name
            need(path.resolve().is_relative_to(destination.resolve()), "Unsafe archive path")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(tar.extractfile(member).read().replace(b"\r\n", b"\n"))
    return {"commit": PIN, "archive_sha256": sha(archive), "source": source}


def prepare(args):
    from transformers import PreTrainedTokenizerFast
    from safetensors import safe_open
    import torch
    import numpy as np

    out = ROOT / "output" / ("lfm3-board-eval12-" + stamp())
    args.created_output = out
    payload = out / "payload"
    payload.mkdir(parents=True, exist_ok=False)
    baseline = helper("eval12_baseline", HERE / "lfm3_opentpu_baseline.py")
    gpu = helper("eval12_gpu", ROOT / "tools/lfm3_gpu_ppa_baseline.py")
    frozen = freeze(out)
    protocol, packets = gpu.frozen_suite(payload / "frozen")
    selected = select_cases([c for c, _, _ in packets])
    packet_map = {case["id"]: (codec, packet) for case, codec, packet in packets}
    gpu_rows = {r["case_id"]: r for r in map(json.loads, (GPU / "tb-constrained.jsonl").read_text(
        encoding="utf-8").splitlines())}
    need(len(gpu_rows) == 240, "GPU reference must contain all 240 unique cases")
    model = args.model
    tokenizer = PreTrainedTokenizerFast(
        tokenizer_file=str(model / "tokenizer.json"), bos_token="<|startoftext|>", eos_token="<|im_end|>",
        pad_token="<|pad|>", chat_template=(model / "chat_template.jinja").read_text(encoding="utf-8"))
    old = load(BASE / "manifest.json")
    need(old.get("prepared") and old["capacity"] == 1024, "Baseline images are not prepared")
    need(sha(model / "model.safetensors") == old["weights_sha256"], "Checkpoint changed")
    pieces = gpu.token_pieces(model / "tokenizer.json")
    ids = old["subvocab_ids"]
    eos = load(model / "generation_config.json")["eos_token_id"]
    cases, grammars, gmap, gpu_comparison = [], [], {}, []
    for selected_case in selected:
        case = selected_case["case"]
        codec, packet = packet_map[case["id"]]
        row = gpu_rows[case["id"]]
        need(row["response"]["evidence"] == "gpu" and row["response"]["precision_mode"] == "bf16",
             "GPU reference must be measured BF16")
        need(row["messages"] == packet["messages"], "GPU/frozen messages differ")
        prompt_ids = tokenizer.apply_chat_template(packet["messages"], tokenize=True, add_generation_prompt=True,
                                                   enable_thinking=False)
        need(prompt_ids == row["response"]["backend_metrics"]["prompt_token_ids"], "GPU tokenization differs")
        grammar_sha = hashlib.sha256(packet["grammar"].encode()).hexdigest()
        need(grammar_sha == row["grammar_sha256"], "Frozen E7 grammar differs")
        if grammar_sha not in gmap:
            original = gpu.ByteGrammar(packet["grammar"], {token: pieces[token] for token in ids})
            data = {"edges": [[[byte, sorted(dest)] for byte, dest in edge.items()] for edge in original.edges],
                    "eps": [sorted(e) for e in original.eps], "start": sorted(original.start),
                    "accept": original.accept, "grammar_sha256": grammar_sha, "text": packet["grammar"]}
            gmap[grammar_sha] = len(grammars)
            grammars.append(data)
        status, decision = grade(protocol, sys.modules["candidates"], case, row["response"]["text"],
                                 row["response"]["backend_metrics"]["finish_reason"])
        need(status == row["status"] and decision == row["decision"], "GPU official rescoring differs")
        comparison = {"case_id": case["id"], "status": status, "decision": decision,
                      "expected_refusal": not bool(case["expect"]),
                      "warm_ttft_ms": row["response"].get("ttft_ms"),
                      "host_ms": row["response"].get("total_ms"),
                      "decode_tok_per_s": row["response"].get("tok_per_s"),
                      "cached_prefix_tokens": row["response"]["backend_metrics"].get("cached_prefix_tokens"),
                      "source": "measured RTX 4060 BF16; full prompt, warm model; not prefix-restored"}
        gpu_comparison.append(comparison)
        cases.append({"category": selected_case["category"], "case": case, "prompt_ids": prompt_ids,
                      "messages": packet["messages"], "grammar_index": gmap[grammar_sha], "gpu": comparison})
    prefix = common_prefix([c["prompt_ids"] for c in cases])
    need(0 < prefix < min(len(c["prompt_ids"]) for c in cases), "No usable shared prefix")
    positions = max(len(c["prompt_ids"]) for c in cases) + args.max_new_tokens
    need(0 < args.max_new_tokens <= 256 and positions <= old["capacity"], "Generation exceeds context capacity")
    manifest = {"schema": "lfm3-board-eval12-v1", "evidence": "preparation-not-board", "git": git_info(),
                "frozen": frozen, "baseline_manifest_sha256": sha(BASE / "manifest.json"),
                "model_id": "LFM3-Omni-2B", "revision": old["revision"], "weights_sha256": old["weights_sha256"],
                "tokenizer_sha256": sha(model / "tokenizer.json"),
                "gpu_reference_sha256": sha(GPU / "tb-constrained.jsonl"),
                "selection_rule": "ID ascending; navigate by device; inspect/recharge; deliver by carrier; "
                                  "two-agent; battery<20; infeasible; no score-based selection",
                "cases": cases, "shared_prefix_ids": cases[0]["prompt_ids"][:prefix], "prefix_tokens": prefix,
                "positions": positions, "max_new_tokens": args.max_new_tokens, "capacity": old["capacity"],
                "subvocab_ids": ids, "eos_ids": eos, "modes": {}, "files": {},
                "gpu_summary": aggregate(gpu_comparison),
                "comparison_scope": "Same 12 cases; GPU full-prompt warm TTFT versus board prefix-restored suffix TTFT",
                "sampling": "greedy; exact frozen E7 character NFA; 385 valid IDs; ascending-ID ties"}
    save(payload / "grammars.json", grammars)
    save(payload / "pieces.json", {str(token): pieces[token].hex() for token in ids})
    required_ids = sorted(set(ids).union(*(set(c["prompt_ids"]) for c in cases)))
    with safe_open(str(model / "model.safetensors"), framework="pt") as handle:
        embedding = handle.get_slice("model.language_model.embed_tokens.weight")
        with (payload / "embeddings.bin").open("wb") as stream:
            for token in required_ids:
                stream.write(embedding[token:token + 1].to(torch.float32).numpy().astype("<f4").tobytes())
    manifest["embedding_offsets"] = {str(token): i * 8192 for i, token in enumerate(required_ids)}
    a = baseline.Architecture.read(model / "config.json")
    u, Image = baseline.make_types(a)
    cfg = u.target.config("configs/zcu102-qwen3-d128.toml")
    need(u.target.arch_hash(cfg) == 0xc91f5dd6, "Compiler target changed")
    with (payload / "position-inputs.bin").open("wb") as stream:
        for pos in range(positions):
            for sliding in (False, True):
                for array in baseline.rope_rows(a, pos, sliding):
                    stream.write(array.astype("<f4").tobytes())
            mask = np.full(old["capacity"], -np.inf, "<f4")
            mask[max(0, pos + 1 - 256):pos + 1] = np.inf
            stream.write(mask.tobytes())
    for mode in MODES:
        image = Image(cfg, mode, old["capacity"])
        source = BASE / (mode + ".ddr")
        need(sha(source) == old["files"][source.name] and source.stat().st_size == image.nbytes, "DDR image changed")
        slots, offset = [], 0
        with (payload / (mode + "-programs.bin")).open("wb") as stream:
            for pos in range(positions):
                program = image.compile(pos)
                baseline.check_limits(image.nbytes, len(program))
                raw = baseline.pack_program(program)
                slots.append({"offset": offset, "instructions": len(program), "bytes": len(raw)})
                padded = raw + bytes(-len(raw) % 128)
                stream.write(padded)
                offset += len(padded)
                if pos % 128 == 0:
                    print("COMPILE", mode, pos, "/", positions, flush=True)
        program_at = baseline.aligned(image.nbytes)
        need(program_at + offset <= LIMIT, "Program pool exceeds reserved DDR")
        manifest["modes"][mode] = {"image_bytes": image.nbytes, "image_sha256": sha(source),
                                   "image_source": str(source), "program_at": program_at, "program_bytes": offset,
                                   "programs": slots, "io": image.io, "state_regions": baseline.state_regions(image)}
    for name in (Path(__file__).name, "granitemoe_board.py", "linux_selftest.py", "power_monitor.py"):
        shutil.copyfile(HERE / name, payload / name)
    for path in payload.rglob("*"):
        if path.is_file():
            manifest["files"][path.relative_to(payload).as_posix()] = sha(path)
    save(payload / "manifest.json", manifest)
    result = {"passed": True, "evidence": "preparation-not-board", "prefix_tokens": prefix,
              "case_ids": [r["case"]["id"] for r in cases], "board_results": None,
              "manifest_sha256": sha(payload / "manifest.json")}
    save(out / "report.json", result)
    summary = {"gpu_summary": manifest["gpu_summary"], "comparison_scope": manifest["comparison_scope"],
               "modes": {mode: {"summary": {}} for mode in MODES}}
    (out / "summary.md").write_text(markdown(summary), encoding="utf-8")
    print("PREFIX", prefix, "CASES", [c["case"]["id"] for c in cases], flush=True)
    print(out, flush=True)
    return out


def verify(folder, images=False):
    manifest = load(folder / "manifest.json")
    need(manifest["schema"] == "lfm3-board-eval12-v1" and manifest["frozen"]["commit"] == PIN, "Wrong manifest")
    for name, digest in manifest["files"].items():
        path = folder / name
        need(path.resolve().is_relative_to(folder.resolve()) and sha(path) == digest, "Asset changed: " + name)
    cases = manifest["cases"]
    need(len(cases) == 12 and len({c["case"]["id"] for c in cases}) == 12, "Expected 12 unique cases")
    need(Counter(c["category"] for c in cases) == Counter(dict.fromkeys(CATEGORIES, 2)), "Category coverage changed")
    n = common_prefix([c["prompt_ids"] for c in cases])
    need(n == manifest["prefix_tokens"] > 0 and cases[0]["prompt_ids"][:n] == manifest["shared_prefix_ids"],
         "Shared prefix changed")
    need(0 < manifest["max_new_tokens"] <= 256 and manifest["positions"] <= manifest["capacity"] == 1024,
         "Context capacity changed")
    need(len(manifest["subvocab_ids"]) == len(set(manifest["subvocab_ids"])) == 385, "Subvocab changed")
    for mode in MODES:
        row = manifest["modes"][mode]
        need(row["program_at"] % 128 == 0 and row["image_bytes"] <= row["program_at"]
             and row["program_at"] + row["program_bytes"] <= LIMIT, "Program pool exceeds DDR")
        need(len(row["programs"]) == manifest["positions"], "Incomplete program pool")
        for slot in row["programs"]:
            need(slot["offset"] % 128 == 0 and 0 < slot["instructions"] <= 4096
                 and slot["bytes"] == slot["instructions"] * 32
                 and slot["offset"] + slot["bytes"] <= row["program_bytes"], "Invalid program slot")
        if images:
            need(sha(folder / (mode + ".ddr")) == row["image_sha256"], "Image SHA differs")
    return manifest


def command(args, timeout=1800):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout)
    need(result.returncode == 0, f"Command failed ({result.returncode}): {args[0]}\n{result.stderr[-1500:]}")
    return result.stdout


def ssh(text):
    return command(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", HOST, text])


def stage(out):
    folder = out / "payload"
    m = verify(folder)
    remote = "/home/ubuntu/opentpu-lfm3-eval12/" + out.name
    need(not ssh("test -e " + shlex.quote(remote) + " && echo exists || true").strip(), "Remote run already exists")
    boot = ssh("cat /proc/sys/kernel/random/boot_id").strip()
    ssh("mkdir -p " + shlex.quote(remote))
    archive = out / ("payload-" + stamp() + ".tar")
    with tarfile.open(archive, "w") as tar:
        for path in folder.iterdir():
            tar.add(path, arcname=path.name)
    command(["scp", "-o", "BatchMode=yes", archive, HOST + ":" + remote + "/payload.tar"])
    ssh("cd " + shlex.quote(remote) + " && tar xf payload.tar")
    reused = {}
    for mode, row in m["modes"].items():
        candidates = ssh("find /home/ubuntu/opentpu-lfm3 -maxdepth 4 -type f -name "
                         + shlex.quote(mode + ".ddr") + " 2>/dev/null || true").splitlines()
        source = None
        for path in sorted(candidates):
            need(path.startswith("/home/ubuntu/opentpu-lfm3/") and ".." not in path, "Unsafe board cache path")
            if ssh("sha256sum " + shlex.quote(path)).split()[0] == row["image_sha256"]:
                source = path
                break
        destination = remote + "/" + mode + ".ddr"
        if source:
            ssh("ln -s " + shlex.quote(source) + " " + shlex.quote(destination))
        else:
            need(sha(row["image_source"]) == row["image_sha256"], "Local source image changed")
            command(["scp", "-o", "BatchMode=yes", row["image_source"], HOST + ":" + destination])
        need(ssh("sha256sum " + shlex.quote(destination)).split()[0] == row["image_sha256"], "Staged DDR SHA differs")
        reused[mode] = source
    verification = ssh("python3 -B " + shlex.quote(remote + "/" + Path(__file__).name)
                       + " --verify " + shlex.quote(remote))
    need(ssh("cat /proc/sys/kernel/random/boot_id").strip() == boot, "Board rebooted during staging")
    root_command = "sudo python3 -B " + remote + "/" + Path(__file__).name + " --board " + remote
    result = {"passed": True, "evidence": "preparation-not-board", "remote": remote, "boot_id": boot,
              "manifest_sha256": sha(folder / "manifest.json"), "reused_images": reused,
              "remote_verification": verification, "root_command": root_command, "board_results": None}
    save(out / ("staging-" + stamp() + ".json"), result)
    print(root_command, flush=True)


class Engine:
    """Preverified resident instruction pool; no intermediate KV readbacks."""

    def __init__(self, transport, folder, manifest, mode):
        self.t, self.folder, self.m = transport, folder, manifest
        self.mode = manifest["modes"][mode]
        self.embeddings = (folder / "embeddings.bin").read_bytes()
        self.positions = (folder / "position-inputs.bin").read_bytes()
        self.counts = None

    def step(self, token, pos, output=False):
        need(str(token) in self.m["embedding_offsets"] and 0 <= pos < self.m["positions"], "Unprepared token/position")
        t, io = self.t, self.mode["io"]
        t.stop()
        offset = self.m["embedding_offsets"][str(token)]
        t.put(io["x"], self.embeddings[offset:offset + 8192])
        frame = self.positions[pos * 5120:(pos + 1) * 5120]
        for i, name in enumerate(("cos", "sin", "slide_cos", "slide_sin")):
            t.put(io[name], frame[i * 256:(i + 1) * 256])
        t.put(io["window_mask"], frame[1024:])
        slot = self.mode["programs"][pos]
        t.write(16, self.mode["program_at"] + slot["offset"])
        t.write(20, slot["instructions"])
        t.write(8, 2)
        t.wait(4, 0)
        t.write(8, 4)
        t.write(8, 1)
        t.wait(1, 1, seconds=180)
        t.wait(8, 8)
        cycles = t.reg(24) | t.reg(28) << 32
        snapshot = t.snap("eval12")["values"]
        if self.counts is not None:
            for key, value in snapshot.items():
                self.counts[key] = self.counts.get(key, 0) + value
        raw = struct.unpack("<512f", t.read(io["logits"], 2048)) if output else None
        return cycles / t.meta(1) * 1000, raw

    def capture(self):
        self.t.stop()
        return [(at, self.t.read(at, size)) for at, size in self.mode["state_regions"]]

    def restore(self, snapshot):
        self.t.stop()
        for at, raw in snapshot:
            self.t.put(at, raw)
        self.t.stop()


def load_ddr(t, folder, filename, address, size, digest):
    t.stop()
    with (folder / filename).open("rb") as stream:
        at = address
        for raw in iter(lambda: stream.read(8 << 20), b""):
            t.put(at, raw)
            at += len(raw)
    need(at - address == size, "Device upload size differs")
    actual = hashlib.sha256()
    for offset in range(0, size, 8 << 20):
        actual.update(t.read(address + offset, min(8 << 20, size - offset)))
    need(actual.hexdigest() == digest, "Device DDR SHA readback failed")


def start_power(power, inventory):
    if power is None:
        return None, "Power monitor unavailable"
    try:
        return power.PowerSampler(inventory).start(), None
    except (OSError, ValueError, RuntimeError) as exc:
        return None, str(exc)


def finish_power(power, sampler, begin, end, reason):
    if sampler is None:
        return {"summary": None, "unavailable_reason": reason}
    try:
        result = sampler.stop()
        raw = result["samples"]
        samples = [s for s in raw if s["monotonic_ns"] - s["read_span_ms"] * 500000 >= begin
                   and s["monotonic_ns"] + s["read_span_ms"] * 500000 <= end]
        return {"samples": samples, "excluded_boundary_samples": len(raw) - len(samples),
                "summary": power.summarize(samples) if len(samples) >= 2 else None,
                "selected_rails": result["selected_rails"], "poll_interval_s": result["poll_interval_s"],
                "scope": "All exposed rails individually; PL core three-rail sum; inference window only",
                "unavailable_reason": None if len(samples) >= 2 else "Fewer than two interior samples"}
    except (OSError, ValueError, RuntimeError) as exc:
        return {"summary": None, "unavailable_reason": str(exc)}


def evaluate(engine, item, manifest, snapshot, grammar, power=None, inventory=None):
    restore_start = time.monotonic_ns()
    engine.restore(snapshot)
    restore_ms = (time.monotonic_ns() - restore_start) / 1e6
    sampler, reason = start_power(power, inventory)
    selected, output_ids, device_times = [], [], []
    state, finish = grammar.start, "length"
    engine.counts = {}
    start = time.monotonic_ns()
    end = start
    try:
        suffix = item["prompt_ids"][manifest["prefix_tokens"]:]
        need(suffix, "Case suffix is empty")
        for i, token in enumerate(suffix):
            ms, raw = engine.step(token, manifest["prefix_tokens"] + i, output=i == len(suffix) - 1)
            device_times.append(ms)
        first_device_ms = sum(device_times)
        pos = len(item["prompt_ids"])
        for _ in range(manifest["max_new_tokens"]):
            token, state, stopped = grammar.choose(raw, state, manifest["subvocab_ids"])
            output_ids.append(token)
            selected.append(time.monotonic_ns())
            if stopped:
                finish = "stop"
                break
            if len(output_ids) < manifest["max_new_tokens"]:
                ms, raw = engine.step(token, pos, output=True)
                device_times.append(ms)
                pos += 1
        end = selected[-1]
    finally:
        power_result = finish_power(power, sampler, start, end if selected else time.monotonic_ns(), reason)
        engine.t.stop()
    text = b"".join(grammar.pieces[token] for token in output_ids if token not in grammar.eos).decode(
        "utf-8", errors="replace")
    result = {"case_id": item["case"]["id"], "category": item["category"], "evidence": "board",
              "expected_refusal": not bool(item["case"]["expect"]), "output_token_ids": output_ids,
              "raw_text": text, "finish_reason": finish, "constrained_decoding": True,
              "suffix_tokens": len(suffix), "ttft_device_ms": first_device_ms,
              "hardware_counters": engine.counts, "power": power_result, "gpu": item["gpu"],
              **metrics(start, selected, device_times, restore_ms)}
    return result


def board(folder, allow_load):
    need(hasattr(os, "geteuid") and os.geteuid() == 0, "Execute the printed sudo command in the user's board terminal")
    manifest = verify(folder, images=True)
    protocol, candidates, scoring_reason = None, None, None
    try:
        protocol, candidates = official(folder)
        protocol.verify()
    except ImportError as exc:
        protocol, candidates = None, None
        scoring_reason = str(exc)
    out = folder / ("run-" + stamp())
    out.mkdir(exist_ok=False)
    report = {"schema": "lfm3-board-eval12-v1", "evidence": "board", "passed": False,
              "manifest_sha256": sha(folder / "manifest.json"), "model_id": manifest["model_id"],
              "revision": manifest["revision"], "weights_sha256": manifest["weights_sha256"],
              "sampling": manifest["sampling"], "prefix_tokens": manifest["prefix_tokens"],
              "scoring_location": "board-and-pc-collect" if protocol else "pc-collect",
              "board_scoring_unavailable_reason": scoring_reason,
              "gpu_summary": manifest["gpu_summary"], "comparison_scope": manifest["comparison_scope"], "modes": {}}
    save(out / "report.json", report)
    b = helper("eval12_transport", folder / "granitemoe_board.py")
    transport, power, inventory = None, None, None
    try:
        reservation, loaded = b.hardware(folder, allow_load)
        transport = b.Transport()
        report.update(hardware=b.identity(transport), reservation=reservation, loaded_existing_hardware=loaded,
                      boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                      source_sha256=sha(__file__), python=sys.version)
        try:
            power = helper("eval12_power", folder / "power_monitor.py")
            inventory = power.probe()
            report["power_inventory"] = inventory
        except (OSError, ValueError, RuntimeError) as exc:
            report["power_unavailable_reason"] = str(exc)
        data = load(folder / "grammars.json")
        pieces = {int(key): bytes.fromhex(value) for key, value in load(folder / "pieces.json").items()}
        grammars = [Grammar(row, pieces, manifest["eos_ids"]) for row in data]
        for grammar in grammars:
            grammar.allowed(grammar.start)
        for mode in MODES:
            spec = manifest["modes"][mode]
            started = time.perf_counter()
            load_ddr(transport, folder, mode + ".ddr", 0, spec["image_bytes"], spec["image_sha256"])
            filename = mode + "-programs.bin"
            load_ddr(transport, folder, filename, spec["program_at"], spec["program_bytes"],
                     manifest["files"][filename])
            result = {"cold_model_and_program_load_sha_ms": (time.perf_counter() - started) * 1000, "rows": []}
            report["modes"][mode] = result
            engine = Engine(transport, folder, manifest, mode)
            started = time.perf_counter()
            prefix_device = 0
            for pos, token in enumerate(manifest["shared_prefix_ids"]):
                ms, _ = engine.step(token, pos)
                prefix_device += ms
                if pos % 64 == 0:
                    print(mode, "PREFIX", pos + 1, "/", manifest["prefix_tokens"], flush=True)
                    result["prefix_progress"] = {"completed_tokens": pos + 1, "device_ms": prefix_device}
                    save(out / "report.json", report)
            snapshot = engine.capture()
            result["prefix_once"] = {"host_ms_including_capture": (time.perf_counter() - started) * 1000,
                                     "device_ms": prefix_device, "tokens": manifest["prefix_tokens"],
                                     "snapshot_bytes": sum(len(raw) for _, raw in snapshot),
                                     "snapshot_sha256": hashlib.sha256(b"".join(x[1] for x in snapshot)).hexdigest()}
            for item in manifest["cases"]:
                row = evaluate(engine, item, manifest, snapshot, grammars[item["grammar_index"]], power, inventory)
                status, decision = None, None
                if protocol:
                    status, decision = grade(protocol, candidates, item["case"], row["raw_text"], row["finish_reason"])
                row.update(status=status, decision=decision)
                result["rows"].append(row)
                result["summary"] = aggregate(result["rows"])
                save(out / "report.json", report)
                print(mode, row["case_id"], row["status"], "TTFT_ms", round(row["warm_ttft_ms"], 3), flush=True)
            del snapshot, engine
        report["passed"] = all(len(r["rows"]) == 12 for r in report["modes"].values())
        report["official_scoring_complete"] = protocol is not None
    except BaseException as exc:
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        if transport:
            try:
                transport.stop()
            except Exception as exc:
                report["passed"], report["cleanup_error"] = False, str(exc)
            os.close(transport.fd)
        save(out / "report.json", report)
        (out / "summary.md").write_text(markdown(report), encoding="utf-8")
        print(json.dumps({"passed": report["passed"], "report": str(out / "report.json")}), flush=True)
    return report


def markdown(report):
    lines = ["# LFM3 twelve-case board evaluation", "", report.get("comparison_scope", ""), "",
             "| Backend | Cases | Intent | Syntax | Warm TTFT ms | Decode tok/s |", "|---|---:|---|---:|---:|---:|"]
    groups = {"RTX 4060 BF16": report.get("gpu_summary", {})}
    groups.update({name: value.get("summary", {}) for name, value in report.get("modes", {}).items()})
    for name, row in groups.items():
        def show(key):
            value = row.get(key)
            return "N/A" if value is None else f"{value:.3f}" if isinstance(value, float) else str(value)
        lines.append(f"| {name} | {show('cases')} | {show('intent_match')} | {show('syntax_valid_rate')} | "
                     f"{show('mean_warm_ttft_ms')} | {show('mean_decode_tok_per_s')} |")
    lines.extend(["", "Board suffix TTFT excludes restore, cold loading and once-only shared prefill.",
                  "restore_plus_ttft_ms includes restore. GPU recorded TTFT includes full prompt prefill.",
                  "Power: all exposed rails individually; selected PL core rails are not whole-board input power.",
                  "Accuracy is official frozen-scoring output, not a threshold for acquisition success."])
    return "\n".join(lines) + "\n"


def collect(out):
    stage_files = sorted(out.glob("staging-*.json"))
    need(stage_files, "No staging record")
    remote = load(stage_files[-1])["remote"]
    need(remote.startswith("/home/ubuntu/opentpu-lfm3-eval12/lfm3-board-eval12-") and ".." not in remote,
         "Unsafe remote evidence path")
    runs = ssh("find " + shlex.quote(remote) + " -mindepth 1 -maxdepth 1 -type d -name 'run-*'").splitlines()
    need(runs, "No board run found")
    destination = out / ("evidence-" + stamp())
    destination.mkdir(exist_ok=False)
    protocol, candidates = official(out / "payload")
    protocol.verify()
    manifest = verify(out / "payload")
    expected = {c["case"]["id"]: c["case"] for c in manifest["cases"]}
    for remote_run in runs:
        need(remote_run.startswith(remote + "/run-") and ".." not in remote_run, "Unsafe board run path")
        command(["scp", "-o", "BatchMode=yes", "-r", HOST + ":" + remote_run, destination])
        local = destination / Path(remote_run).name
        report = load(local / "report.json")
        need(report["evidence"] == "board" and report["manifest_sha256"] == sha(out / "payload/manifest.json"),
             "Board result provenance differs")
        scored = json.loads(json.dumps(report))
        for mode in scored["modes"].values():
            for row in mode["rows"]:
                status, decision = grade(protocol, candidates, expected[row["case_id"]], row["raw_text"],
                                         row["finish_reason"])
                if row.get("status") is not None:
                    need(status == row["status"] and decision == row["decision"], "Board/PC official scoring differs")
                row.update(status=status, decision=decision)
            mode["summary"] = aggregate(mode["rows"])
        scored["pc_official_rescore_verified"] = True
        scored["official_scoring_complete"] = True
        save(local / "rescored-report.json", scored)
        (local / "summary.md").write_text(markdown(scored), encoding="utf-8")
        print(local / "rescored-report.json")


def self_test():
    import unittest

    class Checks(unittest.TestCase):
        def test_prefix(self):
            self.assertEqual(common_prefix([[1, 2, 3], [1, 2, 4]]), 2)

        def test_timing(self):
            row = metrics(0, [1000000, 3000000], [0.5, 1], 5)
            self.assertEqual(row["warm_ttft_ms"], 1)
            self.assertEqual(row["decode_tok_per_s"], 500)

        def test_missing(self):
            self.assertIsNone(aggregate([])["mean_warm_ttft_ms"])

        def test_mask_and_eos(self):
            grammar = Grammar({"edges": [[[65, [1]]], []], "eps": [[], []], "start": [0], "accept": 1},
                              {5: b"A", 1: b"EOS"}, [1])
            logits = [0.0] * 512
            logits[511] = 100
            token, state, stopped = grammar.choose(logits, grammar.start, list(range(385)))
            self.assertEqual((token, stopped), (5, False))
            self.assertTrue(grammar.choose(logits, state, list(range(385)))[2])

        def test_pending_score_is_not_zero(self):
            row = aggregate([{"status": None, "expected_refusal": True}])
            self.assertIsNone(row["intent_match"])
            self.assertIsNone(row["wrong_admission_rate"])

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Checks))
    return result.wasSuccessful()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--self-test", action="store_true")
    commands.add_argument("--prepare", action="store_true")
    for name in ("stage", "board", "collect", "verify"):
        commands.add_argument("--" + name, type=Path)
    parser.add_argument("--model", type=Path, default=MODEL)
    parser.add_argument("--max-new-tokens", type=int, default=256)
    parser.add_argument("--load-hardware", action="store_true")
    args = parser.parse_args()
    need(not args.load_hardware or args.board, "--load-hardware is board-only")
    if args.self_test:
        return 0 if self_test() else 1
    if args.prepare:
        try:
            prepare(args)
        except BaseException as exc:
            if hasattr(args, "created_output"):
                save(args.created_output / "report.json", {"passed": False, "evidence": "preparation-not-board",
                     "error": {"type": type(exc).__name__, "message": str(exc)}, "board_results": None})
            raise
    elif args.stage:
        stage(args.stage.resolve())
    elif args.board:
        return 0 if board(args.board.resolve(), args.load_hardware)["passed"] else 1
    elif args.collect:
        collect(args.collect.resolve())
    elif args.verify:
        verify(args.verify.resolve(), images=True)
        print(json.dumps({"passed": True, "evidence": "preparation-not-board"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
