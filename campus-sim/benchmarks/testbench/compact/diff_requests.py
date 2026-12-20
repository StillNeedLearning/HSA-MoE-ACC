"""Show the request delta for one frozen case without contacting a model."""
import argparse
from difflib import unified_diff
import json
from pathlib import Path

import ablation
import candidates
import carrier_source
import dispatch_grammar
import e7
import e8
import native_screen
import run
import signature_json
import state_role


def request(case, name):
    if name in ("carrier-source", "carrier-cold512"):
        codec = carrier_source.CarrierSource(run.tb.scene(case))
        return codec.packet(case["text"], cold=name == "carrier-cold512")
    if name in candidates.WINDOWS:
        # Only for offline diffs on verified TB-240, never for a live instruction.
        count = None
        if name == 'short512':
            counts = json.loads(Path(__file__).with_name('candidate_checks.json').read_bytes())
            count = counts['short512_prompt_tokens'][int(case['id'].removeprefix('TB-')) - 1]
        return candidates.Candidate(run.tb.scene(case), name).packet(case['text'], prompt_tokens=count)
    if name == 'BB-system':
        codec = state_role.Separate(run.tb.scene(case), 'BB')
        packet = run.prepare(case, 'BB')[1]
        packet['messages'] = codec.messages(case['text'])
        return packet
    for variants, prepare in (
        (run.compact.VARIANTS, run.prepare),
        (ablation.ORDER, ablation.prepare),
        (('E2J',), signature_json.prepare),
        (dispatch_grammar.ORDER, dispatch_grammar.prepare),
        (('V2', 'E7'), e7.prepare),
        (e8.ORDER, e8.prepare),
    ):
        if name in variants:
            return prepare(case, name)[1]
    return native_screen.prepare(case, name)[1]


def lines(packet):
    for message in packet['messages']:
        yield '[' + message['role'] + ']'
        yield from message['content'].splitlines()
    for key in sorted(packet.keys() - {'messages'}):
        yield '[' + key + ']'
        value = packet[key]
        if key == 'grammar':
            yield from value.splitlines()
        else:
            yield from json.dumps(value, ensure_ascii=False, indent=2).splitlines()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before')
    parser.add_argument('after')
    parser.add_argument('case_id', nargs='?', default='TB-129')
    args = parser.parse_args()
    case = next((c for c in run.tb.verify() if c['id'] == args.case_id), None)
    if case is None:
        parser.error('Unknown TB-240 case ID')
    print(case['id'], case['text'])
    try:
        left, right = (list(lines(request(case, v))) for v in (args.before, args.after))
    except ValueError as exc:
        parser.error(f'Unknown variant: {exc}')
    for line in unified_diff(left, right, args.before, args.after, lineterm=''):
        print(line)
