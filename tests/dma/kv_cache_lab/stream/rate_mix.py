"""Test the final rate estimator in the hardware wrapper, including fixed+batch."""
from common import *
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int,pct
from session import summarize
import argparse,mix

ADDED={'fifo_recent':(4,5,0),'wc_recent':(6,5,0),'wc_scan':(6,0,1),
       'wc_max_scan':(6,4,1),'wc_recent_scan':(6,5,1)}

def trials():
    for base,pace,prof,turn,names in mix.plans(False):
        choices=tuple(ADDED) if len(names)==7 else (('wc_recent_scan',) if base.name in ('m1','m5_s20261223') else ())
        for name in choices:
            v,a,scan=ADDED[name]
            c=replace(base,name=base.name+'_'+name,v=v)
            opts=dict(guardcase=0,probe=0,policy=a,pace=pace,latprof=prof,shared=1,turn=turn,batch=3,scan=scan,inject=0)
            yield base.name,name,c,opts

def check(out,verify):
    all_rows=[]
    sums=[]
    groups={}
    for r in load_int(SAVED/'mix/sessions.csv'):
        groups.setdefault(r['condition'],{})[r['strategy']]=r
    for cond,name,c,o in trials():
        data=mix.parse_mix(out,cond,name,c,o)
        all_rows.extend(data)
        r=summarize(c,data)
        r.update(condition=cond,strategy=name,rd=c.rd,pace=o['pace'],profile=o['latprof'],turn=o['turn'],
                 avg_extra_bytes=f"{16*sum(x['area'] for x in data)/r['read']:.3f}")
        sums.append(r)
        g=groups[cond]
        ref=g['combined']
        for k in ('rd','pace','profile','turn','first','n','mode','prob','seed','q'):
            need(r[k]==ref[k],'unpaired integrated measurement '+k)
        need(name not in g,'duplicate strategy')
        g[name]=r
    pairs=[]
    for cond,g in groups.items():
        if len(g)!=12:continue
        totals={name:g[name]['cycles'] for name in (*mix.STRATEGIES,*ADDED)}
        auto=totals['wc_recent']
        batch=totals['wc_recent_scan']
        row=dict(condition=cond,**totals)
        row.update(best=min(totals,key=totals.get),best_cycles=min(totals.values()),
                   extra_vs_fixed=auto-totals['wc_max'],batch_extra_vs_fixed=batch-totals['wc_max_scan'],
                   saved_over_previous=totals['wc_auto']-auto,scan_saved=auto-batch,
                   early_fixed=g['wc_max']['avg_extra_bytes'],early_recent=g['wc_recent']['avg_extra_bytes'],
                   vs_fixed_scan=f"{pct(totals['wc_max_scan'],batch):.5f}")
        pairs.append(row)
    need((len(sums),len(all_rows),len(pairs))==(32,94,6),'integrated replay count')
    report(out/'steps.csv',all_rows,verify)
    report(out/'sessions.csv',sums,verify)
    report(out/'pairs.csv',pairs,verify)
    print(len(all_rows),'steps,',sum(x['final'] for x in all_rows),'TMEM results,',len(pairs),'sets of 12 policies')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'rate_mix')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':check(a.folder,True)
    else:
        tools()
        out=dest('rate_mix')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='ratepaths_') as tmp:
            stage=Path(tmp)
            mix.build(stage,out,rate=True)
            with ThreadPoolExecutor(a.jobs) as pool:
                tasks=[pool.submit(mix.run,stage,out,*trial) for trial in trials()]
                try:
                    for fut in as_completed(tasks):fut.result()
                except Exception:
                    for fut in tasks:fut.cancel()
                    raise
        check(out,False)
        check(out,True)
