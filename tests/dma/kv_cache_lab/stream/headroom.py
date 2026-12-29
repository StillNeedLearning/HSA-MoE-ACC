"""Can issuing an address sooner make a 4 KiB rolling tile feed a full MM faster?"""
from common import *
from session import Case
from analysis import load_int
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,whole

EXTRAS=(1,4,8)
CONFIG=('rolling',1,1)

def jobs(extra):
    for m,j in ((1,0),(5,0),(0,0),(4,0),(1,16),(5,16)):
        case=Case(f'e{extra}_m{m}_j{j}',v=2,n=1,mode=m,seed=20261223 if m>=4 else 0,p=20 if m>=4 else 0)
        yield case,j

def check(out,verify,paired):
    full=[]
    pair=[]
    if paired:ref=load_int(SAVED/'whole/steps.csv')
    for extra in EXTRAS:
        for c,j in jobs(extra):
            r,=whole.parse_whole(out,CONFIG,c,j,extra)
            info=items(read(out/(c.key+'.log')),'HEADROOM')
            need(info==[dict(t=256,extra=extra,capacity=256)] and r['peakbuf']<=257 and
                 r['reserved']<=256+16*extra and r['peakbus']<=8,'headroom bounds')
            r.update(extra=extra)
            full.append(r)
            if not paired:continue
            old=[]
            for k in ('rolling','two_early'):
                name=k+(f'_j{j}' if j else '')+f'_m{c.mode}'
                item,=[x for x in ref if x['name']==name and x['t']==256]
                need(all(item[v]==r[v] for v in ('t','q','rd','mode','delay','prob','seed','update','final','jump')),
                     'different workload')
                old.append(item)
            base,dual=old
            pair.append(dict(mode=c.mode,jump=j,extra=extra,rolling=base['total'],new=r['total'],dual=dual['total'],
                 difference=r['total']-base['total'],over_dual=r['total']-dual['total'],
                 peak_words=r['peakbuf'],reserved=r['reserved'],outstanding=r['peakbus'],
                 r_stalls=r['stall'],old_stalls=base['stall']))
    report(out/'steps.csv',full,verify)
    if paired:
        need(len(pair)==18,'missing slack comparisons')
        report(out/'pairs.csv',pair,verify)
    print(len(full),'rolling cases,',sum(x['final'] for x in full),'TMEM checks')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('run','check','compare'),default='check')
    p.add_argument('--folder',type=Path,default=SAVED/'headroom')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action in ('compare','check'):check(a.folder,a.action=='check',True)
    else:
        tools()
        out=dest('headroom')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='slack_') as tmp:
            for extra in EXTRAS:
                stage=Path(tmp)/f'level{extra}'
                whole.build(stage,out,f'extra{extra}',1,1,extra=extra)
                with ThreadPoolExecutor(a.jobs) as pool:
                    tasks=[pool.submit(whole.run,stage,out,CONFIG,c,j,False,extra) for c,j in jobs(extra)]
                    try:
                        for job in as_completed(tasks):job.result()
                    except Exception:
                        for job in tasks:job.cancel()
                        raise
        paired=(SAVED/'whole/steps.csv').exists()
        check(out,False,paired)
        check(out,True,paired)
