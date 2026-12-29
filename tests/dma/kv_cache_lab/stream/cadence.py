"""Hold the workload constant and vary required DDR visibility, including the tail."""
from common import *
from session import Case,summarize
from analysis import load_int,pct,threshold
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,chain,mix,window_batch,readers,whole,sequential,layout

# On every interval boundary all written data must be visible outside the
# accelerator. FIFO and contiguous B already publish on every step.
def reference():
    for m in (1,5,0,4):
        tag=f'm{m}' if m<4 else f'm{m}_s20261223'
        yield Case(tag,mode=m,p=20 if m>=4 else 0,seed=20261223 if m>=4 else 0)

def fresh():
    for seed in (20261224,20261225):
        yield Case(f'm5_s{seed}',mode=5,p=20,seed=seed)
    yield Case('long480',first=480,n=33,mode=5,p=20,seed=20261227)

def experiments():
    for interval in (1,2,4,8):
        for c in reference():
            if interval==1 or c.mode in (1,5):
                yield 'batch',replace(c,name=c.name+f'_f{interval}',fence=interval)
    for c in fresh():
        if c.n==17:yield 'batch',replace(c,name=c.name+'_f1',fence=1)
        yield 'batch',replace(c,name=c.name+'_f16')
    for which,v in (('linear',2),('fifo',4)):
        for c in fresh():yield which,replace(c,v=v)

def run_job(stage,out,which,c):
    if which=='batch':window_batch.run(stage,out,c,4)
    elif which=='linear':
        whole.run(stage,out,readers.config('linear4'),c,16,False,4)
        readers.parse(out,'linear4',c,16)
    else:chain.run(stage,out,c)

def parse(out,which,c):
    if which=='batch':
        rows=window_batch.parse(out,c,4)
    elif which=='linear':
        rows=readers.parse(out,'linear4',c,16)
    else:rows=chain.parse_chain(out,c)
    interval=(c.fence or c.group) if which=='batch' else 1
    need(c.first%interval==0,'test must start at group boundary')
    for i,r in enumerate(rows):
        due=(i+1)%interval==0 or i+1==c.n
        expected=(32 if which=='linear' else 512) if due else 0
        need(r['ack']==r['aw']==expected and r['idle']==int(due) and r['final']==2048 and
             r['acc']==0 and r['scales']==4 and r['forwarded']==(512 if which=='batch' else 0),
             'visibility or output count')
        if which=='batch':need(r['commits']==int(due),'missed publication')
    return rows

