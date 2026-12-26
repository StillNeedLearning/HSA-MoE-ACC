"""Count MM shapes from existing LFM3 Visualizer traces, no inference."""
import argparse
from collections import Counter
import json
from pathlib import Path


def profile(path):
    trace = json.loads(path.read_bytes())
    program = trace['static']
    workload = Counter()
    flags = Counter()
    shapes = Counter()
    modes = {}
    for event in trace['dynamic']:
        pc = event['pc']
        ins = program[pc]
        if ins['op'] != 'MM':
            continue
        w0, _, _, _, w4, rs, w6, srs = ins['words']
        fl = w0 >> 24
        wf = ('W8', 'W4I', 'W4F', 'NVFP4')[(fl >> 4) & 3]
        n, kb, k0 = w4 & 65535, w4 >> 16 & 255, w4 >> 24
        m, ab, ors = w6 >> 16 & 255, w6 >> 24, w6 & 65535
        # Physical reduction span, including any masked/padded inputs.
        k = kb * 128
        fmt = f'0x{fl:02x}'
        key = f"{ins['kind']} {wf} {fmt} {m}x{n}x{k}"
        shapes[key] += 1
        flags[fmt] += 1
        if key not in modes:
            modes[key] = dict(pc=pc, layer=ins['layer'], ab=ab, k0=k0, rs_bytes=rs,
                              srs_bytes=srs, ors_words=ors, read=event['read'],
                              write=event['write'])
        workload['padded_mac'] += m*n*k
        for op in ('read', 'write'):
            for space, _, length in event[op]:
                workload[f'{space}_{op}_B'] += length
    assert len(program) == trace['stats']['size']
    assert sum(flags.values()) == trace['stats']['issued']['MM']
    return dict(total_static=len(program), total_dynamic=len(trace['dynamic']),
                static_mm=sum(op['op'] == 'MM' for op in program),
                dynamic_mm=sum(flags.values()), historical_match=trace['evidence'],
                flags=flags, logical=workload, shapes_M_N_K=shapes, examples=modes)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('data', type=Path)
    ap.add_argument('--json', type=Path, help='optional per-mode breakdown with example addresses')
    args = ap.parse_args()
    report = {}
    for name in ('p0-reduced', 'p15-reduced', 'p16-reduced', 'p16-fp4'):
        data = profile(args.data / (name + '.json'))
        print(name, {k: v for k, v in data.items() if k not in ('shapes_M_N_K', 'examples')})
        report[name] = data
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')


if __name__ == '__main__':
    main()
