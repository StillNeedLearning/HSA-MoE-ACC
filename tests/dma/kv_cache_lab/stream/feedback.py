"""One physical V endpoint, window-wide adaptive prefetch and a competing reader."""
from common import *
from session import Case,tape,summarize
from analysis import load_int
from bus_stats import quantile
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,checkpoints,vectors,mix,window_batch

# Key, service, delay, pacing, traffic (0=none, 1=spread, 2=trains), tokens.
# The three 17-token runs include a complete group and the single-slot tail.
SHORT=(('short',1,4,0,0,2),('rush',0,96,1,2,2))
PLANS=(('fast',0,4,0,1,2),('burst',0,4,4,2,2),('medium',0,52,8,2,2),
       ('sparse',0,64,4,1,2),('train',0,64,4,2,2),('even',0,96,1,1,2),
       ('rush',0,96,1,2,2),('serve',0,96,0,2,2),('change',0,120,3,2,2),
       ('late',5,96,4,2,2),('periodic',1,4,0,0,17),('slow',5,4,0,0,17),
       ('long',0,96,1,2,17))
def trials(short):
    for name,mode,delay,pace,traffic,n in (SHORT if short else PLANS):
        opts=('fixed','adapt')
        if not short and n==2:opts+=('demand',)
        if not short and name in ('burst','medium','rush','late'):opts+=('blind',)
        for strategy in opts:
            v={'fixed':4,'adapt':5,'demand':0,'blind':5}[strategy]
            c=Case(name+'_'+strategy,n=n,mode=mode,rd=delay,seed=20261223 if mode==5 else 0,
                   p=20 if mode==5 else 0)
            options=dict(wp_mode=v,traffic=traffic,pacing=pace,notell=int(strategy=='blind'))
            yield name,strategy,c,options

