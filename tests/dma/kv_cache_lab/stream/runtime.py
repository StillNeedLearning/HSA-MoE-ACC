"""One uninterrupted native-format AXI owner change, with a real endpoint.

This is the ordered 16-byte AXI fixture, NOT the 128-byte native B port.
The registered response monitor may select the plain FIFO after 16
published WC steps. The next QST address and stride follow the hardware
bit. Two decision clocks are paid even on abstention. No layout conversion.
"""
from common import *
from response import Sweep
from session import tape
from concurrent.futures import ThreadPoolExecutor,as_completed
import mix,handoff,vectors,window_batch,layout_advisor,argparse

ROUTES=('wc','auto','fifo','lost','denied')
def trial(tag,route,lag,n,seed):
    return Sweep(tag+'_'+route,mode=5 if lag==24 else 4,first=256,n=n,v=4 if route=='fifo' else 6,
                 lag=lag,p=20,seed=seed,fence=1)

def cases(short=False):
    yield 'auto',trial('check','auto',8,17,731001)
    if short:return
    for r in ('lost','denied'):yield r,trial('check',r,8,17,731001)
    yield 'auto',trial('unknown','auto',16,17,731811)
    yield 'auto',trial('slow_check','auto',24,17,731001)
    for lag in (8,24):
        for r in ('auto','wc','fifo'):yield r,trial(f'session{lag}',r,lag,80,20261226)

def build(w,d,early=False):
    mix.build(w,d,16,owner=True,window=True,assembled=True,route=3,interleaved=True,endpoint=6,
              linked=True,release=True,handoff=True,pressure='early' if early else 'runtime')

def execute(w,d,r,c):
    with tempfile.TemporaryDirectory(dir=w,prefix='job_')as jt:
        j=Path(jt);handoff.install(w,j,d/'orig.hex')
        shutil.copyfile(HERE/'qst.hex',j/'qst.hex')
        vectors.make(j,c.first,c.n,c.q,False)
        shutil.copyfile(d/trace(c),j/'pause.hex')
        try:
            raw=simulate(j,dict(**c.options,**window_batch.opts(4),phase=0,damage=0,sabotage=0,
                         router=ROUTES.index(r)),seconds=21600)
            log_pass(raw,c.name)
        finally:
            if (j/'run.log').is_file():shutil.copyfile(j/'run.log',d/(c.key+'.log'))
        shutil.copyfile(j/'after.hex',d/(c.key+'.hex'))
    _,_,s=inspect(d,r,c)
    print(c.name,s['cycles'],s['advice'],s['changed'],flush=True)

def trace(c):return f'permissions_{c.seed}_{c.p}_{c.n}.hex'
def stimuli(d,short,write=False,regenerate=False,plan=cases):
    source={}
    for path,c in plan(short):source.setdefault(trace(c),c)
    rows=[]
    for f,c in source.items():
        p=d/f
        if write and not p.exists():p.write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        if regenerate:need(read(p)==tape(c.p,c.seed,c.size),'unexpected pause sequence')
        need(p.stat().st_size==c.size*3,'wrong length')
        rows.append(dict(file=f,seed=c.seed,prob=c.p,count=c.size,digest=digest(p)))
    if write and not (d/'orig.hex').exists():
        (d/'orig.hex').write_text(handoff.image(256,False),encoding='ascii',newline='\n')
    handoff.verify_image(d/'orig.hex',256,False)
    report(d/'stimulus.csv',rows,not write)

