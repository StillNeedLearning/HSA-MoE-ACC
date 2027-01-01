"""Run E4-A against the existing LFM3 numerical ISA adapter, save JSON evidence."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import threading
import time

from .lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
from .session import NGramDraft, SerialSpecSession


class ProgressHeartbeat:
    """Keep long image packing/ISA calls visibly alive, including a stuck stage."""

    def __init__(self):
        self.message = "Starting"
        self.changed = time.monotonic()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def __call__(self, message):
        self.message, self.changed = message, time.monotonic()
        print(message, flush=True)

    def _run(self):
        while not self.stop.wait(30):
            elapsed = time.monotonic() - self.changed
            print(f"[waiting {elapsed:.0f}s] {self.message}", flush=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=1)


class ReferenceDraft:
    """Oracle-only path coverage, never measured as a deployable algorithm."""

    def __init__(self, prompt, outputs, vocab, reject_at=None):
        self.prompt, self.outputs, self.vocab = tuple(prompt), tuple(outputs), vocab
        self.reject_at = reject_at

    def propose(self, published, limit):
        offset = len(published) - len(self.prompt)
        expected = self.prompt + self.outputs[:offset]
        if tuple(published) != expected:
            raise AssertionError("Session prefix differs from ordinary decode")
        guesses = list(self.outputs[offset:offset + limit])
        if self.reject_at is not None and self.reject_at < len(guesses):
            guesses[self.reject_at] = (guesses[self.reject_at] + 1) % self.vocab
        return guesses


def compare(target, prompt, max_new=8, gammas=(1, 3), eos_ids=(), cover_forced=True):
    if max_new < 1 or len(prompt) + max_new - 1 > min(target.image.cap, 127):
        raise ValueError("Output budget exceeds the selected input-position capacity")
    target.reset()
    seed = target.prefill(prompt)
    outputs = [seed]
    while len(outputs) < max_new and outputs[-1] not in eos_ids:
        outputs.append(target.feed(outputs[-1], target.position))
    reference = list(target.records)
    cases = []
    drafts = [(f"ngram-g{g}", g, NGramDraft()) for g in gammas]
    if cover_forced:
        for g in gammas:
            for reject in (None, *range(g)):
                drafts.append((f"oracle-g{g}-reject-{reject}", g,
                               ReferenceDraft(prompt, outputs, target.a.vocab, reject)))
    for label, gamma, draft in drafts:
        if target.progress:
            target.progress(f"Starting {label}")
        target.reset()
        replay_seed = target.prefill(prompt)
        if replay_seed != seed:
            raise AssertionError("Prefill is not deterministic")
        session = SerialSpecSession(target, draft, prompt, seed, eos_ids,
                                    last_input_pos=min(126, target.image.cap - 1))
        emitted = [seed]
        while len(emitted) < max_new and not session.stopped:
            emitted.extend(session.advance(max_new - len(emitted), gamma).emitted_ids)
        if emitted != outputs or len(reference) != len(target.records):
            raise AssertionError(f"{label}: ordinary/speculative output length or token mismatch")
        for expected, actual in zip(reference, target.records):
            for key in ("position", "input_token", "decision", "logits_sha256", "state_sha256"):
                if expected[key] != actual[key]:
                    raise AssertionError(f"{label}: position {actual['position']}, mismatch {key}")
        proposals = sum(len(t.draft_ids) for t in session.traces)
        accepted = sum(t.accepted_drafts for t in session.traces)
        cases.append({"case": label, "gamma": gamma, "passed": True,
                      "oracle_control_fixture": isinstance(draft, ReferenceDraft),
                      "generated_ids": emitted, "proposed_drafts": proposals,
                      "accepted_drafts": accepted, "rounds": [asdict(t) for t in session.traces],
                      "steps": list(target.records)})
    return {"passed": True, "reference_ids": outputs, "reference_steps": reference, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--fixture", action="store_true", help="Reduced seeded random model, NOT the 2B checkpoint")
    choice.add_argument("--model", type=Path, help="Local official checkpoint directory")
    prompts = parser.add_mutually_exclusive_group()
    prompts.add_argument("--prompt-ids", help="Comma-separated tokenizer IDs, not text")
    prompts.add_argument("--prompt", help="Text-only user message with local official chat template")
    parser.add_argument("--max-new", type=int, default=8, help="Total outputs INCLUDING initial seed")
    parser.add_argument("--eos-ids", default=None, help="Defaults to local generation_config.json for --model")
    parser.add_argument("--mode", choices=("fp4-subvocab", "mixed-subvocab"), default="fp4-subvocab")
    parser.add_argument("--subvocab-ids", type=Path, help="Optional JSON list; restricts BOTH reference and E4 output")
    parser.add_argument("--forced-coverage", action="store_true", help="Also run oracle control fixtures (default for --fixture)")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    tokenizer, rendered = None, None
    if args.prompt is not None:
        if args.fixture:
            parser.error("--prompt requires --model and local tokenizer assets")
        from .text import tokenize_prompt
        tokenizer, rendered, prompt = tokenize_prompt(args.model, args.prompt)
    else:
        if not args.fixture and args.prompt_ids is None:
            parser.error("--model requires --prompt or --prompt-ids")
        prompt = [int(x) for x in (args.prompt_ids or "1,2,3,1").split(",")]
    if args.eos_ids is not None:
        eos = tuple(int(x) for x in args.eos_ids.split(",") if x)
    elif args.model and (args.model / "generation_config.json").exists():
        value = json.loads((args.model / "generation_config.json").read_text())["eos_token_id"]
        eos = tuple(value if isinstance(value, list) else [value])
    else:
        eos = ()
    if args.max_new < 1 or len(prompt) + args.max_new - 1 > 127:
        parser.error("prompt plus output budget exceeds the default position range")
    with ProgressHeartbeat() as progress:
        execute(args, prompt, eos, progress, tokenizer, rendered)


def execute(args, prompt, eos, progress, tokenizer=None, rendered=None):
    if args.fixture:
        a = reduced_architecture()
        target = LFM3ISATarget(a, RandomWeights(a), args.mode, progress=progress)
        source = {"kind": "reduced-seeded-random", "seed": 17,
                  "official_checkpoint": False, "architecture": asdict(a)}
    else:
        ids = json.loads(args.subvocab_ids.read_text(encoding="utf-8-sig")) if args.subvocab_ids else None
        target = LFM3ISATarget.from_checkpoint(args.model, mode=args.mode, vocab_ids=ids, progress=progress)
        source = {"kind": "local-checkpoint", "model_directory": str(args.model.resolve()),
                  "config_sha256": target.B.sha(args.model / "config.json"),
                  "weights": {p.name: target.B.sha(p) for p in sorted(args.model.glob("*.safetensors"))},
                  "output_vocabulary": "full" if ids is None else ids}
        source["text_assets"] = {p.name: target.B.sha(p) for p in
                                 (args.model / name for name in
                                  ("tokenizer.json", "tokenizer_config.json", "chat_template.jinja"))
                                 if p.exists()}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = args.output or Path("output") / f"spec-decode-{stamp}" / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"evidence": "functional-isa", "hardware_performance": None,
              "scope": "E4-A serial, same-format logits/state equivalence; NOT multirow E4-B",
              "source": source, "python": platform.python_version(), "passed": False,
              "mode": args.mode, "prompt_ids": prompt, "eos_ids": eos,
              "prompt_text": args.prompt, "rendered_prompt": rendered,
              "image_bytes": target.image.nbytes}
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    try:
        report.update(compare(target, prompt, args.max_new, eos_ids=eos,
                              cover_forced=args.fixture or args.forced_coverage))
        if tokenizer:
            report["generated_text"] = tokenizer.decode(report["reference_ids"], skip_special_tokens=True)
            progress(f"Generated text: {report['generated_text']!r}")
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        progress(f"Report: {path.resolve()}, passed={report['passed']}")


if __name__ == "__main__":
    main()
