"""Can two identical WC time histories hide different observed B latency?

Capture real AW/W/B handshakes for the first four scales using the same
QST and direct endpoint as the data audit. The hint is evaluated offline:
it never writes a layout selector or bypasses a publication fence.
"""
from common import *
from session import Case,tape,summarize
from analysis import load_int
from concurrent.futures import ThreadPoolExecutor,as_completed
from dataclasses import replace
import argparse,payload,checkpoints,window_batch,vectors,bus_stats,cadence,layout_advisor as adv

def cases():
    for c in (*cadence.reference(),*cadence.fresh()):
        if c.n==17:yield 'calibration',replace(c,n=1,fence=1)
    for k,m in [('normal',4),('slow',5)]:
        yield 'comparison',Case(k,n=1,mode=m,p=20,seed=20261226,fence=1)
    for p,seed in [(10,731510),(35,731535)]:
        for m in (4,5):
            yield 'stress',Case(f'p{p}_m{m}',n=1,mode=m,p=p,seed=seed,fence=1)

def measure(records,base=payload.BASE):
    # Ordered pairs have one response apiece. Use the later handshake of AW/W,
    # not the first post, and include any wait to accept the response.
    def stream(name):return [r for r in records if r[name+'valid'] and r[name+'ready']]
    a,b,c=map(stream,('aw','w','b'))
    need(len(a)==len(b)==len(c)==4,'expected exactly four completed scale writes')
    for j,(x,y,z) in enumerate(zip(a,b,c)):
        accept=max(x['cycle'],y['cycle'])
        need(x['awaddr']==base+131072+1024*j and x['awlen']==0 and y['wstrb']==15 and
             y['wlast']==1 and z['bresp']==0 and z['cycle']>accept and
             (not j or min(x['cycle'],y['cycle'])>c[j-1]['cycle']),'wrong scale order')
        yield dict(head=j,addr=f"0x{x['awaddr']:08X}",aw=x['cycle'],w=y['cycle'],
                   paired=accept,b=z['cycle'],elapsed=z['cycle']-accept)

def parse(out,c):
    log=read(out/(c.key+'.log'))
    data,trace=checkpoints.observe(out,c,False)
    x,=data
    need(items(log,'PAYLOAD')==[dict(t=256,ticks=x['total'],end_tick=x['total'])] and
         items(log,'RELEASE')==[dict(route=4)] and x['ack']==512 and trace[0]['public']==1,'test version')
    records=list(bus_stats.data_file(out/(c.name+'.csv')))
    _,timing,total=bus_stats.profile(records)
    need(total['cycles']==x['update']==len(records) and total['read_bytes']==0 and
         total['write_enabled_bytes']==16 and total['max_aw']==1 and records[0]['cycle']==0
         and all(r['token']==256 for r in records),'incorrect scale capture boundary')
    samples=list(measure(records))
    expected=list(payload.writes('wc16',256,1,False,payload.BASE))
    written=[r for r in records if r['wvalid'] and r['wready']]
    for s,w,(_,addr,be,value) in zip(samples,written,expected):
        payload.byte_check('scale',256,w,addr,w['wdata'],value,be)
    need(max(s['elapsed'] for s in samples)==timing[-1]['max'],'response latency cross-check')
    return x,samples