def inspect(d,route,c):
    window=1 if hasattr(c,'post_delay') else 16
    raw=read(d/(c.key+'.log'))
    log_pass(raw,c.name)
    params=dict(**c.options,**window_batch.opts(4),phase=0,damage=0,sabotage=0,router=ROUTES.index(route))
    for k,v in params.items():need(f'-testplusarg {k}={v} ' in raw,'runtime option '+str(k))
    for key,expected in [('REGISTERED_WINDOW',dict(version=3)),('RELEASE',dict(route=4)),
                         ('DIRECT_LINK',dict(qst=1,bus=1,mxu=1)),('IMPORTED',dict(words=8192,first=256,phase=0,b=0))]:
        need(items(raw,key)==[expected],'runtime configuration '+key)
    steps=items(raw,'STEP');qs=items(raw,'QTRACE');ends=items(raw,'ENDPOINT')
    releases=items(raw,'PUBLIC');assembled=items(raw,'ASSEMBLED')
    need(len(steps)==len(qs)==len(ends)==len(releases)==len(assembled)==c.n,'missing owner step')
    stamp=items(raw,'OBSERVE');measure=route not in ('wc','fifo')
    samples=[];cost=2 if measure else 0;change=0;choice=-1;observed=0
    if measure:
        prev=-1
        for h in range(4):
            ev=[x for x in stamp if x['h']==h]
            a,w,b=([x['tick']for x in ev if x[k]]for k in ('a','w','b'))
            need(len(a)==len(w)==len(b)==1 and not any(x['bad']for x in ev) and
                 prev<min(*a,*w)<=max(*a,*w)<b[0]<steps[0]['update'],'scale sampling')
            prev=b[0]
            samples.append(dict(case=c.name,h=h,aw=a[0],w=w[0],b=b[0],elapsed=b[0]-max(*a,*w)))
        need(len(stamp)==sum(2+(x['aw']!=x['w']) for x in samples),'duplicate scale')
        lo=min(x['elapsed']for x in samples);hi=max(x['elapsed']for x in samples)
        observed=sum(x['total']for x in steps[:window])
        band=layout_advisor.calibration()[2]
        in_range=band['begin']<=observed*16//window<band['end_exclusive']
        choice={9:1,25:2}.get(lo,0) if in_range and lo==hi else 0
        allowed=int(route=='auto')
        change=int(choice==1 and allowed)
        need(items(raw,'ROUTE')==[dict(t=c.first+window-1,seen=observed,low=lo,high=hi,remaining=c.n-window,
              choice=choice,allowed=allowed,accepted=change)],'wrong advisory or missed veto')
    else:need(not stamp and not items(raw,'ROUTE'),'static control changed')
    elapsed=0;wc_steps=[]
    for j,(x,q,e,p,a) in enumerate(zip(steps,qs,ends,releases,assembled)):
        v=4 if route=='fifo' or (change and j>=window) else 6
        paid=cost if j>=window else 0
        chosen_delay=c.delay if j==0 else getattr(c,'post_delay',c.delay)
        elapsed+=x['total']
        need(x['t']==c.first+j and x['variant']==v and x['group']==16 and x['banks']==4 and
             x['mode']==c.mode and x['delay']==chosen_delay and x['rd']==4 and x['q']==4 and
             x['credit']==8 and x['total']==x['update']+x['read']+x['drain'] and
             x['final']==x['compute']==2048 and not x['acc'] and x['aw']==x['ack']==512 and
             x['idle']==1 and x['forwarded']==(512 if v==6 else 0) and (v==6 or not x['stale']),
             'wrong step or byte counts '+str(x))
        if v==6:wc_steps.append(x['t'])
        need(q['t']==x['t'] and q['scales']==4 and q['direct']==(0 if v==6 else 512) and
             q['local']==(32 if v==6 else 0) and q['elapsed']==x['update'],'QST path did not change')
        need(e['base']==0x23450100 and e['mode']==v and e['starts']==4 and
             e['t']==a['t']==x['t'] and e['visible']==e['published']==1 and e['pauses']==q['freezes'] and
             e['accepted']==q['direct']+q['local']+4 and e['aw']==e['w']==e['b']==516 and
             a['aw']==a['b']==(512 if v==6 else 0) and e['ar']==a['ar']==512 and
             e['received']==e['sent']==a['received']==a['sent']==8192,'physical interface mismatch')
        need(p==dict(t=x['t'],cycles=elapsed+paid,paid=paid,route=v),'incorrect decision clock at handoff')
        x.update(name=c.name,route=route,seed=c.seed,prob=c.p,scales=4,local_beats=q['local'],
                 direct=q['direct'],decision=cost if j==window else 0,through=elapsed+paid)
    for k in ('GUARD','STACK','OWNER','SCAN'):
        need([z['t']for z in items(raw,k)]==wc_steps,'wrong operations for '+k)
    need(items(raw,'GUARD')==[dict(t=t,starts=4,private_done=4,reads=512,visible=1,external=1)
         for t in wc_steps],'visibility guard')
    need(all(x['commits']==x['publish']==x['starts']==1 for x in items(raw,'OWNER')),'ownership')
    final=steps[-1]['variant'];elapsed+=cost
    need(items(raw,'ROUTER')==[dict(final=final,paid=cost,checks=int(measure),changed=change)] and
         items(raw,'EXPORTED')==[dict(words=8192,next=c.first+c.n,phase=elapsed,b=0)] and
         items(raw,'SESSION')==[dict(cycles=elapsed,tokens=c.n)] and elapsed<=c.size,'bad final phase')
    handoff.verify_image(d/(c.key+'.hex'),c.first+c.n,False)
    row=dict(name=c.name,owner=route,first=c.first,n=c.n,seed=c.seed,prob=c.p,delay=c.delay,
        sensed=observed,advice=choice,changed=change,paid=cost,final_route=final,
        first16=sum(x['total']for x in steps[:window]),remaining=sum(x['total']for x in steps[window:]),
        cycles=elapsed,worst=max(x['total']+x['decision']for x in steps),
        final_words=sum(x['final']for x in steps),wc_steps=len(wc_steps))
    return steps,samples,row

