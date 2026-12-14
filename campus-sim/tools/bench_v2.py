"""Single pass over frozen synthetic cases via an offline-only, private llama.cpp process."""
import argparse
import asyncio
import json
import statistics
import time
from contextlib import nullcontext
from unittest.mock import patch
from pathlib import Path
import httpx
import bench_common as bench
import bench_cases as caseset
from harness_v2 import world, validation, inference
from parallel import Rejected

ROOT=bench.ROOT/'benchmarks/harness-v2'


def snapshot(case):
    devices,links=bench.synthetic_devices(case)
    states={p['agent_id']:state for _,p,state in devices}
    return world.Snapshot(links,states,next(iter(states.values()))['cargo'],set(),
                          {k:time.monotonic() for k in links})


class JsonStock(inference.Catalog):
    """Input-only ablation. Keep the registered tools and device text unchanged."""
    @classmethod
    def _context(cls,view,names):
        stable,dynamic=super()._context(view,names)
        _,devices=dynamic.split('\n',1)
        return stable,'库存：'+json.dumps(view.cargo,ensure_ascii=False,separators=(',',':'))+'\n'+devices


def summarize(rows):
    n=len(rows)
    output={'n':n,'correct':sum(row['pass'] for row in rows),
            'unknown_correct':sum(r['pass'] and r['negative'] for r in rows),
            'false_accept':sum(r['negative'] and r['wrong_action'] for r in rows),
            'wrong_actions':sum(r['wrong_action'] for r in rows),
            'raw_correct':sum(r['raw_pass'] for r in rows),
            'blocked_correct':sum(r['raw_pass'] and not r['pass'] for r in rows)}
    for key in ('elapsed_ms','prompt_tokens','recomputed_tokens','completion_tokens','decode_tps'):
        values=sorted(r['metrics'][key] for r in rows if r['metrics'].get(key) is not None)
        if values:
            output[key]=[round(statistics.median(values),2),round(values[(95*len(values)-1)//100],2)]
    return output


def score(case,job,view,decision):
    message=job.get('modelOutput',{}).get('choices',[{}])[0].get('message',{})
    row={'id':case['id'],'negative':not case['expect'],'metrics':job['metrics'],
         'output':message if message.get('tool_calls') else message.get('content'),
         'raw_pass':False,'pass':False,'wrong_action':False}
    try:
        if not decision:
            raise Rejected(job['error'])
        raw=[[t['agent_id'],t['tool'],t['args']] for t in decision.get('tasks',[])]
        row['raw_pass']=caseset.grade(case,raw)
        if 'refusal' not in decision:
            validation.authorize(decision,view)
            row['wrong_action']=not row['raw_pass']
        row['pass']=row['raw_pass']
    except Rejected as exc:
        row['error']=str(exc)
    return row


async def run(args):
    if args.stock_probe and args.split!='dev':
        raise ValueError('Input ablations are restricted to the development set')
    path=ROOT/args.name
    path.mkdir(exist_ok=False)
    cases=caseset.dataset(args.split)
    if args.stock_probe:
        cases=[c for c in cases if c['group']=='物资运输']
    if args.limit:
        cases=cases[::max(1,len(cases)//args.limit)][:args.limit]
    meta=dict(split=args.split,suite=caseset.V2_SHA,flags=bench.FLAGS,
              model=bench.WEIGHTS.name,stock_probe=args.stock_probe,runner=bench.digest(Path(__file__)),
              code={p.name:bench.digest(p) for p in [
                  *(bench.ROOT/'tools/harness_v2').glob('*.py'),Path(bench.__file__),Path(caseset.__file__),
                  *(bench.ROOT/'tools'/f for f in ('device_io.py','model_config.py','operations.py'))]})
    caseset.write(path/'config.json',meta)
    rows=[]
    async with bench.isolated_server(), httpx.AsyncClient(trust_env=False,timeout=180) as client:
        with (path/'results.jsonl').open('w') as stream:
            for i,case in enumerate([json.loads(bench.SUITE.read_text())['cold'],*cases]):
                start=time.perf_counter()
                view=snapshot(case)
                job=dict(engine='lfm3',text=case['text'],metrics={})
                try:
                    with patch.object(inference,'Catalog',JsonStock) if args.stock_probe=='json' else nullcontext():
                        decision=await inference.infer(job,view,client=client)
                except Rejected as exc:
                    if not job['metrics']:
                        raise
                    job['error']=str(exc)
                    decision=None
                if not i:
                    caseset.write(path/'cold.json',job)
                    continue
                # Synthetic snapshots never change, regardless of host inference speed.
                view.observed=dict.fromkeys(view.links,time.monotonic())
                row=score(case,job,view,decision)
                row['decision_ms']=round((time.perf_counter()-start)*1000,2)
                stream.write(json.dumps(row,ensure_ascii=False)+'\n')
                stream.flush()
                rows.append(row)
                if i%10==0 or i==len(cases):
                    print(summarize(rows),flush=True)
    caseset.write(path/'summary.json',summarize(rows))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('name')
    p.add_argument('--split',choices=['dev','test'],default='dev')
    p.add_argument('--limit',type=int)
    p.add_argument('--stock-probe',choices=['compact','json'])
    asyncio.run(run(p.parse_args()))
