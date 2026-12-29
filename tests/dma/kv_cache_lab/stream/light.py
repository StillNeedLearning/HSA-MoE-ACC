"""Shared physical V reader: two-level feedback versus every fixed lead.

Inputs in EXTRA were selected before running the two-level policy. The other
14 conditions reuse the fixed and adaptive controls of balance.py. Every
control is reparsed from XSim logs, including the full guest request stream.
"""
from common import *
from session import Case
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,feedback,balance,mix

# Tuple: name, service, latency, core pace, guest release profile, length, first, seed
EXTRA=(('l40',0,40,4,2,2,256,0),('l72',0,72,8,2,2,256,0),
       ('l100',0,100,3,1,2,256,0),('l108',0,108,1,2,2,256,0),
       ('l80noise',5,80,3,2,17,496,731211),('l128',0,128,4,2,17,256,0))
LABELS=balance.LABELS+('light',)
def cases(short):
    for reused,(key,label,c,opts) in balance.cases():
        if short and key!='train':continue
        yield 'feedback' if reused else 'balance',False,(key,label,c,opts)
        if label=='adapt':
            yield '',True,(key,'light',replace(c,name=key+'_light'),opts)
    if not short:
        for k,m,rd,pace,traffic,n,first,seed in EXTRA:
            for i,label in enumerate(LABELS):
                c=Case(k+'_'+label,n=n,first=first,mode=m,rd=rd,p=20 if seed else 0,seed=seed)
                yield '',label!='adapt',(k,label,c,dict(wp_mode=min(i,5),traffic=traffic,pacing=pace,notell=0))

def analyze(out,source,modified,spec):
    k,label,c,opts=spec
    folder=SAVED/source if source else out
    data,guest,s=balance.analyze(folder,*spec,light=modified)
    counts=items(read(folder/(c.key+'.log')),'LIGHT')
    need(len(counts)==(c.n if modified else 0),'wrong controller identity')
    for i,r in enumerate(data):
        x=counts[i] if modified else dict(t=r['t'],seen=0,at_four=0,raised=0,lowered=0)
        need(x['t']==r['t'],'wrong policy step')
        if label=='light':
            need(0<=x['at_four']<=x['seen']<=r['read'] and x['seen']>8192 and
                 0<=x['raised']-x['lowered']<=1 and x['raised']+x['lowered']==r['adjustments'] and
                 r['lead']==(4 if x['at_four'] else 3),'two-level policy '+str(x))
        else:need(not any(v for key,v in x.items() if key!='t'),'unexpected light activity')
        r.update({z:x[z] for z in ('seen','at_four','raised','lowered')})
    s.update(reused=source or 'none',board=0,light_build=int(modified),
             **{z:sum(x[z] for x in counts) for z in ('seen','at_four','raised','lowered')})
    return data,guest,s

def check(out,verify=True,short=False):
    steps=[];other=[];sessions=[];by={};pairs=[]
    for source,modified,spec in cases(short):
        rows,guest,r=analyze(out,source,modified,spec)
        if not source:
            steps.extend(rows);other.extend(guest)
        sessions.append(r)
        by.setdefault(r['condition'],{})[r['strategy']]=r
    for key,g in by.items():
        a=g['light']
        need(tuple(g)==LABELS and all(all(r[z]==a[z] for z in ('n','first','q','mode','delay','pace',
             'traffic','seed','prob','v','writes','group','guest_requests')) for r in g.values()),
             'different conditions '+key)
        pair=balance.summarize_policies(g,LABELS,'light')
        pair['fixed_beats_light']=pair.pop('beats_auto')
        pair.update(new=int(key in {v[0] for v in EXTRA}),n=a['n'],first=a['first'],
            up=a['raised'],down=a['lowered'],boost_pct=f"{100*a['at_four']/a['seen']:.4f}",
            p95_vs_fixed=a['p95']-g['fixed']['p95'],
            time_vs_fixed=f"{100*(a['cycles']/g['fixed']['cycles']-1):.5f}",
            p95_vs_auto=a['p95']-g['adapt']['p95'],
            time_vs_auto=f"{100*(a['cycles']/g['adapt']['cycles']-1):.5f}")
        pairs.append(pair)
    need((len(sessions),len(steps),len(other),len(pairs))==
         ((7,2,256,1) if short else (140,322,41216,20)),'new and reused policy coverage')
    need(sum(x['up'] for x in pairs)>0 and sum(x['down'] for x in pairs)>0,'no change in budget')
    for f,data in (('sessions',sessions),('steps',steps),('other',other),('pairs',pairs)):
        report(out/(f+'.csv'),data,verify)
    print(csv_text(pairs),flush=True)

def run(out,jobs,resume,short):
    for use in (True,False):
        tasks=[]
        for source,modified,spec in cases(short):
            if source or use!=modified:continue
            if resume and (out/(spec[2].key+'.log')).exists():analyze(out,source,modified,spec)
            else:tasks.append(spec)
        if not tasks:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='light_') as td:
            w=Path(td)
            logs=out/('two_level' if use else 'reference')
            logs.mkdir(exist_ok=resume)
            mix.build(w,logs,16,owner=True,window=True,assembled=True,route=3,interleaved=True,
                      endpoint=6,linked=True,release=True,feedback=True,light=use)
            with ThreadPoolExecutor(jobs) as pool:
                futures={pool.submit(feedback.execute,w,out,spec,light=use):spec for spec in tasks}
                try:
                    for f in as_completed(futures):
                        f.result()
                        analyze(out,'',use,futures[f])
                except Exception:
                    for f in futures:f.cancel()
                    raise
    check(out,False,short)
    check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','demo','run','resume'),default='check',nargs='?')
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'light')
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('light_demo' if short else 'light')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
            ('stream_light_demo_' if short else 'stream_light_')+r'\d{8}_\d{6}_\d+',out.name),
            'use original run')
        run(out,a.jobs,a.action=='resume',short)