def check(out,verify=True,short=False,regenerate=False):
    stimuli(out,short,regenerate=regenerate)
    for p in ('compile.log','elab.log'):
        log=read(out/p)
        need('ERROR:' not in log and ('analyzing module runtime_pair' in log if p=='compile.log'
            else 'Built simulation snapshot' in log),'runtime pair compile')
    details=[];events=[];sessions=[];pairs=[];compare={};near={}
    for route,c in cases(short):
        steps,samples,x=inspect(out,route,c)
        details.extend(steps);events.extend(samples);sessions.append(x)
        if c.n==80:compare[c.delay,route]=x,steps
        else:near[c.name]=x,steps
    need(near['check_auto'][0]['changed']==1,'missing transition')
    if not short:
        need(near['unknown_auto'][0]['advice']==0 and near['slow_check_auto'][0]['advice']==2,
             'missing abstention or keep')
        for r in ('lost','denied'):
            cfg,z=near['check_'+r]
            need(cfg['advice']==1 and cfg['changed']==0 and
                 [t['total'] for t in z[:16]]==[t['total']for t in near['check_auto'][1][:16]],
                 'lost handoff rejection not exercised')
        for lag in (8,24):
            (w,a),(f,b),(d,c)=[compare[lag,j]for j in ('wc','fifo','auto')]
            need([t['total']for t in a[:16]]==[t['total']for t in c[:16]] and
                 d['changed']==int(lag==8) and w['paid']==f['paid']==0 and d['paid']==2,
                 'unmatched prefixes or decision')
            pairs.append(dict(delay=lag,seed=d['seed'],n=d['n'],auto=d['cycles'],wc=w['cycles'],
                   fifo=f['cycles'],prefix_wc=w['first16'],prefix_fifo=f['first16'],cost=d['paid'],
                   remaining_auto=d['remaining'],remaining_wc=w['remaining'],remaining_fifo=f['remaining'],
                   changed=d['changed'],vs_wc=w['cycles']-d['cycles'],vs_fifo=f['cycles']-d['cycles'],
                   loss_vs_best_static=d['cycles']-min(w['cycles'],f['cycles'])))
        need([x['total']for x in compare[8,'auto'][1][:16]]==[x['total']for x in compare[24,'auto'][1][:16]],
             'no timing ambiguity')
    need((len(sessions),len(details),len(events),len(pairs))==((1,17,4,0)if short else (11,565,28,2)),
         'live owner coverage')
    for k,rows in (('sessions',sessions),('steps',details),('observed',events),('pairs',pairs)):
        if rows:report(out/(k+'.csv'),rows,verify)
    print(csv_text(pairs or sessions),flush=True)

