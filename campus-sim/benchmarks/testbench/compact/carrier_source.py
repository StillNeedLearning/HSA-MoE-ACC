"""Frozen TB-240 carrier-source preset for llama.cpp. No device dispatch."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

import httpx

from candidates import Candidate, compact
from dispatch_grammar import CLOSE, END, UNKNOWN, literal
from parallel import require
from run_native import evaluate, subset, tb

PRESET = Path(__file__).with_name('carrier-source.gbnf').read_text(encoding='ascii')
# The token-ID preset is specific to these tools, field orders and enumerations.
CATALOG = 'bc77b479d05f8286ab5efeb2b68cf84547f27c8733039869067b729d660fa743'


def terminal_patterns(schemas, devices):
    """Mirror complete calls and A1 exits. Only the last call may abort."""
    def one_of(values):
        return '(?:' + '|'.join(map(re.escape, values)) + ')'

    calls, exits = [], []
    for name, schema in schemas.items():
        if name == 'UNKNOWN':
            continue
        prefix = re.escape(f'<tool_call>\n<function={name}>\n')
        for key, field in schema['properties'].items():
            prefix += re.escape(f'<parameter={key}>\n')
            if key == 'sites':
                point = one_of(map(literal, field['items']['enum']))
                head = r'\[(?:' + point + ', ){0,' + str(field['maxItems'] - 1) + '}'
                abort, value = head + r'"UNKNOWN"\]', head + point + r'\]'
            else:
                options = list(field['enum'])
                if name == 'deliver' and key == 'source':
                    options.extend(devices)
                abort, value = 'UNKNOWN', one_of(options)
            exits.append(prefix + abort + re.escape(END + CLOSE))
            prefix += value + re.escape(END)
        calls.append(prefix + re.escape(CLOSE))
    return re.compile('|'.join(calls)), re.compile('|'.join(exits))


class CarrierSource(Candidate):
    def __init__(self, view):
        super().__init__(view, 'B-work')
        require(tb.digest(self.schemas) == CATALOG, '目录变化，需重新生成预置语法')
        self.call, self.abort = terminal_patterns(self.schemas, self.devices)

    def grammar(self):
        return PRESET

    def packet(self, text, *, cold=False):
        packet = super().packet(text)
        packet.update(logprobs=True, top_logprobs=10)
        if cold:
            packet['cache_prompt'] = False
        return packet

    def parse_call(self, raw):
        fn = super().parse_call(raw)
        if fn['name'] == 'deliver':
            args = json.loads(fn['arguments'])
            if args['source'] in self.devices:
                require(args.pop('source') == args['agent_id'], '载货设备与派单设备不同')
                return dict(name='unload', arguments=literal(args))
        return fn

    def decode(self, choice):
        msg = choice['message']
        raw = msg.get('content')
        require(choice.get('finish_reason') == 'stop' and msg.get('role') == 'assistant'
                and isinstance(raw, str) and 0 < len(raw) <= 16384
                and not any(msg.get(k) for k in ('reasoning', 'reasoning_content',
                                                 'tool_calls', 'function_call', 'refusal')),
                '回复缺失、截断或混杂')
        if raw in ('UNKNOWN', UNKNOWN):
            return tb.plan([])
        parts = raw.split('\n\n')
        require(len(parts) <= 8 and all(self.call.fullmatch(p) for p in parts[:-1]),
                '调用过多或前序调用不完整')
        if self.abort.fullmatch(parts[-1]):
            return tb.plan([])
        require(self.call.fullmatch(parts[-1]), '末次调用不完整')
        return super().decode(choice)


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
