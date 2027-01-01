"""Natural n-gram, actual multirow ISA, serial numerical/traffic comparison.

No oracle candidates. CPU simulation times are diagnostic, never board speedups.
"""
import argparse
import copy
import hashlib
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from .lfm3_target import LFM3ISATarget, ROOT
from .multi_session import MultiSpecSession
from .rows import RowsKernel
from .run_isa import ProgressHeartbeat
from .session import NGramDraft
from .text import tokenize_messages


DEFAULT_PROMPTS = [
    {'name': 'repeat', 'text': 'Continue this pattern, without explanation: red blue red blue red blue', 'max_new': 16},
    {'name': 'ordinary', 'text': 'What is the capital of France? Answer in one short sentence.', 'max_new': 12},
]


class TimedDraft(NGramDraft):
    elapsed_ns = 0

    def propose(self, published, limit):
        start = time.perf_counter_ns()
        guesses = super().propose(published, limit)
        self.elapsed_ns += time.perf_counter_ns() - start
        return guesses


def summarize(cases):
    """Natural gamma-one trials only. Count fallback and truncated rounds."""
    groups = {}
    for case in cases:
        if not case["passed"]:
            raise ValueError("Invalid trial")
        domain = case.get("domain", case["name"])
        counts = groups.setdefault(domain, dict(samples=0, rounds=0, proposed=0,
                                                accepted=0, emitted=0, discarded=0))
        counts["samples"] += 1
        for r in case["rounds"]:
            proposals = len(r["draft_ids"])
            hits = r["accepted_drafts"]
            emitted = len(r["emitted_ids"])
            if not (0 <= hits <= proposals <= 1 and 1 <= emitted <= 1 + hits):
                raise ValueError("Expected gamma-one trace")
            counts["rounds"] += 1
            counts["proposed"] += proposals
            counts["accepted"] += hits
            counts["emitted"] += emitted
            counts["discarded"] += 1 + proposals - emitted
    for c in groups.values():
        n, p = c["rounds"], c["proposed"]
        c.update(acceptance=c["accepted"]/p if p else None,
                 proposal_coverage=p/n if n else None,
                 pi1=c["accepted"]/n if n else None,
                 emitted_per_round=c["emitted"]/n if n else None)
    return groups