def parse(out,c,o,*,light=False):
    log=read(out/(c.key+'.log'))
    need(items(log,'RELEASE')==[dict(route=4)] and items(log,'WINDOW_FEEDBACK')==
         [dict(budget=6 if light else 5,policy=o['wp_mode'],traffic=o['traffic'],pace=o['pacing'],silent=o['notell'])],
         'policy descriptor')
    for key,val in o.items():
        need(re.search(r'-testplusarg "?'+key+'='+str(val)+r'(?:\s|"|$)',log),'option '+key)
    rows,events=checkpoints.observe(out,c,False)
    loads=items(log,'PORT_LOAD')
    guests=items(log,'GUEST')
    count=128 if o['traffic'] else 0
    need(len(loads)==c.n and len(guests)==count*c.n,'fabric trace missing')
    raw=[]
    for i,(s,r) in enumerate(zip(loads,rows)):
        data=guests[i*count:(i+1)*count]
        need((s['t'],s['ticks'],s['guest_beats'])==(c.first+i,r['read'],count*16) and
             ((0<s['peak']<=8) if count else s['peak']==s['a_waits']==0) and
             0<=s['excluded']<=min(s['hungry'],count*16) and
             (not o['notell'] or not s['excluded']) and 0<=s['extra_max']<=64 and
             0<=s['area']<=s['ticks']*s['extra_max'] and 0<=s['max_lead']<=4 and
             (o['wp_mode']==5 or s['max_lead']==o['wp_mode'] and s['changes']==0),
             'illegal prefetch or fabric credits '+str(s))
        if o['wp_mode']==0:need(s['area']==r['early']==0,'demand read crossed command')
        for j,x in enumerate(data):
            when=32+(48*j if o['traffic']==1 else 384*(j//8))
            need((x['t'],x['n'],x['release'])==(c.first+i,j,when) and
                 x['ar']>=when and s['ticks']>x['last']>=x['ar']+c.rd+15 and
                 (not j or x['ar']>data[j-1]['ar'] and x['last']>=data[j-1]['last']+16),
                 'invalid second client timing')
            raw.append(dict(name=c.name,**x,queue=x['ar']-when,completion=x['last']-when))
        r.update(**o,peer_max=s['peak'],peer_beats=s['guest_beats'],waits=s['a_waits'],area=s['area'],
                 spec=s['extra_max'],adjustments=s['changes'],lead=s['max_lead'],excluded=s['excluded'],
                 empty=s['hungry'],p95=quantile([x['last']-x['release'] for x in data],.95) or 0)
    if o['wp_mode']==4 and not count:
        if c.n==17:
            ref='m1' if c.mode==1 else 'm5_s20261223'
            prior=[r for r in load_int(SAVED/'window_batch/steps.csv') if r['name']==ref and r['group']==16]
            need(len(prior)==c.n and all(a[k]==b[k] for a,b in zip(rows,prior)
                 for k in ('t','total','ack','update','read','drain','peakbuf','peakbus','stall','starve')),
                 'fixed window control differs from previous design')
        else:need(sum(x['total'] for x in rows)==22073,'two-step control')
    return rows,events,raw

def execute(stage,out,case,*,light=False):
    name,s,c,o=case
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as td:
        j=Path(td)
        shutil.copytree(stage/'xsim.dir/stream',j/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,j/f.name)
        vectors.make(j,c.first,c.n,c.q,False)
        if c.mode>=2:(j/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        try:simulate(j,dict(**c.options,**window_batch.opts(4),sabotage=0,damage=0,**o),seconds=7200)
        finally:
            if (j/'run.log').is_file():shutil.copyfile(j/'run.log',out/(c.key+'.log'))
    rows,_,raw=parse(out,c,o,light=light)
    print(c.name,sum(r['total'] for r in rows),'cycles, peer P95',quantile([x['completion'] for x in raw],.95),flush=True)

def check(out,verify=True,short=False):
    steps=[];other=[];sessions=[];bundles={};pairs=[];records=[]
    for key,name,c,o in trials(short):
        rows,ev,raw=parse(out,c,o)
        other.extend(raw);steps.extend(rows)
        records.extend(ev)
        p=[r['completion'] for r in raw]
        s=summarize(c,rows)
        s.update(condition=key,strategy=name,rd=c.rd,**o,
                 extra_bytes=f"{16*sum(t['area'] for t in rows)/s['read']:.3f}",
                 peer_bytes=len(p)*256,peer_p50=quantile(p,.50) or 0,peer_p95=quantile(p,.95) or 0,
                 peer_p99=quantile(p,.99) or 0,peer_max=max(p,default=0),
                 withheld=sum(t['excluded'] for t in rows),peak_queue=max(t['peer_max'] for t in rows))
        sessions.append(s)
        bundles.setdefault(key,{})[name]=s
    for key,by in bundles.items():
        a=by['adapt'];f=by['fixed']
        for b in by.values():
            need(all(a[k]==b[k] for k in ('n','first','q','seed','prob','mode','group','rd','pacing','traffic',
                 'peer_bytes','v','writes')),'unpaired client workload')
        get=lambda l,k:by[l][k] if l in by else 'na'
        pairs.append(dict(condition=key,n=a['n'],mode=a['mode'],delay=a['rd'],pace=a['pacing'],traffic=a['traffic'],
                   demand=get('demand','cycles'),fixed=f['cycles'],adaptive=a['cycles'],silent=get('blind','cycles'),
                   extra_pct=f"{100*(a['cycles']/f['cycles']-1):.5f}",fixed_max=f['slowest'],adaptive_max=a['slowest'],
                   demand_p95=get('demand','peer_p95'),fixed_p95=f['peer_p95'],adaptive_p95=a['peer_p95'],
                   silent_p95=get('blind','peer_p95'),fixed_bytes=f['extra_bytes'],adaptive_bytes=a['extra_bytes'],
                   p95_difference=a['peer_p95']-f['peer_p95']))
    need((len(sessions),len(steps),len(other))==((4,8,512) if short else (40,170,13056)),
         'schedule coverage '+str((len(sessions),len(steps),len(other))))
    if not short:need(any(s['withheld']>0 for s in sessions if s['strategy']=='adapt'),'unexercised feedback')
    for fn,values in (('steps',steps),('trace',records),('sessions',sessions),('pairs',pairs),('other',other)):
        report(out/(fn+'.csv'),values,verify)
    print(csv_text(pairs),flush=True)

def run(out,jobs,short,resume):
    pending=[]
    for row in trials(short):
        _,_,c,o=row
        if resume and (out/(c.key+'.log')).exists():parse(out,c,o)
        else:pending.append(row)
    if pending:
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='feedback_') as td:
            stage=Path(td)
            mix.build(stage,out,16,owner=True,window=True,assembled=True,route=3,interleaved=True,
                      endpoint=6,linked=True,release=True,feedback=True)
            with ThreadPoolExecutor(jobs) as pool:
                tasks=[pool.submit(execute,stage,out,row) for row in pending]
                try:
                    for t in as_completed(tasks):t.result()
                except Exception:
                    for t in tasks:t.cancel()
                    raise
    check(out,False,short)
    check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','resume','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=2)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'feedback')
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('feedback_demo' if short else 'feedback')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and out.name.startswith(
             'stream_feedback_demo_' if short else 'stream_feedback_'),'use original run')
        run(out,a.jobs,short,a.action=='resume')
