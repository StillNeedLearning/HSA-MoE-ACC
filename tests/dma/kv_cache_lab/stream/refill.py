"""Earlier refill on a long read or a sudden burst of consumer demand."""
from common import *
from session import Case,summarize
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int
import argparse,rate,rate_mix,peer,qos,prefetch,mix

# Additional schedules fixed before evaluating the new controller.
EXTRA=((56,3,0,0,8),(72,1,0,4,8),(100,3,0,0,8),(104,8,0,0,8),
       (124,2,0,0,8),(92,0,1,0,8),(132,1,0,0,8),(132,9,0,0,8))
SHARED=((56,3,0),(80,1,1),(100,8,1),(124,4,0))
LABELS=('demand','fixed','recent','refill')
def plans(suite):
    if suite=='refill_mix':
        for key,name,c,o in rate_mix.trials():
            if c.n==2 and name in ('wc_recent','wc_recent_scan'):
                policy=name.replace('recent','refill')
                yield key,policy,replace(c,name=key+'_'+policy),o
        return
    shared=suite=='refill_shared'
    previous={}
    for k,label,c,o in (rate.shared() if shared else rate.solo()):
        if label=='recent':
            need(k not in previous,'duplicate')
            previous[k]=True
            yield k,'refill',c,o
    for k in (SHARED if shared else EXTRA):
        need(k not in previous,'matched condition in extra set')
        for label in LABELS:
            if shared:
                c,o=qos.case(k,'aware' if label in ('refill','recent') else label)
                c=replace(c,name=c.name+'_'+label)
            else:
                rd,pace,prof,mode,credit=k
                c=Case(f'new_{rd}_{pace}_{label}',v=4,mode=mode,n=1,rd=rd,credit=credit,
                       p=20 if mode==4 else 0,seed=20261229 if mode==4 else 0)
                o=dict(policy={'fixed':4,'demand':0}.get(label,5),pace=pace,latprof=prof)
            yield k,label,c,o

def check_mix(out,verify):
    data=[];summaries=[];groups={}
    old={r['condition']:r for r in load_int(SAVED/'rate_mix/pairs.csv')}
    controls={(r['condition'],r['strategy']):r for r in load_int(SAVED/'rate_mix/sessions.csv')}
    for k,name,c,o in plans('refill_mix'):
        need(items(read(out/(c.key+'.log')),'REFILL')==[dict(budget=5)],'wrong policy')
        rows=mix.parse_mix(out,k,name,c,o)
        data.extend(rows)
        s=summarize(c,rows)
        s.update(condition=k,strategy=name,rd=c.rd,pace=o['pace'],profile=o['latprof'],turn=o['turn'],
                 avg_extra_bytes=f"{16*sum(x['area'] for x in rows)/s['read']:.3f}")
        ref=controls[k,name.replace('refill','recent')]
        for a in ('mode','first','n','q','prob','seed','rd','pace','profile','turn','writes','v'):
            need(s[a]==ref[a],'unmatched '+a)
        summaries.append(s)
        groups.setdefault(k,{})[name]=s
    pairs=[]
    for k,g in groups.items():
        v=old[k]
        for end in ('','_scan'):
            r=g['wc_refill'+end]
            fixed=v['wc_max'+end]
            recent=v['wc_recent'+end]
            pairs.append(dict(condition=k,scan=int(bool(end)),fixed=fixed,recent=recent,refill=r['cycles'],
                              delta=r['cycles']-recent,vs_fixed=r['cycles']-fixed,avg_bytes=r['avg_extra_bytes']))
    need(len(pairs)==12 and len(data)==24,'integrated coverage')
    for name,rows in (('sessions',summaries),('steps',data),('pairs',pairs)):report(out/(name+'.csv'),rows,verify)
    print('PASS: 12 matched QST/combined policies, 24 steps')

