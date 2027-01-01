"""Full 2B weights: numerical two-row acceptance/rejection and continuation.

Short raw token fixture for protocol coverage, NOT a language quality benchmark.
"""
import argparse
import copy
import json
from pathlib import Path

from .lfm3_target import LFM3ISATarget, ROOT
from .rows import RowsKernel
from .state_commit import publish_prefix
from .run_isa import ProgressHeartbeat


def run(args, progress):
    output = args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError('Choose a new evidence output file')
    report = {'passed': False, 'evidence': 'full-checkpoint-functional-isa',
              'hardware_performance': None, 'scope': 'controlled raw-token two-row numerical validation',
              'cases': []}
    def save():
        output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    save()
    try:
        target = LFM3ISATarget.from_checkpoint(args.model, progress=progress,
                                             packed_cache=args.cache)
        kernel = RowsKernel(target, max_rows=2)
        prompt = [124894]  # Official BOS; intentionally short numerical fixture.
        seed = target.prefill(prompt)
        initial = target.checkpoint()
        expected_next = target.feed(seed, target.position)
        prefix_one = copy.deepcopy(target.records[-1])
        bonus = target.feed(expected_next, target.position)
        prefix_two = copy.deepcopy(target.records[-1])
        next_after_accept = target.feed(bonus, target.position)
        after_accept = copy.deepcopy(target.records[-1])
        report.update(model_directory=str(args.model.resolve()), prompt_ids=prompt, seed=seed,
                      weight_sha256=target.B.sha(args.model / 'model.safetensors'),
                      source_sha256={p.name: target.B.sha(p) for p in
                        [Path(__file__), ROOT/'tools/spec_decode/rows.py', ROOT/'tools/spec_decode/state_commit.py']},
                      image_bytes=target.image.nbytes)
        for matched in (True, False):
            target.restore(initial)
            candidate = expected_next if matched else (expected_next+1) % target.a.vocab
            progress(f"Two-row Verify: controlled {'accept' if matched else 'reject'}")
            result = kernel.execute([seed, candidate], target.position)
            if result['logits_sha256'][0] != prefix_one['logits_sha256']:
                raise AssertionError('First row logits differ')
            if matched and result['logits_sha256'][1] != prefix_two['logits_sha256']:
                raise AssertionError('Second row logits differ on accepted candidate')
            accepted = 2 if matched else 1
            metrics = publish_prefix(target, result, [seed, candidate], accepted)
            expected_state = prefix_two if matched else prefix_one
            if target.state_digest() != expected_state['state_sha256']:
                raise AssertionError('Published accepted state differs')
            pending = bonus if matched else expected_next
            actual = target.feed(pending, target.position)
            reference = after_accept if matched else prefix_two
            if actual != (next_after_accept if matched else bonus) or \
                    target.records[-1]['logits_sha256'] != reference['logits_sha256'] or \
                    target.state_digest() != reference['state_sha256']:
                raise AssertionError('Continuation after commit differs')
            report['cases'].append({'matched': matched, 'passed': True, 'candidate': candidate,
                'accepted_inputs': accepted, 'commit': metrics,
                'mm_read_bytes': result['mm_read_bytes'],
                'compile': kernel.compile_metrics[(len(prompt),2)],
                'continuation_token': actual})
            save()
            progress(f"Passed controlled {'accept' if matched else 'reject'} including continuation")
        report['passed'] = True
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        save()
        progress(f"Evidence {output.resolve()}, passed={report['passed']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with ProgressHeartbeat() as progress:
        run(args, progress)


if __name__ == '__main__':
    main()