def score(out,verify=True):
    """Compare to older independently built, single-endpoint simulations."""
    from analysis import load_int
    samples=load_int(out/'steps.csv')
    sessions=load_int(out/'sessions.csv')
    rows=[]
    def raw(folder,case):
        log=read(SAVED/folder/(case+'.log'))
        log_pass(log,case)
        return items(log,'STEP')
    for x in sessions:
        data=[m for m in samples if m['name']==x['name']]
        lag=x['delay'];seed=x['seed'];n=x['n']
        if n==17:
            base=f'p20_s{seed}_d{lag}'
            wc=raw('response/wc16',f'wc16_{base}_v6')
            if lag in (8,24):
                label='normal'if lag==8 else 'slow'
                fifo=raw('stability/fifo',f'fifo_{label}_{seed}_v4')
            else:fifo=raw('response/fifo',f'fifo_{base}_v4')
            need(len(wc)==len(fifo)==len(data)==17 and
                 [t['total']for t in wc[:16]]==[t['total']for t in data[:16]],
                 'different observation against the single-endpoint experiment')
            a=sum(t['total']for t in wc);b=sum(t['total']for t in fifo)
            rows.append(dict(name=x['name'],wc=a,fifo=b,chosen=x['cycles'],paid=x['paid'],
                 saved_vs_wc=a-x['cycles'],saved_vs_fifo=b-x['cycles'],selected=x['final_route'],
                 last_wc=wc[-1]['total'],last_chosen=data[-1]['total']))
        elif x['owner']=='fifo':
            label='normal'if lag==8 else 'slow'
            fifo=raw('fallback/'+label+'/start',label+'_straight_v4')
            need([t['total']for t in data]==[t['total']for t in fifo],'straight FIFO replay diverged')
        elif x['owner']=='wc' and lag==24:
            wc=raw('handoff/slow_20261226','slow_20261226_every_v6')
            need([t['total']for t in data]==[t['total']for t in wc],'continuous WC replay diverged')
    need(len(rows)==5,'short-run cross-check')
    report(out/'short.csv',rows,verify)
    print(csv_text(rows),flush=True)

def run(out,jobs,resume,short):
    stimuli(out,short,True)
    active=[]
    for r,c in cases(short):
        if resume and (out/(c.key+'.hex')).exists():inspect(out,r,c)
        else:active.append((r,c))
    if active:
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='same_layout_')as td:
            w=Path(td);build(w,out)
            with ThreadPoolExecutor(jobs)as pool:
                layout_advisor.wait_all(pool,[pool.submit(execute,w,out,r,c)for r,c in active])
    check(out,False,short);check(out,True,short)
    if not short and all((SAVED/x/'pairs.csv').exists() for x in ('fallback','response','stability')):
        score(out,False);score(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run','demo','resume','score'),default='check',nargs='?')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':
        folder=a.folder or SAVED/'runtime'
        check(folder,regenerate=True);score(folder)
    else:
        if a.action!='score':tools()
        out=a.folder if a.action in ('resume','score') else dest('runtime_demo' if a.action=='demo' else 'runtime')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             r'stream_runtime_(?:demo_)?\d{8}_\d{6}_\d+',out.name),'use the existing runtime directory')
        if a.action=='score':
            check(out);score(out,False);score(out)
        else:run(out,a.jobs,a.action=='resume',out.name.startswith('stream_runtime_demo_'))
