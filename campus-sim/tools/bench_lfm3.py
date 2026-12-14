"""Measure real local dispatch decisions without starting MCP workers or moving devices."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import time

import httpx

import agent
import model_config
from bench_common import (ROOT, SUITE, RUNTIME, FLAGS, WEIGHTS, SERVER, canonical, digest,
                          score, synthetic_devices, isolated_server as private_server)
from operations import validate
from parallel import Rejected

def inputs(case):
    devices,links=synthetic_devices(case)
    return agent.build_request(case['text'],devices),links


def resolve(links,body,text,name,params):
    if name=='UNKNOWN':
        return []
    calls = agent.resolve(links,name,params,text)
    result = []
    for call in calls:
        uid,tool,args = (call[k] for k in ('agent_id','tool','args'))
        if tool!='plan_route':
            validate(links[uid][2],body.states[uid],tool,args)
        result.append([uid,tool,args])
    return result


def check_suite(suite):
    ids = set()
    for case in [suite['cold'],*suite['cases']]:
        if case['id'] in ids or not case['text'].strip() or not all(0<=v<=100 for v in case['battery']):
            raise ValueError(case['id'])
        ids.add(case['id'])
        body,links = inputs(case)
        if case is suite['cold']:
            continue
        expected = case['expect']
        if len(expected)!=len({row[0] for row in expected}):
            raise ValueError(case['id'])
        for uid,action,args in expected:
            validate(links[uid][2],body.states[uid],action,args)


@asynccontextmanager
async def isolated_server():
    previous=agent.LOCAL_URL
    async with private_server(weights=WEIGHTS,alias=agent.LOCAL_MODEL,flags=FLAGS):
        agent.LOCAL_URL=model_config.LOCAL_URL
        try:
            yield
        finally:
            agent.LOCAL_URL=previous


async def measure(client,case):
    row = dict(case=case,actual=None)
    async def capture(response):
        await response.aread()
        response.raise_for_status()
        row['request'] = json.loads(response.request.content)
        row['response'] = response.json()
    client.event_hooks['response'] = [capture]
    start = time.perf_counter()
    body,links = inputs(case)
    stage = 'parse'
    try:
        name,params = await agent.decide(client,None,body,local=True)
        row['decision'] = name
        stage = 'validate'
        row['actual'] = resolve(links,body,case['text'],name,params)
    except (Rejected,ValueError) as exc:
        if 'response' not in row:
            raise
        row.update(error=str(exc),error_stage=stage)
    row['elapsed_ms'] = round(1000*(time.perf_counter()-start),2)
    if 'expect' in case:
        row['passed'] = score(case['expect'],row['actual'])
    data = row['response']
    t = data['timings']
    u = data['usage']
    row.update(prompt_tokens=u['prompt_tokens'],cached_tokens=u['prompt_tokens_details']['cached_tokens'],
               prefill_tokens=t['prompt_n'],output_tokens=u['completion_tokens'],
               prefill_ms=t['prompt_ms'],decode_ms=t['predicted_ms'])
    print(case['id'],case['text'],row.get('passed','cold'),row['prefill_tokens'],row['elapsed_ms'],
          row.get('error',row['actual']),flush=True)
    return row


async def run(suite,out):
    meta = dict(started=datetime.now(timezone.utc).isoformat(),model=agent.LOCAL_MODEL,
                weights=WEIGHTS.name,sha256=digest(WEIGHTS),server=SERVER.parent.name,flags=FLAGS,
                python=platform.python_version(),suite=digest(SUITE),
                source={name:digest(ROOT/'tools'/name) for name in
                        ('bench_lfm3.py','agent.py','skill_dispatch.py','operations.py',
                         'mcp_contract.py','rover_contract.py','parallel.py')})
    out.mkdir(parents=True,exist_ok=False)
    print(out)
    (out/'meta.json').write_text(json.dumps(meta,indent=2)+'\n')
    async with isolated_server(), httpx.AsyncClient(trust_env=False,timeout=160.) as client:
        with (out/'decisions.jsonl').open('x',encoding='utf-8') as stream:
            for case in [suite['cold'],*suite['cases']]:
                row = await measure(client,case)
                stream.write(agent.compact(row)+'\n')
                stream.flush()
    print('Complete',out)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check',action='store_true',help='validate cases without inference')
    mode.add_argument('--report',type=Path,metavar='DIR',help='rebuild a saved report without inference')
    args = parser.parse_args()
    spec = json.loads(SUITE.read_text())
    if not args.report:
        check_suite(spec)
    print(len(spec['cases']),'scored tasks and 1 unscored cold request')
    if not args.check:
        from bench_report import render
        folder = args.report or ROOT/'benchmarks/runs'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        if not args.report:
            asyncio.run(run(spec,folder))
        stats = render(folder,spec)
        print(f"Correct {stats['correct']}/{stats['total']} | Median {stats['median']['elapsed_ms']/1000:.2f}s")
        print(folder/'report.md')
