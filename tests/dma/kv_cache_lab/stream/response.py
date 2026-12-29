"""Observe real AW/W/B handshakes on a forced-publication V endpoint.

Test the selector on paired, independent gate streams. The passive advisor
does not change any subsequent requests. Timings for fixed paths remain
separately simulated. The comparison to 17-step controls is diagnostic.
"""
from common import *
from session import Case,tape,summarize
from dataclasses import dataclass
from analysis import load_int
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
import layout_advisor as adv,pressure,stability,mix,argparse

@dataclass(frozen=True)
class Sweep(Case):
    lag:int=8
    @property
    def delay(self):return self.lag

def cases(path,short=False):
    v=6 if path=='wc16' else 4
    def case(p,seed,delay):
        return Sweep(f'{path}_p{p}_s{seed}_d{delay}',first=256,v=v,mode=5 if delay==24 else 4,p=p,
                     n=2 if short else 17,seed=seed,fence=int(v==6),lag=delay)
    if path=='wc16':
        for seed in stability.SEEDS[:1] if short else stability.SEEDS:
            for lag in (8,24):
                yield 'paired',case(20,seed,lag)
    if not short:
        for lag in (12,16,20):
            yield 'between',case(20,731811,lag)
        for p in (10,35):
            for lag in (8,24):
                yield 'outside',case(p,731500+p,lag)

def input_file(out,c,ref):
    return stability.vector(ref if c.seed in stability.SEEDS and c.n==17 else out,c)

def prepare(out,ref,short,write=False,regenerate=False):
    streams={}
    for kind,c in cases('wc16',short):
        f=input_file(out,c,ref)
        if f in streams:continue
        if write or regenerate:
            x=tape(c.p,c.seed,c.size)
            if write and f.parent==out:f.write_text(x,encoding='ascii',newline='\n')
            need(read(f)==x,'changed probe stream')
        need(f.stat().st_size==3*c.size,'incomplete gating file')
        streams[f]=dict(file=f.name,seed=c.seed,prob=c.p,count=c.size,source='local' if f.parent==out else 'stability',
                        sha256=digest(f))
    report(out/'stimulus.csv',list(streams.values()),not write)

