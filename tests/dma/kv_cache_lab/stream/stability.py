"""Holdout runs for the five direct, window-authorized V endpoints.

Eight previously unused seeds, paired by seed and scenario. Each trial
has the same input and complete six-bit trace on all five implementations.
The first two scenarios also share traces with each other. Independent
sampling here uses the same generator as the 17-step comparison.
"""
from common import *
from session import Case,tape,summarize
from concurrent.futures import ThreadPoolExecutor,as_completed
from statistics import median
from analysis import pct
from functools import lru_cache
import argparse,pressure,checkpoints

SEEDS=tuple(range(731001,731009))
# The high-pressure case changes both the starting location and the
# probability. Compare designs WITHIN each row, never attribute a change
# between those rows solely to one factor.
CASES=(('normal',256,20,4),('slow',256,20,5),('wrap',496,35,5))
PATHS=('wc16','fifo','b4','b8','b_plus')
def trials(key,short):
    for name,start,prob,mode in (CASES[1:2] if short else CASES):
        for seed in (SEEDS[:1] if short else SEEDS):
            yield name,Case(f'{key}_{name}_{seed}',first=start,p=prob,seed=seed,mode=mode,
                            n=2 if short else 17,v=pressure.DESIGNS[key][0])

def vector(out,c):return out/f'pause_{c.p}_{c.seed}.hex'
@lru_cache(18)
def schedule(src):
    data=bytes.fromhex(read(src))
    need(max(data)<64,'out of range vector')
    return pressure.cumulative(data)

def prepare(out,short,write=False,regenerate=False):
    indexed={}
    for _,c in trials('wc16',short):
        src=vector(out,c)
        if src in indexed:continue
        if write or regenerate:
            code=tape(c.p,c.seed,c.size)
            if write:src.write_text(code,encoding='ascii',newline='\n')
            need(read(src)==code,'gate generator mismatch')
        need(src.stat().st_size==3*c.size and len(schedule(src))==c.size+1,'length '+src.name)
        indexed[src]=dict(prob=c.p,seed=c.seed,ticks=c.size,name=src.name,sha256=digest(src))
    report(out/'stimulus.csv',list(indexed.values()),not write)

def validate(d,key,c):
    sums=schedule(vector(d.parent,c))
    rows,counts=pressure.parse(d,key,c,2,external_sums=sums)
    if key=='wc16':
        reference,marks=checkpoints.observe(d,c,False)
        need(rows==reference and len(marks)==c.n,'handoff control changed')
    need(all(r['final']==2048 and r['scales']==4 and r['t']==c.first+j and
             r['total']==r['update']+r['read']+r['drain'] for j,r in enumerate(rows)),'step coverage')
    return rows,counts

def series(out,key,short,jobs,resume):
    d=out/key
    d.mkdir(exist_ok=resume)
    todo=[]
    for _,c in trials(key,short):
        if resume and (d/(c.key+'.log')).exists():validate(d,key,c)
        else:todo.append(c)
    if not todo:return
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='stability_') as td:
        w=pressure.build(Path(td),d,key)
        with ThreadPoolExecutor(jobs) as pool:
            jobs={pool.submit(pressure.execute,w,d,key,c,2,external_tape=vector(out,c),
                             external_sums=schedule(vector(out,c))):c for c in todo}
            try:
                for t in as_completed(jobs):
                    t.result()
                    validate(d,key,jobs[t])
            except Exception:
                for t in jobs:t.cancel()
                raise

