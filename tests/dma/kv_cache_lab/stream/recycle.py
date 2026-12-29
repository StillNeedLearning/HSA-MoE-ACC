"""Use a read already in progress to retire a 64-byte beat of WC data.

This prototype requires an exclusive native 128-byte B port and a reserved
window. Every valid read is checked before that row's write can issue.
Run with native.py's closest controls, or price them later with 'score'.
"""
from common import *
from native import Setup,Trial
from analysis import load_int
from concurrent.futures import ThreadPoolExecutor,as_completed
from functools import partial
import native,argparse

def cases(short=False):
    a=Trial('wc16')
    b=Trial('wc16','late',rd=64,wr=24,gate=1)
    c=Trial('wc16','wrap',first=510,n=3,rd=64,wr=24,gate=1)
    if short:
        yield Setup('default'),64,[Trial('wc16',n=2),c]
        return
    checks=[Trial('wc16','err'+str(i),n=1,damage=i) for i in (1,2,3,4)]
    # Four 16-byte lanes in each of the four 64-byte physical sub-blocks.
    # Two full windows of earlier tokens are available through position 512.
    lanes=[Trial('wc16','lane'+str(k),first=256+k*16+(k*7%16),n=1,
                 rd=37,wr=31,gate=1) for k in range(16)]
    yield Setup('default'),64,[a,b,c]+checks+lanes
    yield Setup('default'),32,[a,b,c]
    yield Setup('default'),8,[a,b,c]
    yield Setup('wide',width=4),64,[a,b]
    yield Setup('mask',fill=0),64,[a,b]

def parse(d,config,c,depth):
    r=native.parse(d,config,c,True)
    lines=items(read(d/(c.name+'.log')),'RECYCLE')
    need(len(lines)==sum(x['flush'] for x in r),'reuse events')
    if c.damage:return []
    by={row['t']:row for row in lines}
    for x in r:
        if not x['flush']:
            x.update(peak=0,reserved=0,blocked=0,busy=0,from_last=0)
            continue
        y=by[x['t']]
        need(y['writes']==x['w_v']==512 and y['depth']==depth and
             0<y['peak']<=y['issued']<=depth and y['blocked']>=0 and y['busy']>=0 and
             y['release']==x['total'] and x['update']<y['last']<x['total']-c.wr and
             not x['r_v'] and x['reqs']==4 and (y['issued']==depth or y['blocked']==0),
             'unsafe or incorrectly counted reuse '+str(y))
        x.update(peak=y['peak'],reserved=y['issued'],blocked=y['blocked'],busy=y['busy'],
                 from_last=y['release']-y['last'])
    return r

def folder(config,depth):return config.label+str(depth)