def run_one(w,d,c):
    with tempfile.TemporaryDirectory(dir=w,prefix='job_') as td:
        j=Path(td)
        shutil.copytree(w/'xsim.dir/stream',j/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,j/f.name)
        vectors.make(j,c.first,c.n,c.q,False)
        if c.mode>=4:(j/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        try:simulate(j,dict(**c.options,**window_batch.opts(4),sabotage=0,damage=0))
        finally:
            if (j/'run.log').is_file():shutil.copyfile(j/'run.log',d/(c.key+'.log'))
        x,=checkpoints.observe(d,c,False)[0]
        # Check the entire one-step trace and retain just the four complete
        # scale transactions and the intervening idle clocks for this lesson.
        raw=j/'payload.csv'
        records=list(bus_stats.data_file(raw))
        stat,=payload.audit(records,'wc16',payload.BASE,256,1)
        need(stat['cycles']==x['total'] and stat['v_writes']==512,'full capture')
        lines=read(raw).splitlines()
        (d/(c.name+'.csv')).write_text('\n'.join(lines[:1+x['update']])+'\n',encoding='ascii',newline='\n')
    _,s=parse(d,c)
    print(c.name,x['total'],[z['elapsed'] for z in s],flush=True)

def check(out,verify=True):
    steps=[];signals=[];cases_info=[]
    pilots=load_int(SAVED/'cadence/steps.csv')
    for split,c in cases():
        x,samples=parse(out,c)
        phases=[z['elapsed'] for z in samples]
        if split=='calibration':
            prior,=[q for q in pilots if q['name']==c.name+'_f1' and q['t']==256]
            need(all(prior[k]==x[k] for k in ('mode','seed','prob','total','ack','update','read','drain','final')),
                 'pilot did not replay')
        signals.extend(dict(case=c.name,**z) for z in samples)
        steps.append({k:x[k] for k in ('name','variant','q','t','group','banks','mode','prob','seed','rd','delay',
                        'update','read','drain','total','scales','ack','final','idle')})
        cases_info.append(dict(case=c.name,split=split,step=x['total'],update=x['update'],
                               shortest=min(phases),longest=max(phases),samples=len(phases)))
    need((len(steps),len(signals))==(12,48),'probe coverage')
    # Derive a guard band only from the pilot winners for every-step DDR
    # publication. No actual or configured delay is an input to the hint.
    layout={r['condition']:r for r in load_int(SAVED/'cadence/pairs.csv') if r['interval']==1}
    classes={'fifo':[],'keep':[]}
    for m in cases_info:
        k=m['case']
        if m['split']=='calibration' and k.startswith(('m4_','m5_')):
            r=layout[k]
            classes['fifo' if r['fifo']<r['wc'] else 'keep'].append(m['shortest'])
    lo=max(classes['fifo']);hi=min(classes['keep'])
    need(0<lo<hi,'indistinguishable scale latencies in the pilots')
    for r in cases_info:
        r['fast_max']=lo;r['slow_min']=hi
        r['hint']='fifo' if r['shortest']<=lo else 'keep' if r['shortest']>=hi else 'unknown'
        if r['case'] in ('m0','m1') or r['split']=='stress':r['hint']='out_of_scope'
    for k,rows in (('steps',steps),('scales',signals),('profile',cases_info)):
        report(out/(k+'.csv'),rows,verify)
    print(csv_text(cases_info),flush=True)
    return cases_info

def score(d,verify=True):
    # This is an observational replay, with no claim of zero-cost hardware
    # mode changes. Charge any unknown implementation against the margin.
    paired=load_int(SAVED/'fallback/pairs.csv')
    base=load_int(SAVED/'fallback/steps.csv')
    old=load_int(SAVED/'advisor/steps.csv')
    scales={r['case']:r for r in load_int(d/'profile.csv')}
    calibration=[r for r in load_int(SAVED/'cadence/pairs.csv') if r['interval']==1 and
                 r['condition'] in scales and r['condition'].startswith(('m4_','m5_'))]
    rows=[];times={}
    for k in ('normal','slow'):
        sample=scales[k]
        ref=base if k=='normal' else old
        prefix=[x['total'] for x in ref if x['name']==('normal_observe' if k=='normal' else 'slow_sense')]
        need(len(prefix)==16 and sample['step']==prefix[0] and
             adv.expected(prefix,64,127)['profile']==3,'different or uncalibrated prefix')
        times[k]=prefix
        hint=sample['hint']
        need(hint in ('fifo','keep'),'no applicable observed group')
        group=[p for p in calibration if scales[p['condition']]['hint']==hint]
        origin='fifo' if hint=='fifo' else 'wc'
        save=min(r[origin]-r['b'] for r in group)
        for job in [x for x in paired if x['condition']==k]:
            toll=max(r['round_trip' if job['restore'] else 'move_to_b'] for r in group)
            limit=(toll+1)*17//save+1 if save>0 else None
            chosen='B' if limit is not None and 64>=limit else hint
            n=sum(prefix)+job['decision']+job['remaining_'+chosen]
            best=min(job['remaining_fifo'],job['remaining_keep'],job['remaining_B'])+sum(prefix)+1
            need(job['measured']==sum(prefix) and n>=best,'incorrect cost')
            rows.append(dict(condition=k,restore=job['restore'],observed=sum(prefix),shortest=sample['shortest'],
                  original_choice=hint,minimum=limit or 'none',prior=job['chosen'],hint=chosen,
                  what_if=n,margin_vs_prior=job['full_chosen']-n,margin_vs_static_fifo=job['straight_fifo']-n,
                  loss_at_fork=n-best))
    need(times['normal']==times['slow'] and len(rows)==4,'prefix ambiguity must be verified')
    report(d/'decisions.csv',rows,verify)
    print(csv_text(rows),flush=True)

def run(out,jobs,resume):
    tasks=[]
    for _,c in cases():
        if resume and (out/(c.name+'.csv')).exists():parse(out,c)
        else:tasks.append(c)
    if tasks:
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='scale_') as td:
            work=payload.build(Path(td),out,'wc16')
            with ThreadPoolExecutor(jobs) as pool:
                jobs=[pool.submit(run_one,work,out,c) for c in tasks]
                adv.wait_all(pool,jobs)
    check(out,False);check(out)
    if (SAVED/'fallback/pairs.csv').is_file():
        score(out,False);score(out)
    else:print('Probe complete. The optional retrospective score needs the fallback comparisons.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','resume','score','check'),nargs='?',default='check')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':
        d=a.folder or SAVED/'scale_probe'
        check(d);score(d)
    else:
        if a.action!='score':tools()
        out=dest('scale_probe') if a.action=='run' else a.folder
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
            r'stream_scale_probe_\d{8}_\d{6}_\d+',out.name),'use the original run folder')
        if a.action=='score':
            check(out);score(out,False);score(out)
        else:run(out,a.jobs,a.action=='resume')
