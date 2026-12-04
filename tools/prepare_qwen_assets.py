"""Prepare and verify pinned Qwen3-0.6B assets; no forward pass or quantization."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from unittest.mock import patch
import traceback

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "Qwen/Qwen3-0.6B"
FILES = ("config.json", "generation_config.json", "tokenizer.json", "tokenizer_config.json",
         "vocab.json", "merges.txt", "model.safetensors", "LICENSE", "README.md")


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def external_directory(path):
    path = path.resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError("Model assets must be outside the project repository")
    if any((p / ".git").exists() for p in (path, *path.parents)):
        raise ValueError("Model assets must not be inside any Git worktree")
    return path


def file_record(path, remote):
    sha256 = hashlib.sha256()
    blob = hashlib.sha1(b"blob " + str(path.stat().st_size).encode() + b"\0")
    with path.open("rb") as stream:
        while chunk := stream.read(8 << 20):
            sha256.update(chunk)
            if not remote["lfs_sha256"]:
                blob.update(chunk)
    actual = dict(path=path.name, size_bytes=path.stat().st_size, sha256=sha256.hexdigest())
    if actual["size_bytes"] != remote["size_bytes"]:
        raise ValueError(f"File size mismatch: {path.name}")
    if remote["lfs_sha256"]:
        if actual["sha256"] != remote["lfs_sha256"]:
            raise ValueError(f"Official LFS SHA256 mismatch: {path.name}")
    elif blob.hexdigest() != remote["git_blob_sha1"]:
        raise ValueError(f"Official Git blob hash mismatch: {path.name}")
    return actual


def download_weight(asset_dir, revision, size):
    """Bounded ranged requests avoid a stalled whole-file CDN response."""
    import requests
    from huggingface_hub import hf_hub_url
    target = asset_dir / "model.safetensors"
    if target.exists():
        return  # verify_local must still check the official size and hash.
    partial = asset_dir / "model.safetensors.partial"
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        raise ValueError("Partial file larger than official weight")
    with partial.open("ab") as stream, requests.Session() as session:
        while offset < size:
            end = min(offset + (32 << 20), size) - 1
            url = hf_hub_url(MODEL_ID, "model.safetensors", revision=revision)
            # Distinct URLs also avoid intermediary caches reusing a different range.
            with session.get(url, params={"range_start": offset, "range_end": end},
                             headers={"Range": f"bytes={offset}-{end}", "Accept-Encoding": "identity"},
                             stream=True, timeout=(10, 45)) as response:
                response.raise_for_status()
                if response.status_code != 206 or response.headers.get("Content-Range") != f"bytes {offset}-{end}/{size}":
                    raise ValueError("Server did not return the requested weight range")
                received = 0
                for chunk in response.iter_content(1 << 20):
                    received += len(chunk)
                    if offset + received > end + 1:
                        raise ValueError("Weight range larger than requested")
                    stream.write(chunk)
                if received != end - offset + 1:
                    raise ValueError("Incomplete weight range")
            offset = end + 1
            stream.flush()
            print(f"Weight: {offset}/{size} bytes ({offset / size:.1%})", flush=True)
    partial.rename(target)


def verify_local(asset_dir, metadata, report):
    import requests
    import torch
    from safetensors import safe_open
    from transformers import AutoConfig, AutoTokenizer

    records = []
    for remote in metadata["files"]:
        name = remote["path"]
        if name not in FILES:
            raise ValueError(f"Unexpected asset filename: {name}")
        path = asset_dir / name
        external_directory(path.resolve().parent)
        actual = file_record(path, remote)
        if remote.get("sha256") and actual["sha256"] != remote["sha256"]:
            raise ValueError(f"Locked SHA256 mismatch: {name}")
        records.append(dict(remote, **actual))
        print(f"Hash verified: {name}", flush=True)
    if {r["path"] for r in records} != set(FILES):
        raise ValueError("Asset list incomplete")
    report["files"] = records

    attempts = []
    def reject_network(*args, **kwargs):
        attempts.append("HTTP request blocked")
        raise RuntimeError("Network forbidden during offline asset validation")
    # local_files_only plus a network guard verifies this stage makes no HTTP requests.
    with patch.object(requests.sessions.Session, "request", side_effect=reject_network):
        config = AutoConfig.from_pretrained(asset_dir, local_files_only=True, trust_remote_code=False)
        tokenizer = AutoTokenizer.from_pretrained(asset_dir, local_files_only=True, trust_remote_code=False)
        prompt = "请用一句话介绍南京。"
        raw_ids = tokenizer.encode(prompt, add_special_tokens=False)
        chat_ids = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}], tokenize=True,
            add_generation_prompt=True, enable_thinking=False)
        tensors, dtypes, elements = [], Counter(), 0
        with safe_open(asset_dir / "model.safetensors", framework="pt", device="cpu") as weights:
            for name in weights.keys():
                value = weights.get_tensor(name)
                if not bool(torch.isfinite(value).all()):
                    raise ValueError(f"Nonfinite tensor: {name}")
                tensors.append(dict(name=name, shape=list(value.shape), dtype=str(value.dtype)))
                dtypes[str(value.dtype)] += 1
                elements += value.numel()
            if "model.embed_tokens.weight" not in weights.keys():
                raise ValueError("Expected embedding tensor missing")
            shape = weights.get_slice("model.embed_tokens.weight").get_shape()
            if shape != [config.vocab_size, config.hidden_size]:
                raise ValueError("Embedding shape disagrees with config")
    if config.model_type != "qwen3" or not raw_ids or not chat_ids:
        raise ValueError("Unexpected model config or empty tokenization")
    report.update(config={k: getattr(config, k, None) for k in (
        "model_type", "architectures", "hidden_size", "intermediate_size", "num_hidden_layers",
        "num_attention_heads", "num_key_value_heads", "head_dim", "vocab_size", "tie_word_embeddings")},
        original_weight_dtypes=dict(dtypes), tensor_count=len(tensors), stored_elements=elements,
        tensors=tensors, fixed_prompt=prompt, prompt_token_ids=raw_ids, chat_token_ids=chat_ids,
        chat_template_options=dict(enable_thinking=False, add_generation_prompt=True),
        offline_http_attempts=len(attempts), offline_load_passed=True,
        sampling=dict(method="greedy", executed=False),
        quantization=dict(applied=False, format="original checkpoint; no OpenTPU quantization"))
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-root", type=Path, required=True)
    parser.add_argument("--revision", required=True, help="Full 40-character model commit SHA")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--lock", type=Path, help="Existing lock required in offline mode")
    parser.add_argument("--lock-output", type=Path, help="New small JSON lock, never overwritten")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    out = (args.output or ROOT / "output" / "model-assets" / now.strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(schema_version=1, created_utc=now.isoformat(), model_id=MODEL_ID,
                  revision=args.revision, scope="asset integrity and offline loading only",
                  inference_executed=False, hardware_performance_measured=False, passed=False,
                  python=sys.version,
                  git_commit=git("rev-parse", "HEAD"), git_status=git("status", "--short"),
                  source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    try:
        if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
            raise ValueError("Use an immutable full commit SHA, not main")
        asset_root = external_directory(args.asset_root)
        asset_dir = external_directory(asset_root / args.revision)
        report["asset_directory"] = str(asset_dir)
        if args.lock_output and args.lock_output.exists():
            raise FileExistsError("Refusing to overwrite existing lock")
        if args.download:
            from huggingface_hub import HfApi, snapshot_download
            info = HfApi().model_info(MODEL_ID, revision=args.revision, files_metadata=True)
            if info.sha != args.revision:
                raise ValueError("Remote revision mismatch")
            siblings = {s.rfilename: s for s in info.siblings}
            metadata = dict(model_id=MODEL_ID, revision=info.sha, files=[])
            for name in FILES:
                s = siblings[name]
                metadata["files"].append(dict(path=name, size_bytes=s.size,
                    git_blob_sha1=s.blob_id, lfs_sha256=s.lfs.sha256 if s.lfs else None))
            (out / "remote-metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            asset_root.mkdir(parents=True, exist_ok=True)
            total = sum(f["size_bytes"] for f in metadata["files"])
            if shutil.disk_usage(asset_root).free < total * 2 + (128 << 20):
                raise OSError("Insufficient free space for assets and download temporary files")
            print(f"Downloading immutable revision {info.sha}; selected bytes: {total}", flush=True)
            snapshot_download(MODEL_ID, revision=info.sha,
                              allow_patterns=[f for f in FILES if f != "model.safetensors"],
                              local_dir=asset_dir, cache_dir=asset_root / "_hf_cache", max_workers=2)
            download_weight(asset_dir, info.sha, siblings["model.safetensors"].size)
        else:
            if not args.lock:
                raise ValueError("Offline verification requires --lock")
            metadata = json.loads(args.lock.read_text(encoding="utf-8"))
            if metadata["model_id"] != MODEL_ID or metadata["revision"] != args.revision:
                raise ValueError("Lock model/revision mismatch")
        report["environment"] = {p: importlib.metadata.version(p) for p in (
            "torch", "transformers", "huggingface-hub", "safetensors", "tokenizers")}
        records = verify_local(asset_dir, metadata, report)
        if args.lock_output:
            lock = dict(schema_version=1, model_id=MODEL_ID, revision=args.revision,
                        source_url=f"https://huggingface.co/{MODEL_ID}/tree/{args.revision}",
                        files=records, config=report["config"],
                        original_weight_dtypes=report["original_weight_dtypes"],
                        quantization=report["quantization"])
            with args.lock_output.open("x", encoding="utf-8") as stream:
                json.dump(lock, stream, ensure_ascii=False, indent=2)
        report["passed"] = True
    except Exception:
        report["error"] = traceback.format_exc()
        print(report["error"], flush=True)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
