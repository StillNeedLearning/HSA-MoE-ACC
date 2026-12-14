"""Shared, device-free evaluation utilities. No discovery or execution handles."""
import json
import time
import io
from contextlib import redirect_stdout
import httpx

import bench_lfm3 as bench
import agent
from parallel import Rejected

from bench_cases import ROOT, OUT, SUITE, V2_SHA, now, write, dataset, grade


async def measure(client,case,*,profile=None,key=None):
    # Capture only synthetic request/response bodies, never headers, auth or local state.
    row = dict(case=case,actual=None,started=now())
    async def capture(response):
        await response.aread()
        row['http'] = response.status_code
        if response.status_code==200:
            row['request'] = json.loads(response.request.content)
            r = response.json()
            row['response'] = {k:r[k] for k in ('model','choices','usage','timings') if k in r}
    client.event_hooks['response'] = [capture]
    start = time.perf_counter()
    body,links = bench.inputs(case)
    stage = 'parse'
    try:
        with redirect_stdout(io.StringIO()):
            name,params = await agent.decide(client,key,body,local=key is None,profile=profile)
        row['decision'] = name
        stage = 'validate'
        row['actual'] = bench.resolve(links,body,case['text'],name,params)
    except (Rejected,ValueError,KeyError,TypeError,IndexError,httpx.HTTPError) as exc:
        if 'response' not in row:
            row.update(error_stage='transport',error='HTTP '+str(row.get('http','unavailable')))
        else:
            row.update(error_stage=stage,error=str(exc)[:250] if isinstance(exc,(Rejected,ValueError)) else type(exc).__name__)
    row['elapsed_ms'] = round(1000*(time.perf_counter()-start),2)
    row['passed'] = grade(case,row['actual'])
    data=row.get('response',{})
    t,u = data.get('timings',{}),data.get('usage',{})
    row.update(prompt_tokens=u.get('prompt_tokens'),cached_tokens=u.get('prompt_tokens_details',{}).get('cached_tokens',u.get('prompt_cache_hit_tokens')),
               prefill_tokens=t.get('prompt_n'),output_tokens=u.get('completion_tokens'),
               prefill_ms=t.get('prompt_ms'),decode_ms=t.get('predicted_ms'))
    return row