def compare(target, kernel, prompt, max_new, eos_ids=(), progress=lambda message: None):
    if type(max_new) is not int or max_new < 1 or not prompt or len(prompt)+max_new-1 > min(target.image.cap, 127):
        raise ValueError('Prompt/output exceeds supported position range')
    target.reset()
    seed = target.prefill(prompt)
    initial = target.checkpoint()
    counts = target.B.instrument_matrix_reads(target.image, target.machine.slices[0])
    start = time.perf_counter()
    outputs = [seed]
    while len(outputs) < max_new and outputs[-1] not in eos_ids:
        outputs.append(target.feed(outputs[-1], target.position))
    serial_wall = time.perf_counter()-start
    reference = copy.deepcopy(target.records[len(prompt):])
    serial_counts = dict(counts)
    target.restore(initial)
    draft = TimedDraft()
    session = MultiSpecSession(target, kernel, draft, prompt, seed, eos_ids)
    actual = [seed]
    start = time.perf_counter()
    while len(actual) < max_new and not session.stopped:
        trace = session.advance(max_new-len(actual), gamma=1)
        actual.extend(trace.emitted_ids)
        offset = len(target.records)-len(prompt)
        if (offset != len(actual)-1 or trace.pending_token != outputs[offset]
                or trace.state_pos_after != len(prompt)+offset-1
                or trace.state_digest != reference[offset-1]["state_sha256"]):
            raise AssertionError(f"Pending or committed prefix mismatch at round {trace.round_id}")
        for expected, observed in zip(reference[:offset], target.records[len(prompt):]):
            for key in ('position', 'input_token', 'decision', 'logits_sha256', 'state_sha256'):
                if expected[key] != observed[key]:
                    raise AssertionError(f'Natural draft mismatch: position={observed["position"]}, key={key}')
        progress(f'Natural ngram round {trace.round_id}: rows={session.verifications[-1]["rows"]}, '
                 f'proposed={len(trace.draft_ids)}, accepted={trace.accepted_drafts}, outputs={len(actual)}')
    if actual != outputs or len(target.records)-len(prompt) != len(reference):
        raise AssertionError('Natural draft output/committed length differs from serial')
    multi_counts = {key: sum(v['mm_read_bytes'].get(key, 0) for v in session.verifications)
                    for key in serial_counts}
    proposals = sum(len(t.draft_ids) for t in session.traces)
    accepted = sum(t.accepted_drafts for t in session.traces)
    return {'passed': True, 'generated_ids': actual, 'draft_cpu_ns': draft.elapsed_ns,
            'proposed_drafts': proposals, 'accepted_drafts': accepted,
            'acceptance_fraction': accepted/proposals if proposals else None,
            'verify_calls': len(session.traces),
            'verify_rows': sum(v['rows'] for v in session.verifications),
            'discarded_rows': sum(v['discarded_verify_rows'] for v in session.verifications),
            'commit_replay_rows': sum(v['commit_replay_rows'] for v in session.verifications),
            'serial_decode_mm_read_bytes': serial_counts, 'spec_decode_mm_read_bytes': multi_counts,
            'serial_cpu_decode_wall_s': serial_wall,
            'spec_cpu_decode_wall_s': time.perf_counter()-start,
            'prefill_excluded_from_traffic_and_wall': True,
            'rounds': [asdict(t) for t in session.traces], 'reference_steps': reference,
            'committed_steps': copy.deepcopy(target.records[len(prompt):])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--prompts', type=Path, help='JSON list of name/text/max_new; default two fixed short cases')
    args = parser.parse_args()
    args.model = args.model.resolve()
    if args.output.exists():
        raise FileExistsError('Choose a fresh output file')
    prompts = json.loads(args.prompts.read_text(encoding='utf-8-sig')) if args.prompts else DEFAULT_PROMPTS
    if not isinstance(prompts, list) or not prompts:
        raise ValueError('Nonempty prompt list required')
    # Tokenize and validate all inputs before loading/packing the large checkpoint.
    prepared = []
    for row in prompts:
        messages = row.get("messages", [{"role":"user", "content":row.get("text")}])
        tokenizer, rendered, ids = tokenize_messages(args.model, messages)
        budget = row.get('max_new', 16)
        if type(budget) is not int or budget < 1 or len(ids)+budget-1 > 127:
            raise ValueError('Invalid prompt/output budget')
        prepared.append((row, tokenizer, rendered, ids, budget))
    eos = json.loads((args.model/'generation_config.json').read_text(encoding='utf-8'))['eos_token_id']
    eos = eos if isinstance(eos, list) else [eos]
    report = {'passed': False, 'state': 'running', 'started_utc': datetime.now(timezone.utc).isoformat(),
              'scope': 'natural ngram workloads, full-weight functional ISA, not representative benchmark or board performance',
               "dataset_sha256": hashlib.sha256(json.dumps(prompts, sort_keys=True).encode()).hexdigest(),
              "draft": 'published-history-only ngram, gamma1, max_ngram4', 'cases': []}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        tmp = args.output.with_suffix('.tmp')
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(args.output)
    save()
    try:
        with ProgressHeartbeat() as progress:
            target = LFM3ISATarget.from_checkpoint(args.model, progress=progress, packed_cache=args.cache)
            kernel = RowsKernel(target, max_rows=2)
            report.update(weight_sha256=target.B.sha(args.model/'model.safetensors'),
                          model_directory=str(args.model.resolve()), packed_cache=str(args.cache.resolve()),
                          source_sha256={str(p.relative_to(ROOT)): target.B.sha(p) for p in
                            [Path(__file__), ROOT/'tools/spec_decode/session.py', ROOT/'tools/spec_decode/rows.py',
                             ROOT/'tools/spec_decode/multi_session.py', ROOT/'tools/spec_decode/state_commit.py']})
            for row, tokenizer, rendered, ids, budget in prepared:
                report['current_case'] = row['name']; save()
                progress(f'Workload {row["name"]}: prompt={len(ids)} tokens, output budget={budget}')
                result = compare(target, kernel, ids, budget, eos, progress)
                result.update(name=row['name'], domain=row.get('domain', row['name']), prompt_text=row.get('text'), messages=row.get('messages'), rendered_prompt=rendered,
                              prompt_ids=ids, max_new=budget,
                              generated_text=tokenizer.decode(result['generated_ids'], skip_special_tokens=True))
                report["cases"].append(result)
                report["by_domain"] = summarize(report["cases"])
                save()
            report.update(passed=True, state='passed')
    except BaseException as exc:
        report.update(state='failed', error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        report['finished_utc'] = datetime.now(timezone.utc).isoformat(); save()


if __name__ == '__main__':
    main()
