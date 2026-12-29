"""Bidirectional choice for original V storage with mandatory publication.

Existing AXI fixture, four first-transaction samples per active step. The
service file drives only the memory model and external veto inputs. No
reformat or unconfirmed tokens are allowed. Every non-final reassessment
pays two ticks including on abstention, invalid sampling or no owner change.
"""
from common import *
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor
from response import Sweep
from analysis import load_int
import argparse,runtime,layout_advisor,vectors,handoff,mix,window_batch

ROUTES=('wc','once','fifo','each','guard','both')
VETO_LOST=256
VETO_LOCK=512
BAD=1024

@dataclass(frozen=True)
class Run(Sweep):
    series:tuple=()
    @property
    def scenario(self):return self.name.rsplit('_',1)[0]
    @property
    def env(self):return 'service_'+self.scenario+'.hex'
    def stimulus(self):
        return ''.join(f'{cell:04x}\n'for cell in self.series+(0,)*(144-self.n))

def cases(short=False):
    def batch(name,seq,seed,p=20,routes=ROUTES):
        for r in routes:
            lag=seq[0]&255
            yield r,Run(name+'_'+r,mode=5 if lag==24 else 4,first=256,n=len(seq),
               v=4 if r=='fifo' else 6,lag=lag,p=p,seed=seed,fence=1,series=tuple(seq))
    if short:
        yield from batch('brief',[8,24,8,8],732001,routes=('each','guard','once','wc','fifo'))
        return
    # First reproduce earlier changes with the identical seed and service.
    for start in (8,24):
        yield from batch('change'+str(start),[start]+[32-start]*16,731001)
    # New permission tapes. No switch logic receives the name or delay.
    for i,(name,seq) in enumerate([
            ('fast',[8]*17),('slow',[24]*17),('backforth',[8]*6+[24]*5+[8]*6),
            ('shortfast',[24]*4+[8]+[24]*5+[8]+[24]*6),
            ('shortslow',[8]*4+[24]+[8]*5+[24]+[8]*6),
            ('alternate',[8,24]*8+[8]),
            ('mixed',[8,8,24,24,24,16,8,24,8,8,8,12,24,24,8,8,24]),
            ('outside',[16]*17)]):
        yield from batch(name,seq,732100+i)
    for p in (10,35):
        yield from batch('p'+str(p),[8]*4+[24]*4,732200+p,p,routes=('guard','each','fifo','wc'))
    # The first or second direction is vetoed at the registered decision;
    # a bad sample does not imply a real failed write. The next step retries.
    for why,flag in (('lost',VETO_LOST),('locked',VETO_LOCK),('bad',BAD)):
        yield from batch(why,[8+flag,8,24+flag,24,8],732350,routes=('each',))

def args_for(route,c):
    return dict(**c.options,**window_batch.opts(4),phase=0,damage=0,sabotage=0,router=ROUTES.index(route))

def prep(out,short,write=False,regenerate=False):
    runtime.stimuli(out,short,write=write,regenerate=regenerate,plan=cases)
    for _,c in cases(short):
        p=out/c.env
        if write and not p.exists():p.write_text(c.stimulus(),encoding='ascii',newline='\n')
        need(read(p)==c.stimulus(),'unexpected service or veto sequence')

def execute(w,out,route,c):
    with tempfile.TemporaryDirectory(dir=w,prefix='job_')as td:
        j=Path(td)
        handoff.install(w,j,out/'orig.hex')
        shutil.copyfile(HERE/'qst.hex',j/'qst.hex')
        vectors.make(j,c.first,c.n,c.q,False)
        shutil.copyfile(out/runtime.trace(c),j/'pause.hex')
        shutil.copyfile(out/c.env,j/'service.hex')
        try:
            raw=simulate(j,args_for(route,c),seconds=14400)
            log_pass(raw,c.name)
        finally:
            if (j/'run.log').is_file():shutil.copyfile(j/'run.log',out/(c.key+'.log'))
        shutil.copyfile(j/'after.hex',out/(c.key+'.hex'))
    print(c.name,items(raw,'SESSION'),items(raw,'ROUTER'),flush=True)

