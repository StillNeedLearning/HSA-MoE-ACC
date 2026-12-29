"""Separate true read latency from cycles of confirmed service to a peer."""
from common import *
from session import Case
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,peer

# Two new matched conditions, with blind and fixed policies also rerun.
NEW=((48,0,1),(120,4,0))
# Force the hint to zero on two earlier tests to check bit-for-bit fallback.
REPLAY=((4,0,0),(96,1,1))
POLICIES={'aware':(5,0),'blind':(5,1),'fixed':(4,0),'demand':(0,0)}

def case(plan,kind):
    d,p,b=plan
    a,off=POLICIES[kind]
    prefix=f'd{d}_p{p}_b{b}'
    c=Case(f'{prefix}_{kind}',v=4,mode=0,n=1,rd=d)
    return c,dict(policy=a,pace=p,latprof=0,arrival=b,hint_off=off)

def trials(short=False):
    for k in peer.plans(False):
        yield k,'aware',*case(k,'aware')
        if k in REPLAY:yield k,'blind',*case(k,'blind')
        if short:return
    for k in NEW:
        for name in POLICIES:yield k,name,*case(k,name)

def retrieve(out,c,o):
    r,others=peer.retrieve(out,c,o)
    log=read(out/(c.key+'.log'))
    notes=items(log,'FEEDBACK')
    need(len(notes)==4,'missing feedback')
    for i,n in enumerate(notes):
        need((n['seg'],n['off'],n['other'])==(2*i,o['hint_off'],512) and
             0<=n['ignored']<=min(n['empty'],512) and
             (not n['off'] or not n['ignored']),'invalid peer timing')
    for key,val in o.items():
        need(re.search(r'-testplusarg "?'+key+'='+str(val)+r'(?:\s|"|$)',log),c.key+' '+key)
    return r,others,dict(off=o['hint_off'],empty=sum(n['empty'] for n in notes),
                         ignored=sum(n['ignored'] for n in notes))

def check(out,verify,paired,short=False):
    records={}
    raw=[]
    steps=[]
    for plan,k,c,o in trials(short):
        r,others,feedback=retrieve(out,c,o)
        steps.append(dict(**r,**feedback,strategy=k))
        raw.extend(others)
        records[plan,k]=(r,others,feedback)
    report(out/'steps.csv',steps,verify)
    report(out/'other.csv',raw,verify)
    need(any(x['ignored']>0 for x in steps if x['strategy']=='aware'),'unexercised peer input')
    print(len(steps),'shared-port runs,',len(raw),'peer bursts,',sum(x['final'] for x in steps),'TMEM checks')
    if not paired:return
    def strip(r):return {k:v for k,v in r.items() if k!='name'}
    for c,o in peer.trials(False):
        plan=(c.rd,o['pace'],o['arrival'])
        key=plan,{0:'demand',4:'fixed',5:'blind'}[o['policy']]
        r,others=peer.retrieve(SAVED/'peer',c,o)
        if key in records:
            x,aux,_=records[key]
            need(strip(x)==strip(r) and list(map(strip,others))==list(map(strip,aux)),
                 'zero hint failed to reproduce the previous controller')
        records[key]=r,others,None
    pairs=[]
    for plan in (*peer.plans(False),*NEW):
        d,p,b=plan
        row=dict(new=int(plan in NEW),rd=d,pace=p,arrival=b)
        for kind in ('demand','fixed','blind','aware'):
            x,aux,fb=records[plan,kind]
            need((x['rd'],x['pace'],x['arrival'],x['peer_bytes'],x['credit'],x['q'])==
                 (d,p,b,32768,8,4),'unmatched workload')
            row[kind]=x['read']
            row['p95_'+kind]=x['peer_p95']
            row['max_'+kind]=x['peer_max']
            row['avg_extra_bytes_'+kind]=x['extra_avg']
            row['peak_lead_'+kind]=x['maxlead']
            if kind=='aware':
                row['ignored']=fb['ignored']
                row['empty']=fb['empty']
        row.update(main_delta=row['aware']-row['blind'],peer_delta=row['p95_aware']-row['p95_blind'])
        pairs.append(row)
    need(len(pairs)==16 and len(steps)==24,'sweep coverage')
    report(out/'pairs.csv',pairs,verify)
    print(len(pairs),'paired cases and',len(REPLAY),'blind replays checked')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','compare','check'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path,default=SAVED/'qos')
    a=p.parse_args()
    if a.action in ('compare','check'):check(a.folder,a.action=='check',True)
    else:
        tools()
        short=a.action=='demo'
        out=dest('qos_demo' if short else 'qos')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='qos_') as tmp:
            stage=Path(tmp)
            peer.build(stage,out,True)
            with ThreadPoolExecutor(a.jobs) as pool:
                tasks=[pool.submit(peer.run,stage,out,c,o) for _,_,c,o in trials(short)]
                try:
                    for fut in as_completed(tasks):fut.result()
                except Exception:
                    for fut in tasks:fut.cancel()
                    raise
        paired=not short and (SAVED/'peer/steps.csv').exists()
        check(out,False,paired,short)
        check(out,True,paired,short)