@lru_cache(1)
def bounds():
    pilot=load_int(SAVED/'cadence/pairs.csv')
    groups={}
    for lag,prefix,base in [(9,'m4_','fifo'),(25,'m5_','wc')]:
        group=[p for p in pilot if p['interval']==1 and p['condition'].startswith(prefix)]
        need(len(group)==(1 if lag==9 else 3) and
             all(p[base]==min(p['wc'],p['fifo']) for p in group),'wrong original baseline')
        diff=min(r[base]-r['b'] for r in group)
        groups[lag]=tuple((max(p[k] for p in group)+1)*17//diff+1 for k in ('move_to_b','round_trip'))
    return groups

def expected(time,low,high,left,back):
    app=adv.calibration()[2]
    eligible=app['begin']<=time<app['end_exclusive'] and low==high and low in bounds()
    if not eligible:return 0,0
    price=bounds()[low][back]
    return price,3 if left>=price else 1 if low==9 else 2

def probes(raw,c,rows):
    events=items(raw,'SWATCH')
    measurements=[];last=-1
    for h in range(4):
        packet=[x for x in events if x['h']==h]
        a,w,b=([x['tick'] for x in packet if x[k]] for k in ('a','w','b'))
        need(len(a)==len(w)==len(b)==1 and not any(x['bad']for x in packet) and
             last<min(*a,*w)<=max(*a,*w)<b[0]<rows[0]['update'],'first scale ordering')
        last=b[0]
        measurements.append(dict(name=c.name,head=h,aw=a[0],w=w[0],b=last,elapsed=last-max(*a,*w)))
    need(len(events)==sum(2+(x['aw']!=x['w']) for x in measurements) and
         [x['tick']for x in events]==sorted(x['tick']for x in events),'tap coverage')
    values=[x['elapsed']for x in measurements]
    decisions=sorted(items(raw,'WATCH_RESULT'),key=lambda r:r['m'])
    wanted=[]
    if len(rows)>=16:
        elapsed=sum(r['total'] for r in rows[:16])
        for m,(left,back) in enumerate(((1,0),(64,0),(64,1))):
            p,w=expected(elapsed,min(values),max(values),left,back)
            wanted.append(dict(t=271,m=m,samples=4,lo=min(values),hi=max(values),seen=elapsed,threshold=p,choice=w))
    need(wanted==decisions,'unexpected hardware decision '+str((decisions,wanted)))
    return measurements,decisions

def parse(out,ref,path,c):
    d=out/path
    log=read(d/(c.key+'.log'))
    vec=input_file(out,c,ref)
    rows,_=pressure.parse(d,path,c,2,external_sums=stability.schedule(vec))
    need(all(x['idle']==1 and x['ack']==512 and x['scales']==4 and x['final']==2048 and
         x['delay']==c.delay and x['forwarded']==(512 if c.v==6 else 0) for x in rows),'publish every step')
    if c.v==4:
        need(not items(log,'SWATCH') and not items(log,'WATCH_RESULT'),'probe on control')
        return rows,[],[]
    link=items(log,'LINK')
    need(len(link)==c.n and all(x['public']==1 and x['t']==r['t'] and
         x['mask']==1<<(x['t']%16) and x['v_aw']==512 and x['commit']>max(x['last_b'],x['last_out']) and
         x['commit']+1==r['total'] for x,r in zip(link,rows)),'early handoff')
    return rows,*probes(log,c,rows)

def build(w,d,path):
    if path=='fifo':return pressure.build(w,d,path)
    mix.build(w,d,16,owner=True,window=True,assembled=True,route=3,interleaved=True,endpoint=6,
              linked=True,release=True,pressure='response')
    return w

def simulate_case(w,out,ref,path,c):
    src=input_file(out,c,ref)
    pressure.execute(w,out/path,path,c,2,external_tape=src,external_sums=stability.schedule(src))
    parse(out,ref,path,c)

def check(out,verify=True,short=False,ref=None,regenerate=False):
    ref=ref or SAVED/'stability'
    prepare(out,ref,short,regenerate=regenerate)
    steps=[];sessions=[];sample=[];advice=[]
    for path in ('wc16','fifo'):
        for kind,c in cases(path,short):
            r,a,b=parse(out,ref,path,c)
            sample.extend(a)
            steps.extend(dict(family=kind,path=path,**{k:x[k]for k in
                    ('name','variant','group','banks','t','q','seed','mode','prob','total','read',
                     'update','drain','scales','aw','ack','idle','final','delay','peakbus','peakbuf',
                     'forwarded','stall','starve')})for x in r)
            s=summarize(c,r)
            sessions.append(dict(family=kind,path=path,delay=c.delay,scale_aw=sum(x['scales'] for x in r),**s))
            for x in b:advice.append(dict(name=c.name,family=kind,prob=c.p,seed=c.seed,delay=c.delay,**x))
    need((len(sessions),len(steps),len(sample),len(advice))==((2,4,8,0) if short else (30,510,92,69)),
         'response coverage')
    for fn,rows in (('steps',steps),('sessions',sessions),('samples',sample),('advice',advice)):
        if rows:report(out/(fn+'.csv'),rows,verify)
    print('PASS: measured',len(steps),'steps and',len(sample),'real scale responses.',flush=True)

def score(out,verify=True):
    measured=load_int(out/'sessions.csv')
    choice=load_int(out/'advice.csv')
    source_steps=load_int(SAVED/'stability/steps.csv')
    comparisons=[dict(**s,delay=24 if s['mode']==5 else 8,
                      scale_aw=sum(x['scales'] for x in source_steps if x['name']==s['name']))
                 for s in load_int(SAVED/'stability/sessions.csv') if s['path']=='fifo']
    steps=load_int(out/'steps.csv')
    pairs=[]
    for family,c in cases('wc16'):
        w,=[r for r in measured if r['name']==c.name]
        base=comparisons if family=='paired' else measured
        f,=[r for r in base if r['path']=='fifo' and r['seed']==c.seed and r['delay']==c.delay and r['prob']==c.p]
        need(all(w[k]==f[k] for k in ('first','n','q','seed','prob','mode','delay','writes','scale_aw')),
             'unmatched branch')
        dec,one,back=sorted((x for x in choice if x['name']==c.name),key=lambda x:x['m'])
        history=[x['total'] for x in steps if x['name']==c.name]
        need(len(history)==17 and dec['seen']==sum(history[:-1]),'prefix')
        tag={0:'unknown',1:'fifo',2:'keep',3:'B'}
        slower=f['cycles']-w['cycles']
        wanted=1 if slower<0 else 2 if slower>0 else 0
        pairs.append(dict(condition=family,prob=c.p,seed=c.seed,delay=c.delay,observed=dec['seen'],
            first_scale_min=dec['lo'],first_scale_max=dec['hi'],fifo=f['cycles'],wc_every=w['cycles'],
            wc_saves=slower,lower_total=tag[wanted],hint_original=tag[dec['choice']],
            status='abstain' if dec['choice']==0 else 'agree' if dec['choice']==wanted else 'disagree',
            left64=tag[one['choice']],restore64=tag[back['choice']]))
    need(len(pairs)==23 and all(x['seed']==y['seed'] and x['delay']==8 and y['delay']==24
         for x,y in zip(pairs[:16:2],pairs[1:16:2])),'paired observations')
    contrast=[]
    for x,y in zip(pairs[:16:2],pairs[1:16:2]):
        a,b=([r['total'] for r in steps if r['seed']==x['seed'] and r['delay']==lag] for lag in (8,24))
        need(len(a)==len(b)==17 and sum(a[:16])==x['observed'] and sum(b[:16])==y['observed'],'pair coverage')
        contrast.append(dict(seed=x['seed'],fast=x['observed'],slow=y['observed'],same_total=int(x['observed']==y['observed']),
             same_steps=sum(i==j for i,j in zip(a[:16],b[:16])),
             fast_hint=x['hint_original'],slow_hint=y['hint_original'],fast_best=x['lower_total'],slow_best=y['lower_total']))
    # Neither a majority vote nor an assumption of a costless switch. This
    # only tests the ranking of completed runs given the same workload.
    report(out/'pairs.csv',pairs,verify)
    report(out/'contrast.csv',contrast,verify)
    print(csv_text(pairs),flush=True)

def run(out,ref,short,resume,jobs):
    prepare(out,ref,short,not resume)
    for path in ('wc16','fifo'):
        d=out/path;d.mkdir(exist_ok=resume)
        todo=[]
        for _,c in cases(path,short):
            if resume and (d/(c.key+'.log')).exists():parse(out,ref,path,c)
            else:todo.append(c)
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='rwatch_') as td:
            w=build(Path(td),d,path)
            with ThreadPoolExecutor(jobs) as pool:
                adv.wait_all(pool,[pool.submit(simulate_case,w,out,ref,path,c) for c in todo])
    check(out,False,short,ref);check(out,True,short,ref)
    if not short and (SAVED/'stability/sessions.csv').exists():
        score(out,False);score(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','check','resume','score'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    p.add_argument('--reference',type=Path,default=SAVED/'stability')
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':
        d=a.folder or SAVED/'response'
        check(d,ref=a.reference);score(d)
    else:
        short=a.action=='demo'
        if a.action!='score':tools()
        out=a.folder if a.action in ('resume','score') else dest('response_demo' if short else 'response')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and
            re.fullmatch(('stream_response_demo_' if short else 'stream_response_')+r'\d{8}_\d{6}_\d+',out.name),
            'use the original response run folder')
        if a.action=='score':
            check(out);score(out,False);score(out)
        else:run(out,a.reference,short,a.action=='resume',a.jobs)
