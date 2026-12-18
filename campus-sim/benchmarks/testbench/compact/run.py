"""Matched GBNF comparisons on the frozen TB-240. No scheduler or vehicle."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
import sys
import time

import httpx

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]/'tools'), str(HERE.parent)]
import bench_common as bench
import model_config as config
import protocol as tb
from device_io import no_duplicates
from harness_v2 import compact
from parallel import Rejected

SUITE = '99019641425963436142d99a129d11e02ea41a3e60db92313e442316f32b890d'


def prepare(case, variant):
    codec = compact.Compact(tb.scene(case), variant)
    packet = dict(model=config.LOCAL_MODEL, messages=codec.messages(case['text']),
                  grammar=codec.grammar(), temperature=0, max_tokens=256, stream=False)
    return codec, packet


def evaluate(case, codec, choices):
    choice, = choices
    msg = choice['message']
    try:
        if choice['finish_reason'] != 'stop' or msg.get('tool_calls') or msg.get('reasoning_content'):
            raise Rejected('未正常结束或输出夹杂其他内容')
        decision = codec.decode(msg.get('content'))
    except Rejected:
        decision = None
    return decision, tb.grade(case, decision)


def replay(path, cases, variant):
    rows = []
    if path.exists():
        for i,line in enumerate(path.read_text().splitlines()):
            c = cases[i]
            codec, packet = prepare(c, variant)
            row = json.loads(line, object_pairs_hook=no_duplicates)
            if (row['id'] != c['id'] or row['suite'] != SUITE or row['variant'] != variant
                    or row['model'] != packet['model'] or row['request_sha'] != tb.digest(packet)
                    or evaluate(c, codec, row['choices']) != (row['decision'], row['status'])):
                raise ValueError(f"{path.name} {c['id']} 输入、答卷或分数已变化")
            rows.append(row)
    return rows


async def run_one(variant, path, cases, start):
    async with bench.isolated_server(), httpx.AsyncClient(timeout=180, trust_env=False) as http:
        with path.open('a', encoding='utf-8') as stream:
            for i, c in enumerate(cases[start:], start+1):
                codec, packet = prepare(c, variant)
                begin = time.perf_counter()
                response = await http.post(config.LOCAL_URL+'/chat/completions', json=packet)
                response.raise_for_status()
                result = response.json(object_pairs_hook=no_duplicates)
                elapsed = round(1000*(time.perf_counter()-begin))
                if result['model'] != packet['model']:
                    raise ValueError('模型别名不符')
                usage, tm = result['usage'], result['timings']
                metrics = dict(prompt_tokens=usage['prompt_tokens'], completion_tokens=usage['completion_tokens'],
                               elapsed_ms=elapsed, recomputed_tokens=tm['prompt_n'],
                               decode_tps=tm.get('predicted_per_second'))
                choices = result['choices']
                decision, status = evaluate(c, codec, choices)
                row = dict(id=c['id'], suite=SUITE, variant=variant, model=result['model'],
                           request_sha=tb.digest(packet), metrics=metrics, choices=choices,
                           decision=decision, status=status)
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n')
                stream.flush()
                if i == 1 or i%10 == 0:
                    print(variant, i, metrics, flush=True)


async def main(args):
    if tb.digest(json.loads((tb.ROOT/'freeze.json').read_text())) != SUITE:
        raise ValueError('冻结清单已变化')
    cases = tb.verify()
    if not args.replay:
        old = json.loads((tb.ROOT/'omni2b-20261215/settings.json').read_text())
        bench.SERVER = args.runtime/'llama-b12977/llama-server'
        bench.WEIGHTS = args.runtime/bench.WEIGHTS.name
        meta = dict(suite=SUITE, flags=bench.FLAGS, server=bench.digest(bench.SERVER),
                    weights=bench.digest(bench.WEIGHTS), compact=bench.digest(Path(compact.__file__)),
                    runner=bench.digest(Path(__file__)), order=list(compact.VARIANTS), warmup=False)
        if any(meta[k] != old[k] for k in ('flags','server','weights')):
            raise ValueError('模型、服务程序或参数和 V2 归档不一致')
        args.out.mkdir(exist_ok=True, parents=True)
        config_file = args.out/'settings.json'
        if config_file.exists():
            if json.loads(config_file.read_text()) != meta:
                raise ValueError('运行配置已变化，请指定新目录')
        else:
            config_file.write_text(json.dumps(meta, indent=2)+'\n')
    for variant in compact.VARIANTS:
        path = args.out/f'{variant}.jsonl'
        rows = replay(path, cases, variant)
        if len(rows) < len(cases):
            if args.replay:
                raise ValueError(f'{path} 答卷不完整')
            print('START', variant, len(rows), flush=True)
            await run_one(variant, path, cases, len(rows))
            rows = replay(path, cases, variant)
        if len(rows) != len(cases):
            raise ValueError('答卷数量不完整')
        print('VERIFIED', variant, dict(Counter(r['status'] for r in rows)), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, default=bench.RUNTIME)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--replay', action='store_true')
    asyncio.run(main(parser.parse_args()))