def describe(pairs):
    for condition in dict.fromkeys(x['condition'] for x in pairs):
        g=[x for x in pairs if x['condition']==condition]
        for base,alt in (('fifo','wc16'),('fifo','b4'),('b4','wc16'),('b4','b8'),
                         ('b4','b_plus'),('b8','b_plus'),('wc16','b_plus')):
            def stat(suffix):
                x=[r[base+suffix] for r in g]
                y=[r[alt+suffix] for r in g]
                a=[i-j for i,j in zip(x,y)]
                p=[pct(i,j) for i,j in zip(x,y)]
                return dict(wins=sum(v>0 for v in a),ties=a.count(0),losses=sum(v<0 for v in a),
                            median_cycles=median(a),min_cycles=min(a),max_cycles=max(a),
                            min_pct=f'{min(p):.5f}',median_pct=f'{median(p):.5f}',max_pct=f'{max(p):.5f}',
                            pooled_pct=f'{pct(sum(x),sum(y)):.5f}')
            for criterion,suffix in [('total',''),('worst_step','_max')]:
                yield dict(condition=condition,baseline=base,candidate=alt,metric=criterion,seeds=len(g),
                           **stat(suffix))

def check(out,verify=True,short=False,regenerate=False):
    prepare(out,short,regenerate=regenerate)
    rows=[];sessions=[];groups={};pairs=[];all_lanes=[]
    for key in PATHS:
        for label,c in trials(key,short):
            values,lanes=validate(out/key,key,c)
            s=summarize(c,values)
            s.update(path=key,condition=label,trace=vector(out,c).name)
            need(s['writes']==(c.n*512 if c.v==4 else c.n*32 if c.v==2 else 512 if short else 1024)
                 and s['cycles']<c.size,'V writes and trace coverage')
            if key=='wc16':need(s['partial_drains']==1,'forgotten final fence')
            for ch in pressure.CHANNELS:
                subset=[x for x in lanes if x['channel']==ch]
                s[ch+'_stall']=sum(x['waiting'] for x in subset)
                s[ch+'_run']=max(x['longest'] for x in subset)
            all_lanes.extend(lanes)
            sessions.append(s)
            groups.setdefault((label,c.seed),{})[key]=s
            for x in values:
                rows.append(dict(path=key,condition=label,**{k:x[k] for k in
                    ('name','variant','group','banks','t','q','seed','mode','prob','total','read',
                     'update','drain','scales','aw','ack','idle','final','peakbus','peakbuf','forwarded',
                     'stall','starve')}))
    for (label,seed),g in groups.items():
        w=g['wc16']
        for r in g.values():
            need(all(w[x]==r[x] for x in ('first','n','mode','prob','seed','q','trace')),
                 'unpaired trace '+r['name'])
        pairs.append(dict(condition=label,first=w['first'],n=w['n'],seed=seed,prob=w['prob'],mode=w['mode'],
                  **{k:g[k]['cycles'] for k in PATHS},**{k+'_max':g[k]['slowest'] for k in PATHS},
                  best_total=min(PATHS,key=lambda k:g[k]['cycles']),
                  best_peak=min(PATHS,key=lambda k:g[k]['slowest'])))
    summary=list(describe(pairs))
    need((len(pairs),len(sessions),len(rows),len(all_lanes),len(summary))==
         ((1,5,10,60,14) if short else (24,120,2040,12240,42)),'holdout coverage')
    for fn,data in (('pairs',pairs),('steps',rows),('sessions',sessions),('lanes',all_lanes),('summary',summary)):
        report(out/(fn+'.csv'),data,verify)
    print(csv_text([r for r in summary if r['metric']=='total']),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','resume','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--regenerate',action='store_true',help='compare the stored inputs to the RNG sequence')
    p.add_argument('--jobs',type=int,choices=range(1,9),default=2)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'stability',regenerate=a.regenerate)
    else:
        tools()
        short=a.action=='demo'
        resume=a.action=='resume'
        out=a.folder if resume else dest('stability_demo' if short else 'stability')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             ('stream_stability_demo_' if short else 'stream_stability_')+r'\d{8}_\d{6}_\d+',out.name),
             'use the original experiment folder')
        prepare(out,short,not resume,regenerate=resume)
        for key in PATHS:series(out,key,short,a.jobs,resume)
        check(out,False,short)
        check(out,True,short)
