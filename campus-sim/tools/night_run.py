"""Bounded overnight experiment. Local-only, resumable and single-instance."""
import asyncio
from datetime import datetime, timezone
import fcntl
import json
import os
import signal
from statistics import median
import time

import night_batch as b
from night_data import OUT, now, write
from dispatch_profiles import PROFILES

END=datetime.fromisoformat('2026-12-13T06:35:00+00:00').timestamp()
# Keep the final hour for two LFM3 test passes, two Qwen controls and verification.
FREEZE=END-4200
DEV_END=FREEZE-3600
SCREEN_END=DEV_END-7200
CPU=[(2,4,512),(4,6,512),(6,6,512),(4,4,128),(4,4,256),(4,4,1024)]
NAMES=[p for p in PROFILES if p not in ('baseline','qwen')]
LEGACY='legacy-baseline'


def summary(name):
    folder=OUT/name
    if not (folder/'done.json').exists():
        return None
    rows=b.rows_in(folder)
    if not rows or any(r.get('error_stage')=='transport' for r in rows):
        return None
    return dict(n=len(rows),correct=sum(r['passed'] for r in rows),
                wrong_actions=sum(bool(r['actual']) and not r['passed'] for r in rows),
                false_accept=sum(bool(r['actual']) and not r['case']['expect'] for r in rows),
                median_ms=median(r['elapsed_ms'] for r in rows))


def ranks(s):
    return (-s['correct'],s['false_accept'],s['wrong_actions'],s['median_ms'])


def at_least(candidate,base):
    return bool(candidate and base and candidate['n']==base['n']
                and candidate['correct']>=base['correct']
                and candidate['false_accept']<=base['false_accept']
                and candidate['wrong_actions']<=base['wrong_actions'])


def select():
    base=summary('dev-baseline')
    base18=summary(LEGACY)
    winner='baseline'
    best=base
    for p in NAMES:
        scored=summary('dev-'+p)
        old=summary('legacy-'+p)
        if not (at_least(scored,base) and at_least(old,base18)):
            continue
        keep={r['case']['id'] for r in b.rows_in(OUT/LEGACY) if r['passed']}
        if not keep.issubset(r['case']['id'] for r in b.rows_in(OUT/('legacy-'+p)) if r['passed']):
            continue
        if ranks(scored)<ranks(best):
            winner,best=p,scored
    return winner


def report():
    # Reports are independent of inference: a reporting error must not lose samples.
    try:
        import night_report
        night_report.render()
    except Exception as exc:
        print(now(),'report error',type(exc).__name__,str(exc)[:150],flush=True)


async def batch(name,*args,until,**kw):
    folder=OUT/name
    if (folder/'done.json').exists() or (folder/'failed.json').exists():
        return
    while time.time()<until-60:
        if (OUT/'STOP').exists():
            raise SystemExit('Stopped by request')
        if not b.powered():
            write(OUT/'status.json',dict(state='paused-power',updated=now(),batch=name))
            await asyncio.sleep(45)
            continue
        try:
            async with asyncio.timeout(until-time.time()+1):
                await b.run_batch(name,*args,until=until-12,**kw)
            report()
            return
        except InterruptedError:
            continue
        except Exception as exc:
            folder.mkdir(parents=True,exist_ok=True)
            info=dict(error=type(exc).__name__,detail=str(exc)[:250],updated=now())
            print(now(),name,info,flush=True)
            write(folder/'failed.json',info)
            report()
            return


async def work():
    if time.time()>=END:
        report()
        return
    manifest=OUT/'experiment.json'
    fingerprints=b.sources()
    if manifest.exists():
        if json.loads(manifest.read_text())['sources']!=fingerprints:
            raise RuntimeError('Source changed: refusing to mix runs')
    else:
        write(manifest,dict(started=now(),end_utc=datetime.fromtimestamp(END,timezone.utc).isoformat(),
             sources=fingerprints,profiles=PROFILES,cpu=CPU,weights={k:[p.name,d] for k,(p,_,d) in b.WEIGHTS.items()},
             screen=[c['id'] for c in b.test_subset('screen')]))
    freeze=OUT/'frozen.json'
    if not freeze.exists():
        await batch('dev-baseline',until=DEV_END)
        await batch(LEGACY,'baseline','legacy',until=DEV_END)
        await batch('screen-baseline','baseline','screen',until=DEV_END)
        for model in ('qwen06','qwen17'):
            await batch('dev-'+model,'qwen',model=model,until=DEV_END)
        for p in NAMES:
            await batch('screen-'+p,p,'screen',until=SCREEN_END)
        ranked=sorted((ranks(s),p) for p in NAMES if (s:=summary('screen-'+p)))
        for _,p in ranked[:5]:
            await batch('dev-'+p,p,until=DEV_END)
            await batch('legacy-'+p,p,'legacy',until=DEV_END)
        selected=select()
        await batch('cpu-reference',selected,'screen',until=DEV_END)
        for cpu in CPU:
            await batch('cpu-'+'-'.join(map(str,cpu)),selected,'screen',cpu=cpu,until=DEV_END)
        # CPU changes are measured separately and never confound the test comparison.
        if time.time()<FREEZE-240:
            await batch('soak',selected,until=FREEZE,soak=True)
        write(freeze,dict(profile=selected,time=now(),baseline=summary('dev-baseline'),
                          dev=summary('dev-'+selected),legacy=summary('legacy-'+selected)))
        report()
    selected=json.loads(freeze.read_text())['profile']
    for p in dict.fromkeys(('baseline',selected)):
        await batch('test-'+p,p,'test',until=END-150)
    for model in ('qwen06','qwen17'):
        await batch('test-'+model,'qwen','test',model=model,until=END-150)
    result=summary('test-'+selected)
    base=summary('test-baseline')
    passed=bool(at_least(result,base) and summary('dev-baseline') and summary(LEGACY))
    state='complete' if base and result else 'partial'
    write(OUT/'conclusion.json',dict(state=state,time=now(),profile=selected,accepted=passed,
          baseline=base,candidate=result,recommendation=selected if passed else 'baseline'))
    # With test results sealed, verify the recommended profile in a fresh process.
    # Only shuffled development examples are repeated in the remaining window.
    report()
    if time.time()<END-420:
        await batch('restart-check',selected if passed else 'baseline',until=END-240,soak=True)
    write(OUT/'status.json',dict(state=state,updated=now()))
    report()


async def main():
    loop=asyncio.get_running_loop()
    task=asyncio.current_task()
    loop.add_signal_handler(signal.SIGTERM,task.cancel)
    await work()


if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    with (OUT/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        asyncio.run(main())