def derive(out,stats):
    controls={(r['name'],r['v']):r for r in load_int(SAVED/'chain/sessions.csv')}
    packed={(r['name'],r['group']):r for r in load_int(SAVED/'window_batch/sessions.csv')}
    linear={r['name']:r for r in load_int(SAVED/'readers/sessions.csv')}
    moves=[*load_int(SAVED/'sequential/migrations.csv'),*load_int(out/'migrations.csv')]
    prices={(r['mode'],r['prob'],r['seed']):r for r in moves}
    for c in (*reference(),*fresh()):
        n=c.n
        k=c.name
        charge=prices[c.mode,c.p,c.seed]
        if (k,4) in controls:
            fifo=controls[k,4]
            b=linear[f'linear4_m{c.mode}_j16']
            policies={16:packed[k,16]}
        else:
            fifo=stats[k,4]
            b=stats[k,2]
            policies={}
        for limit in (1,2,4,8,16):
            opt=stats.get((k+'_f'+str(limit),6))
            if opt:policies[limit]=opt
        for interval,w in sorted(policies.items()):
            for r in (fifo,b,w):
                need(all(r[x]==v for x,v in zip(('n','first','mode','prob','seed','q'),(n,c.first,c.mode,c.p,c.seed,4))),
                     'unmatched cadence workload')
            need(fifo['writes']==512*n and b['writes']==32*n and w['writes']==512*((n+interval-1)//interval),
                 'missed final write')
            cost=charge['to_B'];trip=charge['round_trip']
            delta=w['cycles']-b['cycles']
            yield dict(condition=k,n=n,first=c.first,interval=interval,commits=w['writes']//512,
                  writes_wc=w['writes'],writes_fifo=fifo['writes'],writes_b=b['writes'],scale_writes=4*n,
                  fifo=fifo['cycles'],wc=w['cycles'],b=b['cycles'],max_fifo=fifo['slowest'],
                  max_wc=w['slowest'],max_b=b['slowest'],wc_vs_fifo=f"{pct(fifo['cycles'],w['cycles']):.4f}",
                  b_vs_wc=f"{pct(w['cycles'],b['cycles']):.4f}",b_wins_by=delta,
                  direct='B' if delta>0 else 'WC' if delta<0 else 'tie',
                  move_to_b=cost,round_trip=trip,after_move=b['cycles']+cost,
                  winner_with_move='B' if delta>cost else 'WC' if delta<cost else 'tie',
                  steps_to_beat_wc=threshold(cost,delta,n),steps_to_beat_wc_return=threshold(trip,delta,n))

def check(out,verify):
    moves=[]
    for c in fresh():
        case=(c.mode,c.delay,c.p,c.seed)
        need(items(read(layout.casepath(out/'migration',case)),'CONTIGUOUS')==[dict(tiles=32,bytes=131072)],
             'wrong migration version')
        moves.append(layout.parse(out/'migration',case))
    report(out/'migrations.csv',moves,verify)
    stats={};all_rows=[]
    columns=('name','t','variant','group','banks','mode','prob','seed','q','rd','delay','credit','fence',
             'update','read','drain','total','aw','ack','idle','scales','acc','final','peakbuf','peakbus','forwarded')
    for which,c in experiments():
        rows=parse(out,which,c)
        summary=summarize(c,rows)
        summary.update(strategy=which)
        stats[c.name,c.v]=summary
        all_rows.extend({k:r[k] for k in columns} for r in rows)
    pairs=list(derive(out,stats))
    need(len(all_rows)==405 and len(stats)==21 and len(pairs)==19,'cadence coverage')
    report(out/'steps.csv',all_rows,verify)
    report(out/'sessions.csv',list(stats.values()),verify)
    report(out/'pairs.csv',pairs,verify)
    print(len(stats),'sessions,',len(all_rows),'steps,',sum(r['final'] for r in all_rows),'TMEM checks,',len(pairs),'paired operating points')

def build(w,out,kind):
    if kind=='batch':mix.build(w,out,16,owner=True,window=True)
    elif kind=='linear':whole.build(w/'compiled',out,'linear4',1,1,linear=True,extra=4,reader=True)
    else:chain.build(w,out)
    return w/'compiled' if kind=='linear' else w

def execute(out,workers,resume):
    if not resume:need(not any(out.iterdir()),'nonempty output')
    for kind in ('batch','linear','fifo'):
        todo=[]
        for plan,c in experiments():
            if plan!=kind:continue
            if resume and (out/(c.key+'.log')).exists():
                parse(out,kind,c)
            else:todo.append(c)
        if not todo:continue
        logs=out/(kind+'_build')
        logs.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='cadence_') as td:
            stage=build(Path(td),logs,kind)
            with ThreadPoolExecutor(workers) as pool:
                jobs=[pool.submit(run_job,stage,out,kind,c) for c in todo]
                try:
                    for t in as_completed(jobs):t.result()
                except Exception:
                    for t in jobs:t.cancel()
                    raise
    if not (out/'migration').exists():
        sequential.migration_run(out/'migration',[(c.mode,c.delay,c.p,c.seed) for c in fresh()])
    check(out,False)
    check(out,True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','resume'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'cadence',True)
    else:
        tools()
        out=dest('cadence') if a.action=='run' else a.folder
        need(out and out.resolve().parent==(LAB/'runs').resolve() and out.name.startswith('stream_cadence_'),'use the original runs folder')
        execute(out,a.jobs,a.action=='resume')
