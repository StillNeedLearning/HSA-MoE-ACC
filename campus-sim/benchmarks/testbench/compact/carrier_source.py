"""Frozen TB-240 carrier-source preset for llama.cpp. No device dispatch."""
import argparse
from collections import Counter
import json

import httpx

from candidates import Candidate
import protocol as tb
from parallel import Rejected
from harness_v2.carrier import CarrierSource as RuntimeCarrier, compact, literal


SUITE = '99019641425963436142d99a129d11e02ea41a3e60db92313e442316f32b890d'


def verified_cases():
    if tb.digest(json.loads((tb.ROOT / 'freeze.json').read_text())) != SUITE:
        raise ValueError('冻结清单已变化')
    return tb.verify()


def evaluate(case, codec, choices):
    choice, = choices
    try:
        decision = codec.decode(choice)
    except (Rejected, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        decision = None
    return tb.grade(case, decision)


class CarrierSource(RuntimeCarrier):
    """Keep the benchmark-only logprob and cache options out of the runtime."""
    def packet(self, text, *, cold=False):
        packet = super().packet(text)
        packet.update(logprobs=True, top_logprobs=10)
        if cold:
            packet['cache_prompt'] = False
        return packet


def benchmark(cases, client, variant):
    counts = Counter()
    for case in cases:
        view = tb.scene(case)
        if variant == 'B-neutral':
            codec = Candidate(view)
            packet = codec.packet(case['text'])
        else:
            codec = CarrierSource(view)
            packet = codec.packet(case['text'], cold=variant == 'carrier-cold512')
        body = compact(packet).encode()
        response = client.post('/v1/chat/completions', content=body,
                               headers={'Content-Type': 'application/json'})
        response.raise_for_status()
        status = evaluate(case, codec, response.json()['choices'])
        counts[status] += 1
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument('--variant', default='carrier-source',
                          choices=('B-neutral', 'carrier-source', 'carrier-cold512'))
    variants.add_argument('--cold', dest='variant', action='store_const', const='carrier-cold512',
                          help='carrier-cold512, start server with -ub 512')
    parser.add_argument('--run', action='store_true', help='send TB-240 to localhost:18080')
    args = parser.parse_args()
    cases = verified_cases()
    if args.run:
        with httpx.Client(base_url='http://127.0.0.1:18080', trust_env=False, timeout=30) as client:
            totals = benchmark(cases, client, args.variant)
        print(args.variant,
              totals['good'] + totals['refused'], '/ 240', dict(totals))
    else:
        print('No requests sent. Use --run with the matching llama.cpp preset.')
