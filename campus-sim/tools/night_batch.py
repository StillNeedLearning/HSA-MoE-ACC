"""Run an isolated CPU inference batch, saving each decision atomically."""
import asyncio
import json
import os
import random
import time
from pathlib import Path
import httpx
from night_data import ROOT, OUT, V2_SHA, bench, agent, dataset, measure, now, write
from dispatch_profiles import PROFILES

BASE_FLAGS=bench.FLAGS.copy()
WEIGHTS={
 'lfm3': (bench.WEIGHTS,agent.LOCAL_MODEL,'9f8d30e9d4fd7a9349d586e077988229b3ca0a0e4ad730897563d1eccc9893e2'),
 'qwen06':(ROOT/'.runtime/comparisons/Qwen3-0.6B-Q8_0.gguf','qwen3-0.6b','9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031'),
 'qwen17':(ROOT/'.runtime/comparisons/Qwen3-1.7B-Q4_K_M.gguf','qwen3-1.7b','b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897')}
POWER=Path('/sys/class/power_supply')
COLD=json.loads(bench.SUITE.read_text())['cold']
DEFAULT=(4,4,512)


def powered():
    mains=POWER/'ADP1/online'
    if mains.is_file():
        return mains.read_text().strip()=='1'
    return not any(p.read_text().strip()=='Discharging' for p in POWER.glob('BAT*/status'))


def test_subset(phase):
    if phase in ('legacy','test','dev'):
        return dataset(phase)
    if phase!='screen':
        raise ValueError(phase)
    groups={}
    for case in dataset('dev'):
        groups.setdefault(case['group'],[]).append(case)
    rng=random.Random(20261212)
    subsets=[rng.sample(cases,4) for cases in groups.values()]
    return [c for row in zip(*subsets,strict=True) for c in row]


def flags(cpu):
    t,b,u=cpu
    args=BASE_FLAGS.copy()
    for k,v in (('-t',t),('-tb',b),('-ub',u)):
        args[args.index(k)+1]=str(v)
    return args


def child_memory():
    # The benchmark has only one worker process, its own private llama-server.
    task=Path('/proc/self/task')/str(os.getpid())/'children'
    if task.exists():
        for pid in task.read_text().split():
            try:
                lines=(Path('/proc')/pid/'status').read_text().splitlines()
                if lines and 'llama-server' in lines[0]:
                    return int(next(s for s in lines if s.startswith('VmRSS:')).split()[1])
            except (OSError,StopIteration):
                continue


def rows_in(folder):
    return [json.loads(f.read_text()) for f in sorted(folder.glob('*.json'))
            if f.name.startswith(('dev-','test-','item-'))]


def sources():
    files=['tools/'+x+'.py' for x in ('agent','bench_lfm3','night_batch','night_data','dispatch_profiles',
           'operations','skill_dispatch','mcp_contract','rover_contract','layout','parallel')]
    files+=['maps/campus_small/map.json','benchmarks/dispatch-v1.json','benchmarks/dispatch-v2.json']
    return {p:bench.digest(ROOT/p) for p in files}


async def run_batch(name,profile='baseline',phase='dev',*,cpu=DEFAULT,model='lfm3',until,soak=False):
    if profile not in PROFILES or (model=='lfm3')==(profile=='qwen'):
        raise ValueError((model,profile))
    if phase=='test' and not (OUT/'frozen.json').exists():
        raise ValueError('Final selection not frozen')
    cases=test_subset(phase)
    folder=OUT/name
    folder.mkdir(parents=True,exist_ok=True)
    done=folder/'done.json'
    if done.exists():
        return
    path,alias,digest=WEIGHTS[model]
    if bench.digest(path)!=digest:
        raise RuntimeError('Weight digest mismatch')
    meta=dict(phase=phase,profile=profile,model=model,alias=alias,sha256=digest,flags=flags(cpu),
              suite=V2_SHA,cases=[c['id'] for c in cases],soak=soak)
    if (folder/'meta.json').exists() and json.loads((folder/'meta.json').read_text())!=meta:
        raise ValueError('Refusing to mix batch configurations')
    write(folder/'meta.json',meta)
    session=str(time.time_ns())
    print(now(),name,model,profile,cpu,flush=True)
    rng=random.Random(43)
    failures=0
    def task_list():
        if not soak:
            for i,c in enumerate(cases):
                yield i,c
            return
        for i in range(1000):
            shuffled=list(cases)
            rng.shuffle(shuffled)
            for j,c in enumerate(shuffled):
                yield len(cases)*i+j,c
    def progress(i):
        return dict(batch=name,profile=profile,model=model,phase=phase,updated=now(),rows=i,session=session,
                    target=len(cases) if not soak else None)
    old=(bench.WEIGHTS,agent.LOCAL_MODEL,bench.FLAGS)
    bench.WEIGHTS,agent.LOCAL_MODEL,bench.FLAGS=path,alias,meta['flags']
    try:
        if not powered():
            raise InterruptedError('On battery')
        write(OUT/'status.json',dict(progress(len(rows_in(folder))),state='loading'))
        async with bench.isolated_server(), httpx.AsyncClient(trust_env=False,timeout=160.) as client:
            async def record(c,dest):
                row=await measure(client,c,profile=profile)
                row.update(server_rss_kib=child_memory(),session=session)
                write(dest,row)
                return row
            cold=await record(COLD,folder/('cold-'+session+'.json'))
            if cold.get('error_stage')=='transport':
                raise RuntimeError('Cold request '+cold['error'])
            for i,case in task_list():
                dest=folder/f'item-{i:06d}.json'
                if dest.exists():
                    continue
                if time.time()>=until:
                    if soak:
                        break
                    raise TimeoutError('Time boundary')
                if not powered():
                    raise InterruptedError('Power supply disconnected')
                row=await record(case,dest)
                failures=failures+1 if row.get('error_stage')=='transport' else 0
                write(OUT/'status.json',dict(progress(i+1),state='running',rss_kib=row['server_rss_kib']))
                if failures>=2:
                    raise RuntimeError('Repeated transport failure')
                if (i+1)%20==0:
                    print(now(),name,i+1,flush=True)
    finally:
        bench.WEIGHTS,agent.LOCAL_MODEL,bench.FLAGS=old
    count=len(list(folder.glob('item-*.json')))
    if not soak and count!=len(cases):
        raise RuntimeError('Incomplete batch')
    write(done,dict(progress(count),state='done'))
    print(now(),name,'complete',count,flush=True)