def launch(out,short,workers,resume):
    prep(out,short,True)
    pending=[]
    for route,c in cases(short):
        if resume and (out/(c.key+'.hex')).exists():
            inspect(out,route,c)
        else:pending.append((route,c))
    if pending:
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='live_')as td:
            w=Path(td)
            mix.build(w,out,16,owner=True,window=True,assembled=True,route=3,interleaved=True,endpoint=6,
               linked=True,release=True,handoff=True,pressure='recheck')
            with ThreadPoolExecutor(workers) as pool:
                layout_advisor.wait_all(pool,[pool.submit(execute,w,out,r,c)for r,c in pending])

def analyze_scales(stamps,c,t,start,stop,rows):
    previous=start-1
    elapsed=[]
    for h in range(4):
        selected=[x for x in stamps if x['t']==t and x['h']==h]
        a,w,b=([x['tick']for x in selected if x[k]]for k in ('a','w','b'))
        need(len(a)==len(w)==len(b)==1 and len(selected)==2+(a!=w) and
             previous<min(*a,*w)<=max(*a,*w)<b[0]<stop,'unpaired scale signals')
        previous=b[0]
        delta=b[0]-max(*a,*w)
        rows.append(dict(name=c.name,t=t,h=h,aw=a[0],w=w[0],b=b[0],delay=delta))
        elapsed.append(delta)
    return min(elapsed),max(elapsed)

def decide(route,v,total,lo,hi,prior,flags):
    # Reconstruction from recorded handshakes and current timing only.
    in_band=185004<=total*16<195718 if v==6 else 11400<=total<=13100
    bad=int(bool(flags&BAD))
    allow=int(not flags&(VETO_LOST|VETO_LOCK))
    suggestion={9:1,25:2}.get(lo,0) if in_band and lo==hi and not bad else 0
    require_two=route=='both' or (route=='guard' and suggestion==1)
    decision=suggestion if not require_two or suggestion==prior else 0
    change=int(bool(allow and (v,decision) in ((4,2),(6,1))))
    return decision,allow,change,bad,suggestion if allow else 0

