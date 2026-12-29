"""Compare all fixed distances with dynamic prefetch on the shared port.

Reuses the ten paired two-step controls in feedback after revalidating the
raw logs. Also reruns the full sweep at four other operating points.
P95 measures a guest request from release to its 16th returned beat.
"""
from common import *
from session import Case,summarize
from concurrent.futures import ThreadPoolExecutor,as_completed
from bus_stats import quantile
import feedback,mix,argparse

LABELS=('demand','one','two','three','fixed','adapt')
# Read latency, receiving pace and traffic vary. Numbers 0..4 encode
# constant extra bursts. 5 is a runtime adjustment bounded by 0 and 4.
NEW=(('shallow',0,20,8,2,2), ('wait',0,80,4,2,2),
     ('spread',0,84,1,1,2), ('shifting',5,112,3,2,2))
ORIG=tuple(x for x in feedback.PLANS if x[-1]==2)
def cases(short=False):
    for name,m,rd,pace,traffic,n in (NEW[:1] if short else ORIG+NEW):
        for i,strategy in enumerate(LABELS):
            reuse=name in {x[0] for x in ORIG} and i in (0,4,5)
            c=Case(name+'_'+strategy,n=n,mode=m,rd=rd,seed=(734017 if name=='shifting' else 20261223)
                   if m==5 else 0,p=20 if m==5 else 0)
            yield reuse,(name,strategy,c,dict(wp_mode=i,traffic=traffic,pacing=pace,notell=0))

def analyze(folder,key,strategy,c,o,*,light=False):
    rows,ev,raw=feedback.parse(folder,c,o,light=light)
    need(len(ev)==c.n and len(raw)==c.n*128,'secondary traffic')
    lat=[r['completion'] for r in raw]
    s=summarize(c,rows)
    s.update(condition=key,strategy=strategy,delay=c.rd,pace=o['pacing'],traffic=o['traffic'],
             extra_bytes=f"{16*sum(r['area'] for r in rows)/s['read']:.3f}",
             p50=quantile(lat,.5),p95=quantile(lat,.95),p99=quantile(lat,.99),peak=max(lat),
             address_p95=quantile([r['queue'] for r in raw],.95),guest_requests=len(lat))
    return rows,raw,s

def summarize_policies(g,labels=LABELS,target='adapt'):
    # Each candidate is dominated only if a competing fixed distance is
    # no worse in both primary metrics and strictly better in at least one.
    def dominates(b,a):
        return b['cycles']<=a['cycles'] and b['p95']<=a['p95'] and (
                 b['cycles']<a['cycles'] or b['p95']<a['p95'])
    a=g[target]
    fixed=LABELS[:-1]
    beat=[k for k in fixed if dominates(g[k],a)]
    frontier=[k for k in labels if not any(dominates(b,g[k]) for b in g.values())]
    fastest=min(r['cycles'] for r in g.values())
    best=min(labels,key=lambda k:(g[k]['cycles'],g[k]['p95']))
    # 1% is an illustrative, not required, limit on V-path slowdown.
    eligible=[k for k,r in g.items() if 100*r['cycles']<=101*fastest]
    pick=min(eligible,key=lambda k:(g[k]['p95'],g[k]['cycles']))
    return dict(condition=a['condition'],**{k:g[k]['cycles'] for k in labels},
                **{k+'_p95':g[k]['p95'] for k in labels},
                best_time=best,pareto='+'.join(frontier),beats_auto='+'.join(beat) or 'none',
                best_peer_within_1pct=pick,gain_p95=g[best]['p95']-g[pick]['p95'],
                extra_cycles=g[pick]['cycles']-fastest)

def check(out,verify=True,short=False,baseline=None):
    steps=[];sessions=[];by={};other=[]
    for reuse,config in cases(short):
        k,name,c,o=config
        source=(baseline or SAVED/'feedback') if reuse else out
        rows,raw,s=analyze(source,*config)
        if not reuse:
            steps.extend(rows)
            other.extend(raw)
        s.update(reused=int(reuse))
        sessions.append(s)
        by.setdefault(k,{})[name]=s
    pairs=[]
    for name,g in by.items():
        a=g['adapt']
        need(tuple(g)==LABELS and all(all(b[z]==a[z] for z in ('mode','seed','prob','delay','pace',
                 'traffic','first','n','q','v','group','writes','guest_requests')) for b in g.values()),
                 'different workload '+name)
        pairs.append(summarize_policies(g))
    need((len(steps),len(other),len(sessions),sum(r['reused'] for r in sessions),len(pairs))==
         ((12,1536,6,0,1) if short else (108,13824,84,30,14)),'control coverage')
    for name,data in (('steps',steps),('other',other),('sessions',sessions),('pairs',pairs)):
        report(out/(name+'.csv'),data,verify)
    print(csv_text(pairs),flush=True)

def run(out,jobs,short,resume,baseline):
    todo=[]
    for reuse,x in cases(short):
        if reuse:continue
        if resume and (out/(x[2].key+'.log')).exists():analyze(out,*x)
        else:todo.append(x)
    if todo:
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='balance_') as td:
            stage=Path(td)
            mix.build(stage,out,16,owner=True,window=True,assembled=True,route=3,interleaved=True,
                      endpoint=6,linked=True,release=True,feedback=True)
            with ThreadPoolExecutor(jobs) as pool:
                tasks=[pool.submit(feedback.execute,stage,out,row) for row in todo]
                try:
                    for t in as_completed(tasks):t.result()
                except Exception:
                    for t in tasks:t.cancel()
                    raise
    check(out,False,short,baseline)
    check(out,True,short,baseline)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','check','resume'),default='check',nargs='?')
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    p.add_argument('--folder',type=Path)
    p.add_argument('--baseline',type=Path)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'balance',baseline=a.baseline)
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('balance_demo' if short else 'balance')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             ('stream_balance_demo_' if short else 'stream_balance_')+r'\d{8}_\d{6}_\d+',out.name),
             'use the original runs folder')
        run(out,a.jobs,short,a.action=='resume',a.baseline)
