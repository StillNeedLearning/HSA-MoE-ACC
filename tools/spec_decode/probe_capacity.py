"""Compile official LFM3 geometry without allocating or quantizing weights."""
from dataclasses import replace
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from .lfm3_target import adapter, ROOT
from .rows import RowsKernel


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'output/spec-rows-capacity/report.json')
    parser.add_argument('--all-positions', action='store_true')
    parser.add_argument('--model-config', type=Path, default=ROOT.parent / "model_assets/LFM3-Omni-2B/config.json")
    args=parser.parse_args()
    B = adapter()
    a = B.Architecture.read(args.model_config)
    u, Image = B.make_types(a)
    cfg = replace(u.target.config(os.path.relpath(ROOT / "configs/zcu102-qwen3-d128.toml")), DRAM_BYTES=2 << 30)
    image = Image(cfg, "fp4-subvocab", cap=128, vocab=a.vocab)
    target = SimpleNamespace(a=a, u=u, B=B, image=image, cfg=cfg)
    kernel = RowsKernel(target)
    report = {"scope": "official geometry compile only; no weights or execution", "cases": []}
    for pos in (range(127) if args.all_positions else (0, 12, 123)):
        for n in (1, 2, 4):
            if pos + n > 127: continue
            print(f"Compiling official geometry position={pos}, rows={n}", flush=True)
            try:
                program = kernel.compile(pos, n)
                metrics = kernel.compile_metrics[(pos, n)]
                report["cases"].append({"position": pos, "rows": n, **metrics,
                                        "fits_imem": len(program) <= 4096})
                print(metrics, flush=True)
            except Exception as exc:
                if "TMEM exhausted" not in str(exc):
                    raise
                report["cases"].append({"position": pos, "rows": n,
                                        "error": f"{type(exc).__name__}: {exc}"})
                print(report["cases"][-1], flush=True)
    report["legal_by_position"] = {str(p): max((c["rows"] for c in report["cases"]
        if c["position"] == p and c.get("fits_imem")), default=0)
        for p in sorted({c["position"] for c in report["cases"]})}
    output = args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(output, flush=True)


if __name__ == "__main__":
    main()
