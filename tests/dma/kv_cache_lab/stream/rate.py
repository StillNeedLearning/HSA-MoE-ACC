"""Remember high demand for four measurement epochs. Test private and shared reads."""
from common import *
from session import Case
from analysis import load_int
from concurrent.futures import ThreadPoolExecutor,as_completed
from dataclasses import replace
import argparse,prefetch,transients,qos,peer

# Test new rates only after previous parameters were fixed. Delays are not
# inputs to the policy. The controller sees READY, not the scenario index.
UNSEEN=((52,5,0),(76,5,0),(84,6,0),(116,6,0),(68,7,0),(108,7,0),
        (84,8,0),(124,8,0),(76,9,0),(116,9,0),(112,10,0),(108,5,4))
SHARED=((72,5,1),(108,7,0),(52,8,1),(84,9,0))
POLICIES={'demand':0,'fixed':4,'previous':5,'recent':5}

def solo():
    for c,o in transients.trials():
        if o['policy']==5:
            yield (c.rd,o['pace'],o['latprof'],c.mode,c.credit),'recent',c,o
    for delay,pace,mode in UNSEEN:
        for label,a in POLICIES.items():
            c=Case(f'd{delay}_p{pace}_m{mode}_{label}',v=4,n=1,mode=mode,rd=delay,
                   p=20 if mode else 0,seed=20261228 if mode else 0)
            yield (delay,pace,0,mode,8),label,c,dict(policy=a,pace=pace,latprof=0)

def shared():
    for plan in (*peer.plans(False),*qos.NEW):
        yield plan,'recent',*qos.case(plan,'aware')
    for plan in SHARED:
        for label in POLICIES:
            c,o=qos.case(plan,label if label in ('demand','fixed') else 'aware')
            yield plan,label,replace(c,name=c.name+'_'+label),o

def old_solo():
    result={}
    for r in load_int(SAVED/'filter/pairs.csv'):
        key=(r['delay'],r['pace'],r['profile'],r['mode'],r['credit'])
        result[key]=dict(demand=r['demand'],fixed=r['fixed'],previous=r['filtered'],
                         bytes_fixed=r['fixed_avg_bytes'],bytes_previous=r['filtered_avg_bytes'])
    need(len(result)==52,'old plain controls')
    return result

def old_shared():
    result={}
    for r in load_int(SAVED/'qos/pairs.csv'):
        key=(r['rd'],r['pace'],r['arrival'])
        result[key]=dict(demand=r['demand'],fixed=r['fixed'],previous=r['aware'],
                         bytes_fixed=r['avg_extra_bytes_fixed'],bytes_previous=r['avg_extra_bytes_aware'],
                         p95_demand=r['p95_demand'],p95_fixed=r['p95_fixed'],p95_previous=r['p95_aware'])
    need(len(result)==16,'old shared controls')
    return result

def check(out,verify,bus):
    old=old_shared() if bus else old_solo()
    rows=[]
    others=[]
    groups={}
    for key,label,c,o in (shared() if bus else solo()):
        if bus:
            x,aux,feedback=qos.retrieve(out,c,o)
            others.extend(aux)
            x.update(**feedback)
        else:x=prefetch.parse_job(out,c,o)
        x.update(strategy=label)
        rows.append(x)
        v=groups.setdefault(key,dict(old.get(key,{})))
        need(label not in v,'duplicate measurement')
        v[label]=x['read']
        if label!='demand':
            v['bytes_'+label]=f"{16*x['area']/x['read']:.3f}"
        if bus:v['p95_'+label]=x['peer_p95']
        if label=='recent':
            v['raises']=x['up'];v['cuts']=x['down']
    pairs=[]
    for key,v in groups.items():
        labels=('delay','pace','arrival') if bus else ('delay','pace','profile','mode','credit')
        r=dict(zip(labels,key))
        r['new']=int(key not in old)
        cols=list(POLICIES)+['bytes_fixed','bytes_previous','bytes_recent','raises','cuts']
        if bus:cols+=['p95_'+k for k in POLICIES]
        for k in cols:r[k]=v[k]
        r.update(delta=r['recent']-r['previous'],
                 gap_fixed_pct=f"{100*(r['recent']-r['fixed'])/r['fixed']:.5f}",
                 saving_pct=f"{100*(r['demand']-r['recent'])/r['demand']:.5f}")
        if bus:r['peer_delta']=r['p95_recent']-r['p95_previous']
        pairs.append(r)
    need((len(rows),len(pairs))==((32,20) if bus else (100,64)),'condition count')
    if bus:report(out/'other.csv',others,verify)
    report(out/'steps.csv',rows,verify)
    report(out/'pairs.csv',pairs,verify)
    print(len(rows),'steps,',len(pairs),'total comparisons,',sum(r['delta']<0 for r in pairs),
          'faster than previous,',sum(r['delta']>0 for r in pairs),'slower than previous')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('check','run'),default='check')
    p.add_argument('--shared',action='store_true')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=1)
    a=p.parse_args()
    suite='rate_shared' if a.shared else 'rate'
    if a.action=='check':check(a.folder or SAVED/suite,True,a.shared)
    else:
        tools()
        out=dest(suite)
        for prev in (False,True):
            jobs=[(c,o) for plan,name,c,o in (shared() if a.shared else solo()) if (name=='previous')==prev]
            dst=out/('previous' if prev else 'recent')
            dst.mkdir()
            with tempfile.TemporaryDirectory(dir=get_cache(),prefix='rate_') as td:
                stage=Path(td)
                if a.shared:peer.build(stage,dst,hint=True,rate=not prev)
                else:prefetch.build(stage,dst,2 if prev else 4)
                with ThreadPoolExecutor(a.jobs) as pool:
                    execute=peer.run if a.shared else prefetch.run
                    tasks=[pool.submit(execute,stage,out,c,o) for c,o in jobs]
                    try:
                        for job in as_completed(tasks):job.result()
                    except Exception:
                        for job in tasks:job.cancel()
                        raise
        check(out,False,a.shared)
        check(out,True,a.shared)
