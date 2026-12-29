"""Price one layout decision with a live 16-step prefix and two XSim suffixes.

Only the first 16 committed original-layout steps are shown to the advisor.
It is run BEFORE any suffix. The unused branch still runs as a control on
the exact same DDR image. Conditional costs include one decision cycle.
"""
from common import *
from analysis import load_int,pct
from fractions import Fraction
from functools import lru_cache
from session import Case,summarize
from concurrent.futures import ThreadPoolExecutor,as_completed
from dataclasses import replace
import argparse,handoff

# V alone, committed every step. No hidden claim about multi-client V or Qwen.
SERVICE={'smooth':(0,0,0),'periodic':(1,0,0),'slow':(5,20,20261226)}
EXPERIMENTS=(('smooth','smooth','smooth'),('periodic','periodic','periodic'),
             ('slow','slow','slow'),('changed','slow','periodic'))
START=256
OBSERVE=16
LEFT=64
DELAY=1

def case(name,kind,warm=False,moved=False):
    mode,p,seed=SERVICE[kind]
    return Case(name+('_sense' if warm else '_go' if moved else '_stay'),mode=mode,p=p,seed=seed,
                n=OBSERVE if warm else LEFT,v=2 if moved else 6,
                first=START if warm else START+OBSERVE,fence=0 if moved else 1)

