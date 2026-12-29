"""Exercise the write-once address binding and replay the live selection.
While cfg_ready=0 the testbench alternates invalid external base addresses.
The two internal base registers must not change before reset. Also replay
range, authorization, QST, R and B failures on the combined top.
"""
from common import *
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import endpoint,recheck as rc,runtime,mix,handoff,vectors,layout_advisor,argparse

def cases(short=False):
    selected=('change8_each','change24_each','backforth_guard','lost_each','locked_each','bad_each')
    for r,c in rc.cases(short):
        if c.name in selected or (short and r in ('each','guard')):yield r,c

def negatives():
    _,first=next(cases())
    for i in range(1,9):
        yield i,replace(first,name='failure'+str(i)+'_wc',n=1,series=(8,))

def fail(w,d,i,c):
    with tempfile.TemporaryDirectory(dir=w,prefix='negative_')as td:
        j=Path(td)
        handoff.install(w,j,d/'orig.hex')
        shutil.copyfile(HERE/'qst.hex',j/'qst.hex')
        vectors.make(j,c.first,c.n,c.q,False)
        (j/'pause.hex').write_text(runtime.tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        (j/'service.hex').write_text(c.stimulus(),encoding='ascii',newline='\n')
        opts=rc.args_for('wc',c);opts['damage']=i
        try:simulate(j,opts)
        finally:
            if (j/'run.log').is_file():shutil.copyfile(j/'run.log',d/(c.key+'.log'))
        endpoint.negative(d,'wc16',c,i)

def check(d,verify=True,short=False,regenerate=False):
    runtime.stimuli(d,short,regenerate=regenerate,plan=cases)
    quiet='quiet' in d.name or 'strict' in d.name
    for f in d.glob('*_v6.log'):
        need(items(read(f),'QUIET')==([dict(checks=1)] if quiet else []),'wrong idle check')
    need('analyzing module step_choice' in read(d/'compile.log') and
         'Built simulation snapshot' in read(d/'elab.log'),'wrong locked build')
    sessions=[];steps=[];decisions=[];errors=[]
    for r,c in cases(short):
        need(read(d/c.env)==c.stimulus(),'bad locked service file')
        a,b,_,u=rc.inspect(d,r,c,True)
        sessions.append(a);steps.extend(b);decisions.extend(u)
    for n,c in negatives():
        log=read(d/(c.key+'.log'))
        need(items(log,'RELEASE')==[dict(route=6 if 'strict' in d.name else 5)] and items(log,'STEP_CHOICE')==[dict(rule=0)] and
             not items(log,'PUBLIC') and not items(log,'ROUTER') and not items(log,'EXPORTED') and
             not items(log,'CHANGE') and f'-testplusarg damage={n} ' in log,
             'fault leaked a handoff or choice')
        errors.append(endpoint.negative(d,'wc16',c,n))
    need((len(sessions),len(steps),len(decisions))==((2,8,6) if short else (6,66,60)),'locked address coverage')
    for key,data in [('sessions',sessions),('steps',steps),('decisions',decisions),('faults',errors)]:
        report(d/(key+'.csv'),data,verify)
    print('PASS:',len(steps),'locked steps and',len(errors),'endpoint faults',flush=True)

def score(d,verify=True):
    rows=[]
    for r,c in cases():
        now=rc.inspect(d,r,c,True);was=rc.inspect(SAVED/'recheck',r,c)
        need(now==was and (d/(c.key+'.hex')).read_bytes()==(SAVED/'recheck'/(c.key+'.hex')).read_bytes(),
             'locked base changed simulated traffic or memory')
        rows.append(dict(name=c.name,steps=c.n,cycles=now[0]['cycles'],decisions=len(now[3]),
            changes=now[0]['switches'],scale_probes=len(now[2]),matching_bytes=131072))
    report(d/'match.csv',rows,verify)
    print(csv_text(rows),flush=True)

def run(d,workers,short,resume):
    runtime.stimuli(d,short,True,plan=cases)
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='bound_')as td:
        w=Path(td)
        mix.build(w,d,16,owner=True,window=True,assembled=True,route=3,interleaved=True,endpoint=6,
                  linked=True,release=True,handoff=True,pressure='strict' if 'strict' in d.name else 'quiet' if 'quiet' in d.name else 'bound')
        with ThreadPoolExecutor(workers)as pool:
            tasks=[]
            for i,c in negatives():
                if resume and (d/(c.key+'.log')).exists():endpoint.negative(d,'wc16',c,i)
                else:tasks.append(pool.submit(fail,w,d,i,c))
            for r,c in cases(short):
                p=d/c.env
                if not p.exists():p.write_text(c.stimulus(),encoding='ascii',newline='\n')
                if resume and (d/(c.key+'.hex')).exists():rc.inspect(d,r,c,True)
                else:tasks.append(pool.submit(rc.execute,w,d,r,c))
            layout_advisor.wait_all(pool,tasks)
    check(d,False,short);check(d,True,short)
    if not short and (SAVED/'recheck/steps.csv').exists():score(d,False);score(d)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('run','resume','demo','check','score'))
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path)
    p.add_argument('--quiet',action='store_true',help='also check the inactive-reader condition')
    p.add_argument('--strict',action='store_true',help='always publish, no dirty continuation allowed')
    a=p.parse_args()
    need(not (a.quiet and a.strict),'choose either --quiet or --strict')
    kind='strict' if a.strict else 'quiet' if a.quiet else 'bound'
    d=a.folder if a.action in ('resume','score','check') else dest(kind+'_demo' if a.action=='demo' else kind)
    if a.action=='check':
        d=d or SAVED/kind;short=d.name.startswith('stream_'+kind+'_demo_')
        check(d,short=short,regenerate=True)
        if not short:score(d)
    else:
        need(d and d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             'stream_'+kind+r'_(?:demo_)?\d{8}_\d{6}_\d+',d.name),'use original bound folder')
        short=d.name.startswith('stream_'+kind+'_demo_')
        if a.action=='score':
            need(not short,'replay needs the full trial')
            check(d);score(d,False);score(d)
        else:
            tools();run(d,a.jobs,short,a.action=='resume')
