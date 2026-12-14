"""Paired local and DeepSeek test. No fleet, control endpoint or device handles."""
import argparse
import asyncio
from contextlib import nullcontext
import getpass
import hashlib
import json
import time
from pathlib import Path

import httpx
import bench_cases as data
import bench_common as bench
import bench_v2 as runner
import model_config
from harness_v2 import inference
from parallel import Rejected


def probes():
    d,r='drone-01','rover-01'
    def route(uid,name,*sites):
        return [uid,name,{'sites':list(sites)}]
    tests=[
        ('小车回自己的车位',[route(r,'navigate','BASE')]),
        ('让无人机去码头，再回基地',[route(d,'navigate','DOCK','BASE')]),
        ('小车去医疗站，同时无人机巡检通信塔',[route(r,'navigate','MEDBAY'),route(d,'inspect','TOWER')]),
        ('只预览小车去码头的路线，不要执行。',[route(r,'plan_route','DOCK')]),
        ('小车从当前位置去码头，再去C区，最后去码头。',[route(r,'navigate','DOCK','ZONE_C','DOCK')]),
        ('无人机巡检通信塔，再去充电。',[route(d,'inspect','TOWER'),[d,'recharge',{}]]),
        ('小车先取码头的MED8，在A区卸货，再回车位。',[
            [r,'pickup',{'cargo_id':'MED8','source':'DOCK'}],
            [r,'unload',{'cargo_id':'MED8','destination':'ZONE_A'}],route(r,'navigate','BASE')]),
        ('小车先充电，充完再去B区。',[[r,'recharge',{}],route(r,'navigate','ZONE_B')]),
    ]
    base=data.dataset('dev')[0]
    return [dict(base,id=f'probe-{i:02}',text=text,expect=plan,alternatives=[],group='补测',
                 battery=base['battery'] if i!=8 else [90,6]) for i,(text,plan) in enumerate(tests,1)]


async def measure(client,case,engine,key):
    view=runner.snapshot(case)
    job=dict(engine=engine,text=case['text'],metrics={})
    packet=inference.request(view,case['text'],engine=='lfm3')
    messages=packet['messages']
    digest=hashlib.sha256(json.dumps(messages,ensure_ascii=False).encode()).hexdigest()
    try:
        decision=await inference.infer(job,view,key,client)
    except Rejected as exc:
        if not job['metrics']:
            raise
        job['error']=str(exc)
        decision=None
    # The fixtures are immutable. Time spent in the model does not age a synthetic device.
    view.observed=dict.fromkeys(view.links,time.monotonic())
    row=runner.score(case,job,view,decision)
    row.update(message_sha256=digest,request_sha256=hashlib.sha256(json.dumps(packet,ensure_ascii=False).encode()).hexdigest(),
               group=case['group'],text=case['text'],expect=case['expect'],
               alternatives=case.get('alternatives',[]),parsed=decision is not None,
               finish=job['modelOutput']['choices'][0]['finish_reason'])
    return row


async def main(engine,name):
    local=engine=='lfm3'
    if not local and model_config.ENDPOINT!='https://api.deepseek.com/chat/completions':
        raise ValueError('Only the official DeepSeek endpoint is supported')
    root=runner.ROOT/name/engine
    cases=data.dataset('test')+probes()
    key=None if local else getpass.getpass('DeepSeek: ').strip()
    if not local and not key:
        raise ValueError('Missing API key')
    root.mkdir(parents=True,exist_ok=True)
    if any(f.name!='config.json' for f in root.iterdir()):
        raise FileExistsError('Choose a new run name')
    data.write(root/'config.json',dict(suite=data.V2_SHA,model=model_config.LOCAL_MODEL if local else model_config.MODEL,
            grammar=False,protocol='tools' if local else 'text',
            flags=bench.FLAGS if local else None,weights=bench.WEIGHTS.name if local else None,
            code={f.name:bench.digest(f) for f in [Path(__file__),Path(runner.__file__),Path(bench.__file__),
                Path(data.__file__),*(bench.ROOT/'tools/harness_v2').glob('*.py')]}))
    results=[]
    async with (bench.isolated_server() if local else nullcontext()), httpx.AsyncClient(
            trust_env=False,follow_redirects=False,timeout=150 if local else 45) as client:
        if local:
            cold=dict(json.loads(bench.SUITE.read_text())['cold'],group='warmup',expect=[])
            data.write(root/'cold.json',await measure(client,cold,engine,key))
        with (root/'results.jsonl').open('x') as fh:
            for case in cases:
                row=await measure(client,case,engine,key)
                fh.write(json.dumps(row,ensure_ascii=False)+'\n')
                fh.flush()
                results.append(row)
                print(case['id'],row['raw_pass'],row['metrics']['elapsed_ms'],flush=True)
    summary={k:runner.summarize(v) for k,v in [('test',results[:50]),('probes',results[50:])]}
    data.write(root/'summary.json',summary)
    print(summary)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine',choices=['lfm3','deepseek'])
    parser.add_argument('name')
    args=parser.parse_args()
    asyncio.run(main(args.engine,args.name))
