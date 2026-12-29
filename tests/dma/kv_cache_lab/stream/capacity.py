"""Can a half-size store keep most of the measured speed with the guard enabled?"""
from common import *
from dataclasses import replace
import mix,session,argparse

def plans():
    for condition,name,c,opts in mix.trials(False):
        if name=='combined' and condition in ('m1','m5_s20261223','wrap254','wrap510','end4','slow_end'):
            yield condition,name,replace(c,group=8),opts

def check(out,verify):
    full=[]
    sums=[]
    for condition,name,c,opts in plans():
        rows=mix.parse_mix(out,condition,name,c,opts)
        full.extend(rows)
        s=session.summarize(c,rows)
        if c.n==17:need(s['writes']==1536 and s['partial_drains']==1,'missing 8-position fence')
        sums.append(s)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print(len(sums),'sessions,',len(full),'steps,',sum(r['final'] for r in full),'TMEM checks')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'capacity')
    a=p.parse_args()
    if a.action=='check':check(a.folder,True)
    else:
        tools()
        out=dest('capacity')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='capacity_') as tmp:
            w=Path(tmp)
            mix.build(w,out,8)
            for trial in plans():mix.run(w,out,*trial)
        check(out,False)
        check(out,True)
