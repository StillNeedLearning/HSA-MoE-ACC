"""Do not back off on a short stall. Test 44 existing and 8 new traffic regimes."""
from common import *
from session import Case
from prefetch import jobs,build,run,parse_job
from budget import checks,extra_jobs
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse

def fresh():
    # Fixed before running this controller. New latency and burst combinations.
    for rd,pace,mask,profile in ((56,0,0,0),(72,1,0,0),(88,4,0,0),(104,2,0,0),
                                 (120,3,0,0),(88,4,1,0),(120,4,4,0),(120,0,4,1)):
        for a in (0,4,5):
            tag=f'd{rd}_p{pace}_l{profile}_m{mask}_c8_a{a}'
            c=Case(tag,v=4,n=1,rd=rd,mode=mask,p=20 if mask==4 else 0,seed=20261226 if mask==4 else 0)
            yield c,dict(policy=a,pace=pace,latprof=profile)

def trials():
    for c,o in checks():
        if o['policy']==5:yield c,o
    yield from fresh()

def row(x,y,z,t,new):
    need(all(a['name'][:-1]==x['name'][:-1] for a in (y,t)) and
         (z is None or z['name']==t['name']),'mismatched experiment')
    def avg(r):return f"{16*r['area']/r['read']:.3f}"
    return dict(new=new,delay=x['rd'],pace=x['pace'],profile=x['profile'],mode=x['mode'],credit=x['credit'],
                demand=x['read'],fixed=y['read'],budget=z['read'] if z else '',filtered=t['read'],
                saved_pct=f"{100*(x['read']-t['read'])/x['read']:.4f}",
                gap_fixed_pct=f"{100*(t['read']-y['read'])/y['read']:.4f}",
                fixed_avg_bytes=avg(y),budget_avg_bytes=avg(z) if z else '',filtered_avg_bytes=avg(t),
                peak_bytes=t['extra']*16,issued_early=t['posted'],raises=t['up'],cuts=t['down'],highest=t['maxlead'])

def check(out,verify,paired):
    rows=[parse_job(out,c,o) for c,o in trials()]
    report(out/'steps.csv',rows,verify)
    if not paired:return
    data=[]
    orig=list(jobs())
    extra=list(extra_jobs())
    for i in range(0,len(orig),3):
        (a,p),(b,q),(c,r)=orig[i:i+3]
        data.append(row(parse_job(SAVED/'prefetch',a,p),parse_job(SAVED/'prefetch',b,q),
                        parse_job(SAVED/'budget',c,r),rows[len(data)],0))
    for i in range(0,len(extra),3):
        a,b,c=[parse_job(SAVED/'budget',k,o) for k,o in extra[i:i+3]]
        data.append(row(a,b,c,rows[len(data)],0))
    rest=rows[len(data):]
    for i in range(0,len(rest),3):
        a,b,c=rest[i:i+3]
        data.append(row(a,b,None,c,1))
    need(len(data)==52 and len(rows)==68,'sweep size')
    report(out/'pairs.csv',data,verify)
    print(len(rows),'steps;',len(data),'conditions;',sum(x['filtered']<x['demand'] for x in data),
          'faster than demand;',sum(x['filtered']>x['demand'] for x in data),'slower than demand')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','compare','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'filter')
    p.add_argument('--jobs',type=int,choices=range(1,5),default=1)
    a=p.parse_args()
    if a.action!='run':
        check(a.folder,a.action=='check',True)
    else:
        tools()
        out=dest('filter')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='filter_') as tmp:
            stage=Path(tmp)
            build(stage,out,2)
            with ThreadPoolExecutor(a.jobs) as pool:
                tasks=[pool.submit(run,stage,out,c,o) for c,o in trials()]
                try:
                    for t in as_completed(tasks):t.result()
                except Exception:
                    for t in tasks:t.cancel()
                    raise
        paired=all((SAVED/d/'steps.csv').exists() for d in ('prefetch','budget'))
        check(out,False,paired)
        check(out,True,paired)
        print('PASS: sustained slow-consumer tests')
