"""Refine first-R latency sizing, then test additional unseen delays."""
from prefetch import jobs,parse_job,build,run
from session import Case
from common import *
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse

def extra_jobs():
    # Separate probes. The 64-cycle observation motivated the 15-beat correction.
    for rd,pace,mask in ((48,0,0),(80,0,0),(112,0,0),(80,2,0),(112,3,0),(80,4,4)):
        for a in (0,4,5):
            yield (Case(f'd{rd}_p{pace}_l0_m{mask}_c8_a{a}',v=4,n=1,mode=mask,rd=rd,
                        seed=20261227 if mask else 0,p=20 if mask else 0),dict(policy=a,pace=pace,latprof=0))

def checks():
    for c,o in jobs():
        if o['policy']==5: yield c,o
    yield from extra_jobs()

def check(out,old,verify):
    targets=list(checks())
    data=[parse_job(out,c,o) for c,o in targets]
    report(out/'steps.csv',data,verify)
    if old is None: return
    cases=list(jobs())
    base=[parse_job(old,c,o) for c,o in cases]
    output=[]
    for i in range(0,len(base),3):
        a,b,x=base[i:i+3]
        y=data[i//3]
        need(x['name']==y['name'],'incorrect pairing')
        output.append(pack(a,b,x,y,0))
    more=data[len(base)//3:]
    for i in range(0,len(more),3):
        a,b,y=more[i:i+3]
        output.append(pack(a,b,None,y,1))
    report(out/'pairs.csv',output,verify)
    print(len(data),'tests;',len(output),'matched comparisons;',
          sum(1 for x in output if x['before']!='' and x['before']>x['adaptive']),'improved over initial rule')

def pack(a,b,x,y,extra):
    return dict(extra=extra,delay=a['rd'],pace=a['pace'],profile=a['profile'],mode=a['mode'],credit=a['credit'],
          demand=a['read'],fixed=b['read'],before=x['read'] if x else '',adaptive=y['read'],
          saved_pct=f"{100*(a['read']-y['read'])/a['read']:.4f}",
          avg_bytes_fixed=f"{b['area']*16/b['read']:.3f}",avg_bytes_adaptive=f"{y['area']*16/y['read']:.3f}",
          extra_peak=y['extra']*16,up=y['up'],down=y['down'],maxlead=y['maxlead'])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','compare'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'budget')
    p.add_argument('--old',type=Path,default=SAVED/'prefetch')
    p.add_argument('--jobs',type=int,choices=range(1,5),default=1)
    a=p.parse_args()
    if a.action!='run':
        check(a.folder,a.old,a.action=='check')
        return
    tools()
    out=dest('budget')
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='budget_') as temp:
        stage=Path(temp)
        build(stage,out,True)
        with ThreadPoolExecutor(a.jobs) as pool:
            tasks=[pool.submit(run,stage,out,c,opts) for c,opts in checks()]
            try:
                for job in as_completed(tasks): job.result()
            except Exception:
                for job in tasks: job.cancel()
                raise
    prev=a.old if (a.old/'steps.csv').exists() else None
    check(out,prev,False)
    check(out,prev,True)
    print('PASS: adaptive controller with full-burst reservation')
if __name__=='__main__': main()