def check(out,suite,verify=True):
    if suite=='refill_mix':return check_mix(out,verify)
    bus=suite=='refill_shared'
    names=('delay','pace','arrival') if bus else ('delay','pace','profile','mode','credit')
    old={tuple(r[k] for k in names):r for r in load_int(SAVED/('rate_shared' if bus else 'rate')/'pairs.csv')}
    prior={r['name']:r for r in load_int(SAVED/('rate_shared' if bus else 'rate')/'steps.csv') if r['strategy']=='recent'}
    records=[];pairs=[];other=[];grouped={}
    for k,label,c,o in plans(suite):
        log=read(out/(c.key+'.log'))
        marker=[] if label=='recent' else [dict(budget=5)]
        need(items(log,'REFILL')==marker,'replayed wrong controller')
        for param,val in o.items():
            need(re.search(r'-testplusarg "?'+param+'='+str(val)+r'(?:\s|"|$)',log),'missing option '+param)
        if bus:
            r,aux,feedback=qos.retrieve(out,c,o)
            r.update(**feedback);other.extend(aux)
        else:r=prefetch.parse_job(out,c,o)
        if k in old:
            q=prior[c.name]
            for col in ('t','group','banks','variant','mode','prob','seed','credit','q',
                        'profile','pace','rd','final','update'):
                need(q[col]==r[col],'unmatched control '+col)
        r.update(strategy=label)
        records.append(r)
        g=grouped.setdefault(k,{})
        need(label not in g,'duplicate label')
        g[label]=r
    for k,by in grouped.items():
        src=old.get(k,{})
        row=dict(zip(names,k))
        row['new']=int(k not in old)
        for l in LABELS:
            if l in by:
                x=by[l];row[l]=x['read']
                if l!='demand':row['bytes_'+l]=f"{16*x['area']/x['read']:.3f}"
                if bus:row['p95_'+l]=x['peer_p95']
            else:
                row[l]=src[l]
                if l!='demand':row['bytes_'+l]=src['bytes_'+l]
                if bus:row['p95_'+l]=src['p95_'+l]
        row.update(delta=row['refill']-row['recent'],delta_fixed=row['refill']-row['fixed'],
                   gap_fixed_pct=f"{100*(row['refill']-row['fixed'])/row['fixed']:.5f}")
        if bus:row['peer_delta']=row['p95_refill']-row['p95_recent']
        pairs.append(row)
    need((len(pairs),len(records))==((24,36) if bus else (72,96)),'refill coverage')
    if bus:report(out/'other.csv',other,verify)
    report(out/'pairs.csv',pairs,verify)
    report(out/'steps.csv',records,verify)
    print(suite,len(pairs),'matched treatments,',sum(x['delta']<0 for x in pairs),'faster,',
          sum(x['delta']>0 for x in pairs),'slower than the four-window estimator')

def run(suite,out,jobs):
    for legacy in (False,True):
        plans_here=[r for r in plans(suite) if (r[1]=='recent')==legacy]
        if not plans_here:continue
        logs=out/('previous' if legacy else 'new')
        logs.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='refill_') as td:
            stage=Path(td)
            if suite=='refill_mix':mix.build(stage,logs,refill=True)
            elif suite=='refill_shared':peer.build(stage,logs,hint=True,rate=legacy,refill=not legacy)
            else:prefetch.build(stage,logs,4 if legacy else 5)
            with ThreadPoolExecutor(jobs) as pool:
                futures=[]
                for k,name,c,o in plans_here:
                    if (out/(c.key+'.log')).exists():
                        log_pass(read(out/(c.key+'.log')),c.key)
                        continue
                    if suite=='refill_mix':futures.append(pool.submit(mix.run,stage,out,k,name,c,o))
                    else:futures.append(pool.submit(peer.run if suite=='refill_shared' else prefetch.run,stage,out,c,o))
                try:
                    for fut in as_completed(futures):fut.result()
                except Exception:
                    for fut in futures:fut.cancel()
                    raise
    check(out,suite,False)
    check(out,suite,True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run','resume'),default='check',nargs='?')
    p.add_argument('--suite',choices=('refill','refill_shared','refill_mix'),default='refill')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=2)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/a.suite,a.suite)
    else:
        tools()
        d=dest(a.suite) if a.action=='run' else a.folder
        need(d and d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             'stream_'+a.suite+r'_\d{8}_\d{6}_\d+',d.name),'use the same run directory')
        run(a.suite,d,a.jobs)
