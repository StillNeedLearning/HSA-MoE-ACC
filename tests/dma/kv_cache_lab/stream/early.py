"""Replace the 16-step wait by one full step for a same-layout choice.

Keep both thresholds and the measured four-scale tap. No conversion is
authorized. Change only the service time after step 1 in two controls to
expose the downside of extrapolating that first update. Every branch uses
real QSTs, the same ordered AXI port, and the same sequence of permissions.
"""
from common import *
from response import Sweep
from dataclasses import dataclass
from analysis import load_int
from concurrent.futures import ThreadPoolExecutor
import runtime,layout_advisor,argparse

@dataclass(frozen=True)
class Run(Sweep):
    post_delay:int=8
    @property
    def options(self):return dict(**super().options,post_delay=self.post_delay)

def cases(short=False):
    def sample(label,r,n,lag,after,seed):
        return r,Run(label+'_'+r,mode=5 if lag==24 else 4,first=256,n=n,v=4 if r=='fifo' else 6,
                      lag=lag,post_delay=after,p=20,seed=seed,fence=1)
    if short:
        for r in ('auto','wc','fifo'):yield sample('brief',r,2,8,8,731001)
        return
    for r in ('lost','denied'):yield sample('veto',r,2,8,8,731001)
    yield sample('unknown','auto',2,16,16,731811)
    for lag in (8,24):yield sample(f'stable{lag}','auto',17,lag,lag,731001)
    for lag in (8,24):
        for r in ('auto','wc','fifo'):yield sample(f'change{lag}',r,17,lag,32-lag,731001)
    for lag in (8,24):yield sample(f'long{lag}','auto',80,lag,lag,20261226)

def check(out,verify=True,short=False,regenerate=False):
    runtime.stimuli(out,short,regenerate=regenerate,plan=cases)
    for fn in ('compile.log','elab.log'):
        log=read(out/fn)
        need('ERROR:' not in log and ('analyzing module runtime_pair' in log if fn=='compile.log'
             else 'Built simulation snapshot' in log),'short monitor build')
    steps=[];observations=[];series=[];by={};comparisons=[]
    for route,c in cases(short):
        data,ev,x=runtime.inspect(out,route,c)
        x['first_cost']=x.pop('first16')
        x['later_delay']=c.post_delay
        need(x['cycles']==x['first_cost']+x['remaining']+x['paid'],'one-step policy cost')
        if route in ('auto','lost','denied'):
            want={8:1,16:0,24:2}[c.delay]
            need(x['advice']==want and x['changed']==int(want==1 and route=='auto')
                 and x['paid']==2 and x['wc_steps']==(1 if x['changed'] else c.n),'early switch not exercised')
        label=c.name.rsplit('_',1)[0]
        by[label,route]=x,data
        series.append(x);steps.extend(data);observations.extend(ev)
    for label in (['brief']if short else ['change8','change24']):
        (d,a),(f,b),(w,e)=[by[label,r]for r in ('auto','fifo','wc')]
        need(a[0]['total']==e[0]['total'] and a[0]['delay']==b[0]['delay']==e[0]['delay']
             and all([x['delay']for x in v]==[d['delay']]+[d['later_delay']]*(d['n']-1)
                     for v in (a,b,e)),'unmatched service history')
        if not short:
            pre=by['stable'+str(d['delay']),'auto'][0]
            need((d['sensed'],d['advice'])==(pre['sensed'],pre['advice']),'observer consulted the future')
        comparisons.append(dict(scenario=label,first_delay=d['delay'],later_delay=d['later_delay'],
            n=d['n'],after_first=d['final_route'],auto=d['cycles'],fifo=f['cycles'],wc=w['cycles'],
            saved_fifo=f['cycles']-d['cycles'],saved_wc=w['cycles']-d['cycles'],
            loss_vs_best=d['cycles']-min(f['cycles'],w['cycles'])))
    need((len(series),len(steps),len(observations),len(comparisons))==
         ((3,6,4,1) if short else (13,302,36,2)),'one-step coverage')
    for key,rows in [('steps',steps),('samples',observations),('sessions',series),('changes',comparisons)]:
        report(out/(key+'.csv'),rows,verify)
    print(csv_text(comparisons),flush=True)

def score(out,verify=True):
    a=load_int(SAVED/'runtime/pairs.csv')
    b=load_int(SAVED/'runtime/short.csv')
    old=load_int(SAVED/'runtime/steps.csv')
    new=load_int(out/'steps.csv')
    answer=[]
    for x in load_int(out/'sessions.csv'):
        if x['n']<17 or x['later_delay']!=x['delay']:continue
        lag=x['delay']
        if x['n']==80:
            ref,=[p for p in a if p['delay']==lag]
            before=ref['auto'];name=f'session{lag}_auto'
        else:
            name='check_auto' if lag==8 else 'slow_check_auto'
            ref,=[p for p in b if p['name']==name]
            before=ref['chosen']
        y,=[p for p in old if p['name']==name and p['t']==256]
        z,=[p for p in new if p['name']==x['name']and p['t']==256]
        need(all(y[k]==z[k]for k in ('total','update','read','seed','prob','delay','variant','ack','final')),
             'different first step')
        answer.append(dict(n=x['n'],seed=x['seed'],delay=lag,wc=ref['wc'],fifo=ref['fifo'],
             decide16=before,decide1=x['cycles'],saved_vs_16=before-x['cycles'],
             saved_vs_fifo=ref['fifo']-x['cycles'],saved_vs_wc=ref['wc']-x['cycles'],
             loss_vs_best_static=x['cycles']-min(ref['fifo'],ref['wc'])))
    need(len(answer)==4,'same-format controls')
    report(out/'pairs.csv',answer,verify)
    print(csv_text(answer),flush=True)

def run(out,jobs,resume,short):
    runtime.stimuli(out,short,True,plan=cases)
    remaining=[]
    for r,c in cases(short):
        if resume and (out/(c.key+'.hex')).exists():runtime.inspect(out,r,c)
        else:remaining.append((r,c))
    if remaining:
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='early_fifo_')as td:
            w=Path(td);runtime.build(w,out,early=True)
            with ThreadPoolExecutor(jobs) as pool:
                layout_advisor.wait_all(pool,[pool.submit(runtime.execute,w,out,r,c)for r,c in remaining])
    check(out,False,short);check(out,True,short)
    if not short and (SAVED/'runtime/short.csv').exists():score(out,False);score(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run','resume','demo','score'),default='check',nargs='?')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':
        out=a.folder or SAVED/'early'
        check(out,regenerate=True);score(out)
    else:
        if a.action!='score':tools()
        out=a.folder if a.action in ('resume','score') else dest('early_demo'if a.action=='demo' else 'early')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             r'stream_early_(?:demo_)?\d{8}_\d{6}_\d+',out.name),'use original one-step run')
        if a.action=='score':
            check(out);score(out,False);score(out)
        else:run(out,a.jobs,a.action=='resume',out.name.startswith('stream_early_demo_'))
