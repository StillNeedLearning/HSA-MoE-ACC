"""E5 and E6, isolated native calls. Same TB-240 scorer, no vehicle or scheduler."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

import native_screen as ns
import run
from run import bench, tb, SUITE, Rejected

STUDY = ('V2','E5-0', *ns.SINGLES, *ns.UNIFIED)


def evaluate(case, codec, choices):
    choice, = choices
    try:
        decision = codec.decode(choice)
    except (Rejected, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        decision = None
    return decision, tb.grade(case, decision)


def passed(rows):
    n = Counter(r['status'] for r in rows)
    return (len(rows) == len(ns.SCREEN) and n['good']+n['refused'] >= 12
            and n['admitted'] <= 6 and n['parse'] <= 4)


def subset(full):
    if tb.digest(json.loads((tb.ROOT/'freeze.json').read_text())) != SUITE:
        raise ValueError('冻结清单已变化')
    cases = tb.verify()
    return cases if full else [cases[i-1] for i in ns.SCREEN]


def validate(args, cases):
    old = json.loads((tb.ROOT/'omni2b-20261215/settings.json').read_text())
    bench.SERVER = args.runtime/'llama-b12977/llama-server'
    bench.WEIGHTS = args.runtime/bench.WEIGHTS.name
    scripts = [Path(m.__file__) for m in (ns, ns.ablation, ns.ablation.native, run, run.compact, tb, bench)]
    hashes = {p.name:bench.digest(p) for p in [*scripts,Path(__file__)]}
    if hashes['native.py'] != old['sha256']['native.py']:
        raise ValueError('原生调用实现已变更')
    meta = dict(suite=SUITE, ids=[c['id'] for c in cases], flags=bench.FLAGS,
                server=old['server'], weights=old['weights'], scripts=hashes,
                order=list(args.variants), warmup=False, full=args.full)
    if not args.replay:
        if (meta['flags'] != old['flags'] or bench.digest(bench.SERVER) != old['server']
                or bench.digest(bench.WEIGHTS) != old['weights']):
            raise ValueError('模型、服务程序或参数和 V2 归档不一致')
    file = args.out/'settings.json'
    if file.exists() or args.replay:
        if json.loads(file.read_text()) != meta:
            raise ValueError('配置已变化，请使用独立目录')
    else:
        args.out.mkdir(exist_ok=True, parents=True)
        if any(args.out.glob('*.jsonl')):
            raise ValueError('现有答卷没有配置文件')
        file.write_text(json.dumps(meta, indent=2)+'\n')


async def main(args):
    cases = subset(args.full)
    for name in args.variants:
        ns.prepare(cases[0],name)
    validate(args,cases)
    with patch.object(run,'prepare',ns.prepare), patch.object(run,'evaluate',evaluate):
        for name in args.variants:
            path = args.out/f'{name}.jsonl'
            rows = run.replay(path,cases,name)
            if len(rows) < len(cases) and not args.replay:
                print('START',name,len(rows),flush=True)
                await run.run_one(name,path,cases,len(rows))
                rows = run.replay(path,cases,name)
            if len(rows) != len(cases):
                raise ValueError(f'{path} 答卷不完整')
            print('VERIFIED',name,dict(Counter(r['status'] for r in rows)),
                  'full' if args.full else f'screen={passed(rows)}',flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime',type=Path,default=bench.RUNTIME)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--variants',nargs='+',default=STUDY)
    parser.add_argument('--full',action='store_true')
    parser.add_argument('--replay',action='store_true')
    asyncio.run(main(parser.parse_args()))