def inspect(out,route,c,locked=False):
    raw=read(out/(c.key+'.log'))
    log_pass(raw,c.name)
    for k,v in args_for(route,c).items():
        need(f'-testplusarg {k}={v} ' in raw,'not the requested case: '+k)
    for k,row in [('STEP_CHOICE',dict(rule=ROUTES.index(route))),('REGISTERED_WINDOW',dict(version=3)),
                  ('RELEASE',dict(route=6 if locked and 'strict' in out.name else 5 if locked else 4)),('DIRECT_LINK',dict(qst=1,bus=1,mxu=1)),
                  ('IMPORTED',dict(words=8192,first=256,phase=0,b=0))]:
        need(items(raw,k)==[row],'wrong recheck setup '+k)
    groups=[items(raw,k)for k in ('STEP','QTRACE','ENDPOINT','ASSEMBLED','PUBLIC')]
    need(all(len(g)==c.n for g in groups),'missing step or fence')
    stamp=items(raw,'SCALE_TAP'); changes=items(raw,'CHANGE')
    need(all(x['tick']<y['tick']for x,y in zip(stamp,stamp[1:])),'unsorted observations')
    metrics=[];samples=[];decisions=[];wc=[]
    clock=cost=prior=swaps=0
    current=c.v
    for i,(x,q,e,a,pub) in enumerate(zip(*groups)):
        t=c.first+i
        work=c.series[i]
        observing=route not in ('wc','fifo') and (route!='once' or i==0)
        paid=2 if observing and i+1<c.n else 0
        merge=current==6
        if merge:wc.append(t)
        need(x['variant']==current and x['t']==t and x['q']==4 and x['group']==16 and x['banks']==4 and
             x['delay']==work&255 and x['rd']==4 and x['mode']==c.mode and x['credit']==8 and
             x['final']==x['compute']==2048 and not x['acc'] and x['aw']==x['ack']==512 and
             x['idle']==1 and x['forwarded']==512*merge and (merge or not x['stale']) and
             x['total']==x['read']+x['update']+x['drain'],'bad V or MXU step '+str(x))
        need(q['t']==t and q['direct']==512*(not merge) and q['local']==32*merge and
             q['scales']==4 and q['elapsed']==x['update'],'wrong QST stride')
        need(t==e['t']==a['t'] and e['base']==a['base']==0x23450100 and e['mode']==current and
             e['starts']==4 and e['visible']==e['published']==1 and e['pauses']==q['freezes'] and
             e['accepted']==q['direct']+q['local']+4 and e['aw']==e['w']==e['b']==516 and
             a['aw']==a['b']==512*merge and e['ar']==a['ar']==512 and
             e['received']==e['sent']==a['received']==a['sent']==8192,'incomplete publication')
        need(pub==dict(t=t,route=current,paid=cost,cycles=clock+x['total']),'decision cost or publication')
        if observing:
            lo,hi=analyze_scales(stamp,c,t,clock,clock+x['update'],samples)
            need(lo==hi==(work&255)+1,'fixture delay differs from measured response')
        new=current
        if paid:
            action,allow,change,bad,prior=decide(route,current,x['total'],lo,hi,prior,work)
            expected=dict(t=t,seen=x['total'],low=lo,high=hi,remaining=c.n-i-1,
                          choice=action,allowed=allow,accepted=change,invalid=bad)
            need(changes[len(decisions)]==expected,'unexpected recommendation '+str((expected,c.name)))
            if change:new=10-current
            decisions.append(dict(name=c.name,was=current,**expected,now=new))
            swaps+=change
        clock+=paid+x['total'];cost+=paid
        metrics.append(dict(name=c.name,policy=route,seed=c.seed,prob=c.p,scales=4,**x,
                 local_beats=q['local'],direct=q['direct'],decision=paid,through=clock,next_owner=new))
        current=new
    need(len(stamp)==sum(2+(q['aw']!=q['w'])for q in samples) and len(decisions)==len(changes),'extra samples')
    need(items(raw,'GUARD')==[dict(t=t,starts=4,private_done=4,reads=512,visible=1,external=1)for t in wc]
          and items(raw,'STACK')==[dict(t=t,inputs=8192,outputs=8192,writes=512,replies=512)for t in wc]
          and items(raw,'OWNER')==[dict(t=t,starts=1,commits=1,publish=1)for t in wc] and
          [z['t']for z in items(raw,'SCAN')]==wc,'WC visibility records')
    need(items(raw,'ROUTER')==[dict(final=current,paid=cost,checks=len(decisions),changed=swaps)] and
          items(raw,'EXPORTED')==[dict(words=8192,next=c.first+c.n,phase=clock,b=0)] and
          items(raw,'SESSION')==[dict(cycles=clock,tokens=c.n)] and clock<=c.size,'wrong final cost')
    handoff.verify_image(out/(c.key+'.hex'),c.first+c.n,False)
    row=dict(name=c.name,scenario=c.scenario,policy=route,seed=c.seed,prob=c.p,n=c.n,cycles=clock,
          paid=cost,switches=swaps,decisions=len(decisions),wc_steps=len(wc),fifo_steps=c.n-len(wc),
          slowest=max(x['total']+x['decision']for x in metrics),final_words=c.n*2048,
          owners=''.join('W' if x['variant']==6 else 'F'for x in metrics))
    return row,metrics,samples,decisions