def check(out,verify=True,short=False):
    steps=[];sessions=[];faults=[];lanes=set()
    native.report(out/'source.csv',native.provenance(),verify)
    for q,depth,trials in cases(short):
        d=out/folder(q,depth)
        for f in ('compile.log','elab.log'):
            s=read(d/f)
            need('ERROR:' not in s and ('analyzing module native_reuse' in s if f=='compile.log'
                 else 'Built simulation snapshot' in s),'recycle simulation build')
        for c in trials:
            rows=parse(d,q,c,depth)
            if c.damage:
                a=next(line.split('Fatal: ')[-1]for line in read(d/(c.name+'.log')).splitlines()
                    if line.startswith('Fatal: '))
                faults.append(dict(case=c.name,damage=c.damage,observed=a))
                continue
            context=dict(setup=q.label,condition=c.condition,depth=depth,first=c.first,n=c.n,width=q.width,
                         fill=q.fill,rd=c.rd,wr=c.wr,gate=c.gate)
            if c.condition.startswith('lane'):lanes.add((c.first%256)//16)
            steps.extend(dict(**context,**r) for r in rows)
            totals={k:sum(x[k] for x in rows) for k in
                    ('total','update','read','drain','w_v','r_v','w_s','r_s','blocked','busy','scan','forwarded','stale')}
            sessions.append(dict(**context,**totals,peak=max(x['peak'] for x in rows),
                 reserved=max(x['reserved'] for x in rows),max_step=max(x['total'] for x in rows),
                 min_wait=min(x['from_last'] for x in rows if x['flush'])))
    need((len(steps),len(sessions),len(faults))==((5,2,0) if short else (195,29,4)),'reuse coverage')
    if not short:need(lanes==set(range(16)) and any(r['blocked'] for r in sessions),'coverage')
    for key,rows in [('steps',steps),('sessions',sessions),('faults',faults)]:
        if rows:report(out/(key+'.csv'),rows,verify)
    print('Checked native B reuse:',len(sessions),'sessions,',len(steps),'steps,',len(faults),'faults',flush=True)

def score(out,verify=True):
    totals=load_int(SAVED/'native/sessions.csv')
    single=load_int(SAVED/'native/steps.csv')
    steps=load_int(out/'steps.csv')
    compare=[]
    for cur in load_int(out/'sessions.csv'):
        condition=cur['condition']
        label=cur['setup']
        if condition.startswith('lane'):continue
        test=folder(Setup(label),cur['depth'])
        src={r['method']:r for r in totals if r['setup']==label and r['condition']==condition}
        old=src['wc16']
        name=condition+'_wc16.hex'
        need((out/test/name).read_bytes()==(SAVED/'native'/label/name).read_bytes(),'final native bytes differ')
        need(all(old[k]==cur[k]for k in ('first','n','rd','wr','gate','width','fill','w_s','r_s',
             'w_v','scan','forwarded','stale')),'unmatched traffic')
        # Before run times have diverged, the update and every non-final
        # scan are exactly the same as the corresponding SW path.
        a=[r for r in single if r['setup']==label and r['method']=='wc16' and r['condition']==condition]
        b=[r for r in steps if r['setup']==label and r['depth']==cur['depth'] and r['condition']==condition]
        need(len(a)==len(b)==cur['n'],'steps')
        for u,v in zip(a,b):
            need(u['update']==v['update'],'update mismatch before writeback')
            if v['flush']:break
            need(u['read']==v['read'] and u['total']==v['total'],'interior steps diverge')
        x,y=old['total'],cur['total']
        compare.append(dict(setup=label,condition=condition,depth=cur['depth'],n=cur['n'],
          column=src['column']['total'],grouped_raw=src['grouped']['total'],original_wc=x,reuse=y,
          wc_max=old['worst'],reuse_max=cur['max_step'],saved=x-y,pct=f"{100*(x-y)/x:.4f}",
          update_delta=cur['update']-old['update'],read_delta=cur['read']-old['read'],
          drain_delta=cur['drain']-old['drain'],v_fill_saved=old['r_v']-cur['r_v'],
          v_written=cur['w_v'],blocked=cur['blocked'],busy=cur['busy'],reserved=cur['reserved'],
          peak=cur['peak'],min_wait=cur['min_wait']))
    need(len(compare)==13 and all(r['saved']+r['update_delta']+r['read_delta']+r['drain_delta']==0
         for r in compare),'reuse comparison')
    report(out/'pairs.csv',compare,verify)
    print(csv_text(compare),flush=True)

def run(out,jobs,resume,short):
    for q,depth,trials in cases(short):
        d=out/folder(q,depth);d.mkdir(exist_ok=resume)
        todo=[]
        for c in trials:
            if resume and (d/(c.name+'.log')).exists() and (
               (d/(c.name+'.hex')).exists() or c.damage):parse(d,q,c,depth)
            else:todo.append(c)
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='reuse_') as td:
            w=Path(td);native.build(w,d,q,depth)
            with ThreadPoolExecutor(jobs) as pool:
                futures=[pool.submit(native.execute,w,d,q,c,partial(parse,depth=depth)) for c in todo]
                try:
                    for f in as_completed(futures):f.result()
                except Exception:
                    for f in futures:f.cancel()
                    raise
    check(out,False,short);check(out,True,short)
    if not short and (SAVED/'native/sessions.csv').exists():score(out,False);score(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','demo','run','resume','score'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':
        d=a.folder or SAVED/'recycle'
        check(d);score(d)
    else:
        short=a.action=='demo'
        if a.action!='score':tools()
        out=a.folder if a.action in ('resume','score') else dest('recycle_demo' if short else 'recycle')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and
            re.fullmatch(('stream_recycle_demo_' if short else 'stream_recycle_')+r'\d{8}_\d{6}_\d+',out.name),
            'use the original reuse run folder')
        if a.action=='score':
            check(out);score(out,False);score(out)
        else:run(out,a.jobs,a.action=='resume',short)
