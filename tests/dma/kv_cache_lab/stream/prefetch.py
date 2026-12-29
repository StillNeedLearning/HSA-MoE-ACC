"""Read lookahead, keeping one FIFO, 8 admitted rows and identical bus limits."""
from common import *
from session import Case,tape,parse,sources
import vectors,argparse
from concurrent.futures import ThreadPoolExecutor,as_completed

def plans(short=False):
    # (AR delay, consumer, latency profile, memory mode, outstanding cap)
    if short:
        yield from [(4,0,0,0,8),(96,2,0,0,8)]
        return
    for rd in (4,32,64,96,128):
        for pace in (0,1,2,3,4):
            yield rd,pace,0,0,8
    for k in (1,2):
        for pace in (0,2,3):
            yield 96,pace,k,0,8
    for rd in (4,96):
        for mode in (1,4):
            yield rd,0,0,mode,8
    for credit in (1,2,4):
        yield 96,0,0,0,credit

def jobs(short=False):
    for rd,pace,prof,mode,credit in plans(short):
        tag=f'd{rd}_p{pace}_l{prof}_m{mode}_c{credit}'
        for policy in (0,4,5):
            c=Case(tag+f'_a{policy}',v=4,mode=mode,seed=20261223 if mode==4 else 0,
                   p=20 if mode==4 else 0,n=1,rd=rd,credit=credit)
            yield c,dict(policy=policy,pace=pace,latprof=prof)

def build(stage,out,budget=False):
    prefix=stage/'source'
    prefix.mkdir()
    top=prefix/'tb_stream.sv'
    extra=chr(96)+'define BUDGET\n' if budget else ''
    if budget==2: extra=chr(96)+'define FILTER_SLOW\n'
    if budget==4: extra=chr(96)+'define RATE_MEMORY\n'
    if budget==5: extra=chr(96)+'define REFILL\n'
    top.write_text(extra+chr(96)+'define WITH_LOOKAHEAD\n'+read(HERE/'tb_stream.sv'),encoding='ascii')
    shutil.copyfile(HERE/'read_policy.svh',stage/'read_policy.svh')
    compile_sim(stage,sources()[:-1]+[HERE/'lookahead.sv',top],'tb_stream')
    for f in ('compile.log','elab.log'): shutil.copyfile(stage/f,out/f)

def parse_job(out,c,opts,shared=False):
    base,=parse(out,c)
    p,=items(read(out/(c.key+'.log')),'LOOK')
    need([p[k] for k in ('t','policy','pace','profile')]==[c.first,opts['policy'],opts['pace'],opts['latprof']],'wrong plan')
    need(p['cycles']==base['read'] and p['extra']<=64 and p['reserve']<=128 and
         p['maxlead']<=4 and p['posted']<=512 and base['peakbuf']<=64,c.key+' bounds')
    if not p['policy']: need(not p['posted'] and not p['extra'] and not p['area'],'demand prefetch')
    if p['policy']!=5: need(not p['up'] and not p['down'],'fixed policy changed')
    if not shared and c.credit==8 and c.mode in (0,1) and c.rd==4 and p['pace']==0 and not p['policy']:
        need(base['total']==(9200 if c.mode==0 else 11320),'baseline does not match')
    return dict(**base,**{k:v for k,v in p.items() if k!='t'})

def run(stage,out,c,opts):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as temp:
        w=Path(temp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        shutil.copyfile(LAB/'data/incoming.hex',w/'incoming.hex')
        vectors.make(w,c.first,1,c.q,False)
        if c.mode>=2: (w/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        simulate(w,dict(**c.options,**opts))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
    row=parse_job(out,c,opts)
    print(c.key,'PASS',row['read'],'cycles, peak lead',row['maxlead'],flush=True)

def check(out,verify,short):
    rows=[parse_job(out,c,o) for c,o in jobs(short)]
    report(out/'steps.csv',rows,verify)
    pairs=[]
    for i in range(0,len(rows),3):
        a,b,x=rows[i:i+3]
        need(all(r['name'][:-1]==a['name'][:-1] for r in (b,x)),'unpaired record')
        pairs.append(dict(delay=a['rd'],pace=a['pace'],profile=a['profile'],mode=a['mode'],credit=a['credit'],
            demand=a['read'],fixed=b['read'],adaptive=x['read'],gain_pct=f"{100*(a['read']-x['read'])/a['read']:.4f}",
            peak_demand=a['peakbuf'],peak_fixed=b['peakbuf'],peak_adaptive=x['peakbuf'],
            avg_extra_bytes_fixed=f"{b['area']*16/b['read']:.3f}",avg_extra_bytes_adaptive=f"{x['area']*16/x['read']:.3f}",
            peak_extra_bytes_fixed=b['extra']*16,peak_extra_bytes_adaptive=x['extra']*16,
            up=x['up'],down=x['down'],maxlead=x['maxlead']))
    report(out/'pairs.csv',pairs,verify)
    print(len(pairs),'sets;',len(rows),'steps;',sum(x['final'] for x in rows),'TMEM checks')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('run','demo','check'),default='check')
    p.add_argument('--jobs',type=int,choices=range(1,6),default=2)
    p.add_argument('--folder',type=Path,default=SAVED/'prefetch')
    a=p.parse_args()
    if a.action=='check':
        check(a.folder,True,False)
        return
    tools()
    short=a.action=='demo'
    out=dest('lookdemo' if short else 'prefetch')
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='look_') as temp:
        stage=Path(temp)
        build(stage,out)
        with ThreadPoolExecutor(a.jobs) as pool:
            tasks=[pool.submit(run,stage,out,c,opts) for c,opts in jobs(short)]
            try:
                for job in as_completed(tasks): job.result()
            except Exception:
                for job in tasks: job.cancel()
                raise
    check(out,False,short)
    check(out,True,short)
if __name__=='__main__': main()