def check(out,verify=True,short=False,regenerate=False):
    prep(out,short,regenerate=regenerate)
    for name,expected in [('compile.log','analyzing module step_choice'),('elab.log','Built simulation snapshot')]:
        log=read(out/name)
        need(expected in log and 'ERROR:' not in log,'recheck build')
    sessions=[];steps=[];observations=[];decisions=[];by={};copies={};pairs=[]
    for r,c in cases(short):
        x,y,z,u=inspect(out,r,c)
        sessions.append(x);steps.extend(y);observations.extend(z);decisions.extend(u)
        peers=by.setdefault(c.scenario,{})
        need(r not in peers,'duplicate condition')
        peers[r]=(x,y,u)
        h=digest(out/(c.key+'.hex'))
        need(copies.setdefault(c.scenario,h)==h,'unmatched final image')
    need((len(sessions),len(steps),len(observations),len(decisions))==
         ((5,20,36,7)if short else(71,1099,2268,530)),'live decision coverage')
    for label,g in by.items():
        if label in ('lost','locked','bad'):
            x,y,u=g['each']
            need(x['owners']=='WWFFW' and [e['accepted']for e in u]==[0,1,0,1] and
                 [e['invalid']for e in u]==[int(label=='bad'),0]*2 and
                 [e['allowed']for e in u]==[int(label=='bad'),1]*2,'no bidirectional veto or recovery')
            continue
        base={r:x[0]['cycles']for r,x in g.items()}
        fixed=min(base['wc'],base['fifo'])
        for r,(row,track,_) in g.items():
            need([v['delay']for v in track]==[v['delay']for v in g['wc'][1]] and
                 all(row[k]==g['wc'][0][k]for k in ('seed','prob','n','final_words')) and
                 (r=='fifo' or track[0]['total']==g['wc'][1][0]['total']),'different case history')
        if label in ('p10','p35','outside'):
            need(g['guard'][0]['switches']==g['each'][0]['switches']==0 and
                 all(q['choice']==0 for q in g['each'][2]),'out-of-band switch')
        if label=='alternate':
            need(g['each'][0]['switches']==16 and g['guard'][0]['switches']==0,'oscillation not exercised')
        row=dict(scenario=label,seed=g['wc'][0]['seed'],n=g['wc'][0]['n'],
                 **{r:base.get(r,'na')for r in ROUTES},best_fixed=fixed,
                 guard_saved_fixed=fixed-base['guard'],guard_saved_each=base['each']-base['guard'],
                 guard_saved_once=base['once']-base['guard']if 'once'in g else 'na',
                 guard_switches=g['guard'][0]['switches'],each_switches=g['each'][0]['switches'],
                 guard_peak=g['guard'][0]['slowest'],each_peak=g['each'][0]['slowest'])
        pairs.append(row)
    records=[('sessions',sessions),('steps',steps),('samples',observations),('decisions',decisions),('pairs',pairs)]
    if not short:
        old=load_int(SAVED/'early/steps.csv')
        replay=[]
        for label in ('change8','change24'):
            for route,prior in [('fifo','fifo'),('wc','wc'),('once','auto')]:
                ref=[row for row in old if row['name']==label+'_'+prior]
                new=by[label][route][1]
                cols=[k for k in ref[0]if k not in ('name','route','decision','through')]
                # early.py charges the decision to the following step.
                # Here we charge it just after the boundary we sampled.
                # Compare every *publication* tick and the shifted charge.
                need(len(ref)==len(new)==17 and all(x[k]==y[k]for x,y in zip(ref,new)for k in cols) and
                     all(x['through']==y['through']-y['decision']for x,y in zip(ref,new)) and
                     [x['decision']for x in ref]+[0]==[0]+[y['decision']for y in new],
                     'old replay '+label+route)
                replay.append(dict(name=label,route=route,steps=len(new),fields=len(cols),publications=17,
                                   cycles=new[-1]['through']))
        records.append(('replay',replay))
    for name,rows in records:report(out/(name+'.csv'),rows,verify)
    print(csv_text(pairs),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('run','resume','demo','check','score'))
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    d=a.folder if a.action in ('resume','score','check') else dest('recheck_demo' if a.action=='demo' else 'recheck')
    if a.action=='check':
        d=d or SAVED/'recheck'
        check(d,short=d.name.startswith('stream_recheck_demo_'),regenerate=True)
    else:
        need(d and d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             r'stream_recheck_(?:demo_)?\d{8}_\d{6}_\d+',d.name),'specify the original recheck directory')
        short=d.name.startswith('stream_recheck_demo_')
        if a.action!='score':
            tools();launch(d,short,a.jobs,a.action=='resume')
        check(d,False,short,True);check(d,True,short)
