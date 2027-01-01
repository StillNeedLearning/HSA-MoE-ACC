"""Reproducible continuous multirow ISA reference, with explicit replay cost."""
from dataclasses import asdict
import argparse
import json
from pathlib import Path

from .lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
from .multi_session import MultiSpecSession
from .rows import RowsKernel
from .run_isa import ReferenceDraft


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('output/spec-multi-session/report.json'))
    args=parser.parse_args()
    a = reduced_architecture()
    t = LFM3ISATarget(a, RandomWeights(a), progress=lambda s: print(s, flush=True))
    kernel = RowsKernel(t)
    prompt = [1, 2, 3, 4, 5, 6]
    seed = t.prefill(prompt)
    outputs = [seed]
    for _ in range(9):
        outputs.append(t.feed(outputs[-1], t.position))
    reference = list(t.records)
    cases = []
    for gamma in (1, 3):
        for reject in (None, *range(gamma)):
            print(f"Multirow continuous: gamma={gamma}, forced_rejection={reject}", flush=True)
            t.reset()
            seed = t.prefill(prompt)
            session = MultiSpecSession(t, kernel, ReferenceDraft(prompt, outputs, a.vocab, reject), prompt, seed)
            actual = [seed]
            while len(actual) < len(outputs):
                actual.extend(session.advance(len(outputs) - len(actual), gamma).emitted_ids)
            if actual != outputs or any(x['logits_sha256'] != y['logits_sha256'] or
                                        x['state_sha256'] != y['state_sha256']
                                        for x, y in zip(reference, t.records)) or len(reference) != len(t.records):
                raise AssertionError("Continuous multirow differs from serial reference")
            cases.append({'gamma': gamma, 'forced_rejection': reject, 'passed': True,
                          'rounds': [asdict(r) for r in session.traces],
                          'verify': session.verifications,
                          'replay_rows': sum(v['commit_replay_rows'] for v in session.verifications)})
    report = {'passed': True, 'scope': 'reduced random numerical ISA; forced oracle Draft for control coverage',
              'hardware_performance': None, 'commit_backend': 'byte-precise CPU prefix publication; no FPGA speed claim',
              'prompt_ids': prompt, 'reference_ids': outputs, 'cases': cases}
    path = args.output
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f"Passed {len(cases)} continuous scenarios; report={path.resolve()}", flush=True)


if __name__ == '__main__':
    main()
