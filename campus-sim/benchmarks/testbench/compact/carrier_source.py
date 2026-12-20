"""Frozen TB-240 carrier-source preset for llama.cpp. No device dispatch."""
import argparse
from collections import Counter

import httpx

from run_native import evaluate, subset, tb
from harness_v2.carrier import CarrierSource as RuntimeCarrier, compact, literal


class CarrierSource(RuntimeCarrier):
    """Keep the benchmark-only logprob and cache options out of the runtime."""
    def packet(self, text, *, cold=False):
        packet = super().packet(text)
        packet.update(logprobs=True, top_logprobs=10)
        if cold:
            packet['cache_prompt'] = False
        return packet


def benchmark(cases, client, cold=False):
    counts = Counter()
    for case in cases:
        codec = CarrierSource(tb.scene(case))
        body = compact(codec.packet(case['text'], cold=cold)).encode()
        response = client.post('/v1/chat/completions', content=body,
                               headers={'Content-Type': 'application/json'})
        response.raise_for_status()
        _, status = evaluate(case, codec, response.json()['choices'])
        counts[status] += 1
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cold', action='store_true', help='carrier-cold512, start server with -ub 512')
    parser.add_argument('--run', action='store_true', help='send TB-240 to localhost:18080')
    args = parser.parse_args()
    cases = subset(True)
    if args.run:
        with httpx.Client(base_url='http://127.0.0.1:18080', trust_env=False, timeout=30) as client:
            totals = benchmark(cases, client, args.cold)
        print('carrier-cold512' if args.cold else 'carrier-source',
              totals['good'] + totals['refused'], '/ 240', dict(totals))
    else:
        print('No requests sent. Use --run with the matching llama.cpp preset.')