@lru_cache(2)
def calibration():
    pilot=[r for r in load_int(SAVED/'cadence/pairs.csv') if r['interval']==1]
    # The completion times of the two random policies can be indistinguishable.
    # Group them, use the smaller per-job saving and the larger copy price.
    names=(('m0',),('m1',),('m4_s20261223','m5_s20261223','m5_s20261224','m5_s20261225'))
    need(len(pilot)==6 and all(x['first']==256 and x['n']==17 for x in pilot),'unexpected pilot data')
    centers=[];fees=[];rows=[]
    for j,group in enumerate(names,1):
        g=[r for r in pilot if r['condition'] in group]
        need(len(g)==len(group),'missing pilot')
        avg=sum(r['wc'] for r in g)*Fraction(OBSERVE,17*len(g))
        low=min(r['wc']-r['b'] for r in g)
        cost=max(r['move_to_b'] for r in g)
        rt=max(r['round_trip'] for r in g)
        need(low>0 and rt==2*cost,'pilot price')
        centers.append(avg)
        fees.append(tuple(17*(x+DELAY)//low+1 for x in (cost,rt)))
        rows.append(dict(profile=j,source='+'.join(group),jobs=len(g),normalized=f'{float(avg):.3f}',
                      min_saving_17=low,copy_max=cost,return_max=rt,one_way=fees[-1][0],two_way=fees[-1][1]))
    a,b,c=centers
    # Nearest center. Reject extrapolation by more than half a class interval.
    cuts=tuple(int(x)+1 for x in ((3*a-b)/2,(a+b)/2,(b+c)/2,(3*c-b)/2))
    for j,r in enumerate(rows):r.update(begin=cuts[j],end_exclusive=cuts[j+1])
    return rows

def expected(values,remaining,options,issue=0):
    total=sum(values)
    valid=len(values)==OBSERVE and min(values,default=0)>0 and issue==0
    grp=next((r for r in calibration() if r['begin']<=total<r['end_exclusive']),None)
    code=grp['profile'] if valid and grp else 0
    price=grp['two_way' if options&128 else 'one_way'] if code else 0
    return dict(ticks=total,valid=int(valid),profile=code,minimum=price,
                move=int(bool(code) and (options&127)==127 and remaining>=price))

def vectors(sensed):
    for key,times in sensed.items():
        for back in (0,1):
            for n in (LEFT,17):
                yield key+('_back' if back else '_one')+'_'+str(n),times,n,127|(back<<7),0
    # Compare every edge and adjacent value, including out-of-range time.
    cuts=sorted(set(x[k] for x in calibration() for k in ('begin','end_exclusive')))
    def spread(total):
        return [total//16+int(i<total%16) for i in range(16)]
    for b in [16,16*65535]+[v+j for v in cuts for j in (-1,0,1)]:
        for n in (0,1,22,23,35,36,44,45,64,71,72,136,137,273,274,65535):
            for flags in (127,255):yield 'threshold',spread(b),n,flags,0
    for back in (0,128):
        for j in range(7):yield 'missing_flag_'+str(j),spread(190400),400,(127^1<<j)|back,0
    for n in (0,1,15,17):yield 'invalid_length',[11900]*n,400,127,0
    yield 'zero_time',[11900]*15+[0],400,127,1
    yield 'conflicting_request',[11900]*16,400,127,2

def gate_check(d,sensed):
    log=read(d/'advisor.log')
    log_pass(log,'layout advice')
    items_observed=items(log,'ADVICE')
    bench=list(vectors(sensed))
    need(len(bench)==len(items_observed)==468+4*len(sensed),'missing advisor vectors')
    answers=[];choices={}
    for i,((name,v,n,options,issue),observed) in enumerate(zip(bench,items_observed)):
        want=expected(v,n,options,issue)
        need(observed==dict(id=i,**want),'threshold mismatch '+str((i,observed,want)))
        item=dict(test=name,remaining=n,options=options,**observed)
        answers.append(item)
        if name.startswith(tuple(k+'_' for k in sensed)):
            choices[name]=item
    need(len(choices)==4*len(sensed) and choices['slow_one_64']['move'] and not choices['slow_back_64']['move']
         and not choices['periodic_one_64']['move'] and choices['smooth_back_64']['move'],
         'unexercised choice')
    return answers,choices

def gate_run(d,sensed):
    bench=list(vectors(sensed))
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='gate_layout_') as td:
        j=Path(td)
        try:
            compile_sim(j,[HERE/'layout_advisor.sv',HERE/'tb_advisor.sv'],'tb_advisor')
            (j/'advisor.txt').write_text(''.join(' '.join(map(str,[n,opt,len(v),issue,*v]))+'\n'
                         for _,v,n,opt,issue in bench),encoding='ascii',newline='\n')
            simulate(j,dict(vectors=len(bench)))
        finally:
            for f,fn in [('compile.log','advisor_compile.log'),('elab.log','advisor_elab.log'),('run.log','advisor.log')]:
                if (j/f).is_file():shutil.copyfile(j/f,d/fn)
    return gate_check(d,sensed)

def observe(d,tag):
    c=case(tag,tag,warm=True)
    q=d/tag
    handoff.verify_image(q/'original.hex',START,False)
    r=handoff.parse_branch(q,c,0)
    need(len(r)==OBSERVE and all(x['idle'] and x['ack']==512 and x['total']<65536 for x in r),
         'advisor needs an already released original image')
    return r

def warm(w,d,tag,resume):
    c=case(tag,tag,warm=True)
    q=d/tag
    q.mkdir(exist_ok=resume)
    if not (q/'original.hex').exists():
        (q/'original.hex').write_text(handoff.image(START,False),encoding='ascii',newline='\n')
    if not resume or not (q/(c.key+'.hex')).exists():handoff.consume(w,q,c,0)
    print(tag,'prefix',sum(x['total'] for x in observe(d,tag)),flush=True)

def suffix(w,d,tag,service,phase,moved,resume):
    c=case(tag,service,moved=moved)
    p=d/tag
    front=handoff.migrate(w,p,c,0,phase) if moved else 0
    offset=phase+front
    if resume and (p/(c.key+'.hex')).exists():r=handoff.parse_branch(p,c,offset)
    else:r=handoff.consume(w,p,c,offset)
    n=sum(x['total'] for x in r)
    back=handoff.migrate(w,p,c,1,offset+n) if moved else 0
    print(tag,'B' if moved else 'keep',phase,front,n,back,flush=True)

def wait_all(pool,tasks):
    try:
        for future in as_completed(tasks):future.result()
    except Exception:
        for future in tasks:future.cancel()
        raise

def run(out,jobs,resume):
    obs=out/'sample';follow=out/'suffix'
    for d in (obs,follow):d.mkdir(exist_ok=resume)
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='decide_') as td:
        w=Path(td)
        handoff.build(w,out)
        with ThreadPoolExecutor(jobs) as pool:
            wait_all(pool,[pool.submit(warm,w,obs,tag,resume) for tag in SERVICE])
            seen={k:[x['total'] for x in observe(obs,k)] for k in SERVICE}
            _,choices=gate_run(out,seen)
            for tag,choice in choices.items():print(tag,choice['move'],flush=True)
            tasks=[]
            for tag,prior,service in EXPERIMENTS:
                # Copy actual bytes from the first 16 steps, not a Python reconstruction.
                p=follow/tag;p.mkdir(exist_ok=resume)
                c=case(prior,prior,warm=True)
                src=obs/prior/(c.key+'.hex')
                if not (p/'original.hex').exists():shutil.copyfile(src,p/'original.hex')
                need((p/'original.hex').read_bytes()==src.read_bytes(),'wrong handoff')
                phase=sum(seen[prior])+DELAY
                proposed=choices[prior+'_one_64']['move']
                for v in (proposed,1-proposed):
                    tasks.append(pool.submit(suffix,w,follow,tag,service,phase,v,resume))
            wait_all(pool,tasks)
    check(out,False)
    check(out,True)

def check(out,verify=True):
    stats=[];events=[];comparisons=[];prefixes=[]
    def include(c,r,phase):
        s=summarize(c,r);stats.append(dict(phase=phase,**s))
        for x in r:
            events.append(dict(phase=phase,**{k:x[k] for k in
                ('name','t','q','variant','group','banks','mode','seed','fence','prob',
                 'update','read','drain','total','aw','ack','idle','scales','final','forwarded')}))
        return s['cycles']
    seen={}
    for name in SERVICE:
        data=observe(out/'sample',name)
        seen[name]=[r['total'] for r in data]
        include(case(name,name,warm=True),data,0)
    answers,choices=gate_check(out,seen)
    old=load_int(SAVED/'handoff/prefixes.csv')
    for tag,prior,service in EXPERIMENTS:
        warm_case=case(prior,prior,warm=True)
        p=out/'suffix'/tag
        orig=out/'sample'/prior/(warm_case.key+'.hex')
        need(orig.read_bytes()==(p/'original.hex').read_bytes(),'different original bytes')
        warm_ticks=sum(seen[prior])
        phase=warm_ticks+DELAY
        stay=case(tag,service)
        alt=case(tag,service,moved=True)
        handoff.verify_image(p/'original.hex',alt.first,False)
        cost=handoff.verify_move(p,alt,0,phase)
        sr=handoff.parse_branch(p,stay,phase)
        ar=handoff.parse_branch(p,alt,cost+phase)
        keep=include(stay,sr,phase)
        body=include(alt,ar,cost+phase)
        back=handoff.verify_move(p,alt,1,cost+phase+body)
        need(read(p/(stay.key+'.hex')).lower()==read(p/'back.hex').lower(),
             'switched and unchanged results differ')
        kc=0;bc=cost;first=0
        for n,(a,b) in enumerate(zip(sr,ar),1):
            need(a['t']==b['t']==START+OBSERVE+n-1 and a['idle']==b['idle']==1,'missing publication')
            kc+=a['total'];bc+=b['total']
            if not first and bc<kc:first=n
            prefixes.append(dict(condition=tag,observed=warm_ticks,n=n,keep=kc,to_b_included=bc,
                              gain=kc-bc,position=a['t']))
        need(kc==keep and bc==body+cost,'prefix totals')
        # Where an independent continuous original run exists, keep it for
        # the additional comparison with no advisor and no decision tick.
        oldname={'periodic':'periodic','slow':'slow_20261226'}.get(tag)
        unchanged=None
        if oldname:
            ref=[r for r in old if r['condition']==oldname]
            need(ref[OBSERVE-1]['wc_every']==warm_ticks,'warm observation not reproducible')
            unchanged=ref[OBSERVE+LEFT-1]['wc_every']
        for restore in (0,1):
            row=choices[prior+('_back' if restore else '_one')+'_'+str(LEFT)]
            result_b=cost+body+(back if restore else 0)
            elapsed=phase+(result_b if row['move'] else keep)
            speed=phase+keep-elapsed
            need(elapsed>=phase+min(result_b,keep),'unattainable advisory cost')
            comparisons.append(dict(condition=tag,restore=restore,observed=warm_ticks,decision=DELAY,
                  profile=row['profile'],remaining=LEFT,minimum=row['minimum'],action='B' if row['move'] else 'keep',
                  keep=keep,forward=cost,body=body,return_if_required=back,b_with_cost=result_b,
                  gain_if_move=keep-result_b,first_win_one_way=first or 'none',chosen_total=elapsed,
                  saved_versus_keep=speed,lost_versus_best=elapsed-(phase+min(result_b,keep)),
                  without_advisor=unchanged if unchanged is not None else 'na',
                  net_vs_no_advisor=unchanged-elapsed if unchanged is not None else 'na',
                  early_stop_17_loss='na' if restore else -prefixes[-LEFT+16]['gain']))
    need((len(stats),len(events),len(prefixes),len(comparisons))==(11,560,256,8),'incomplete suffix comparison')
    for fn,records in (('samples',answers),('calibration',calibration()),('sessions',stats),
                       ('steps',events),('pairs',comparisons),('prefixes',prefixes)):
        report(out/(fn+'.csv'),records,verify)
    print(csv_text(comparisons),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','resume','demo'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'advisor')
    elif a.action=='demo':
        tools()
        out=dest('advisor_demo')
        samples={k:[r['total'] for r in observe(SAVED/'advisor/sample',k)] for k in SERVICE}
        vectors_seen,_=gate_run(out,samples)
        report(out/'samples.csv',vectors_seen)
        need(read(out/'samples.csv')==read(SAVED/'advisor/samples.csv'),'demo differs')
        print(len(vectors_seen),'advisor cases including measured prefixes, no new V runs')
    else:
        tools()
        resume=a.action=='resume'
        out=a.folder if resume else dest('advisor')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and
             re.fullmatch(r'stream_advisor_\d{8}_\d{6}_\d+',out.name),'use original advisor run')
        run(out,a.jobs,resume)
