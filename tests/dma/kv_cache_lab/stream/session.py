"""Test sessions with the real MXU. Use 'run --suite demo' for a short replay."""
from common import *
from dataclasses import dataclass,replace
from concurrent.futures import ThreadPoolExecutor,as_completed
from functools import lru_cache
from reference import record
import random,argparse,math
import vectors

CORE='otpu_pkg otpu_fp otpu_fpipe otpu_tech_ram otpu_tech_dsp otpu_axi_rs otpu_tmem otpu_actram otpu_mxu vpath'.split()
VARS=(4,2,6)
SUITES=('demo','calibration','paired','policy','corners')

@dataclass(frozen=True)
class Case:
    name:str
    v:int=6
    mode:int=1
    p:int=0
    seed:int=0
    n:int=17
    first:int=256
    q:int=4
    fixed:int=0
    group:int=16
    banks:int=4
    fence:int=0
    credit:int=8
    rd:int=4
    @property
    def delay(self): return 24 if self.mode in (3,5) else 8
    @property
    def size(self): return min(1048576,32768*self.n) if self.mode>=4 else 32768
    @property
    def key(self): return f'{self.name}_v{self.v}'
    @property
    def options(self):
        return dict(first=self.first,n=self.n,q=self.q,mode=self.mode,variant=self.v,delay=self.delay,
                    rd=self.rd,fence=self.fence,credit=self.credit,tape=self.size)
    @property
    def config(self): return (self.group,self.banks)

def trio(case):
    for v in VARS: yield replace(case,v=v)

def cases(suite):
    if suite=='demo':
        yield from trio(Case('short',n=2))
    elif suite=='calibration':
        for m in range(4):
            yield from trio(Case(f'legacy_m{m}',mode=m,p=20 if m>=2 else 0,seed=20261223 if m>=2 else 0,n=1,q=1,fixed=1))
        for m in (0,1):
            yield from trio(Case(f'm{m}',mode=m))
    elif suite=='paired':
        for p in (20,10,35):
            for seed in range(20261223,20261228):
                for m in (4,5):
                    yield from trio(Case(f'p{p}_s{seed}_m{m}',mode=m,p=p,seed=seed))
    elif suite=='policy':
        for m in (1,5):
            base=Case(f'm{m}',mode=m,p=20 if m==5 else 0,seed=20261223 if m==5 else 0)
            for g,b in ((4,4),(8,4),(16,1),(16,8)):
                yield replace(base,name=f'm{m}_g{g}b{b}',group=g,banks=b)
            for f in (1,2,4,8):
                yield replace(base,name=f'm{m}_f{f}',fence=f)
    elif suite=='corners':
        for t,n in ((0,3),(253,17),(495,18)):
            yield from trio(Case(f't{t}',mode=4,p=20,seed=20261225,first=t,n=n))
        for m in (1,5):
            yield from trio(Case(f'single_m{m}',mode=m,p=20 if m==5 else 0,seed=20261223 if m==5 else 0,n=1))
    else: raise ValueError(suite)

@lru_cache(18)
def tape(p,seed,n):
    rng=random.Random(seed)
    data=''.join('%02x\n'%record(rng,p) for i in range(n))
    if p==20 and seed==20261223:
        need(data.startswith(read(LAB/'data/pause.hex')),'B9 replay changed')
    return data

def sources():
    need(read(LAB/'results/depth/k1/fifo4k.sv')==fifo_source(6),'FIFO must be 1 KiB')
    return [LAB/'rtl'/(n+'.sv') for n in CORE]+[LAB/'results/depth/k1/fifo4k.sv',HERE/'vcombine.sv',HERE/'tb_stream.sv']

def build(stage,config,out):
    g,b=config
    stage.mkdir()
    compile_sim(stage,sources(),'tb_stream',dict(GROUP=g,BANKS=b))
    for f in ('compile.log','elab.log'): shutil.copyfile(stage/f,out/(stage.name+'_'+f))
    return stage

def run(case,stage,out):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as temp:
        w=Path(temp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        shutil.copyfile(LAB/'data/incoming.hex',w/'incoming.hex')
        vectors.make(w,case.first,case.n,case.q,case.fixed)
        if case.mode>=2: (w/'pause.hex').write_text(tape(case.p,case.seed,case.size),encoding='ascii',newline='\n')
        simulate(w,case.options)
        shutil.copyfile(w/'run.log',out/(case.key+'.log'))
    rows=parse(out,case)
    print(case.key,len(rows),'PASS,',sum(x['total'] for x in rows),'cycles',flush=True)
    return rows

def parse(out,c,quantized_source=False,whole=False,*,dims=16):
    need(dims==16 or (dims in (4,8) and c.v==2 and whole and quantized_source),'bad subgroup')
    log=read(out/(c.key+'.log'))
    log_pass(log,c.key)
    # Validate the actual simulator invocation along with the printed counters.
    for k,v in c.options.items():
        need(re.search(r'-testplusarg "?'+k+'='+str(v)+r'(?:\s|"|$)',log),c.key+': '+k)
    sess,=items(log,'SESSION')
    rows=items(log,'STEP')
    need(len(rows)==c.n and sess==dict(cycles=sum(r['total'] for r in rows),tokens=c.n),c.key+' session')
    for i,r in enumerate(rows):
        t=c.first+i
        wc=c.v==6
        fence=wc and (i==c.n-1 or (t+1)%c.group==0 or (c.fence and (i+1)%c.fence==0))
        nw=(512 if fence else 0) if wc else (512//dims if c.v==2 else 512)
        need([r[f] for f in ('t','variant','mode','q','delay','rd','credit','group','banks')]==
             [t,c.v,c.mode,c.q,c.delay,c.rd,c.credit,c.group,c.banks],c.key+' metadata')
        need(r['total']==r['update']+r['read']+r['drain'] and
             r['ack']==r['aw']==nw and r['final']==512*c.q and
             r['acc']==(r['final'] if c.v==2 and not whole else 0) and
             r['compute']==(1024 if c.q==1 else 2048) and r['idle']==int(bool(nw)) and
             (r['drain']>0)==bool(fence) and 0<r['peakbus']<=c.credit and
             r['peakbuf']<=((513 if whole else 257) if c.v==2 else (65 if wc else 64)) and
             r['forwarded']==(512 if wc else 0) and r['stale']<=r['forwarded'] and
             (quantized_source or not wc or r['update']==512//c.banks),c.key+' bad counts '+str(r))
        r.update(name=c.name,prob=c.p,seed=c.seed,fence=c.fence)
    if c.fixed and c.v in (2,4):
        base=list(csv.DictReader((LAB/'results/cycles.csv').open(encoding='ascii')))
        old,=[x for x in base if x['suite']=='baseline' and int(x['credit'])==8 and int(x['mode'])==c.mode and int(x['variant'])==c.v]
        for k in ('total','read','first','compute','stall','starve','peakbuf','peakbus','final'):
            need(rows[0][k]==int(old[k]),f'legacy replay {c.key} {k}')
    return rows

def summarize(c,rows):
    total=sum(r['total'] for r in rows)
    partial=0
    pending=0
    for r in rows:
        pending+=1
        if r['ack']:
            if c.v==6 and pending<c.group: partial+=1
            pending=0
    need(not pending,'no tail drain')
    return dict(name=c.name,v=c.v,q=c.q,n=c.n,first=c.first,mode=c.mode,prob=c.p,seed=c.seed,
                group=c.group,banks=c.banks,fence=c.fence,cycles=total,avg=f'{total/c.n:.3f}',
                slowest=max(r['total'] for r in rows),fastest=min(r['total'] for r in rows),
                writes=sum(r['ack'] for r in rows),partial_drains=partial,
                update=sum(r['update'] for r in rows),read=sum(r['read'] for r in rows),
                drain=sum(r['drain'] for r in rows),final_step=rows[-1]['total'],
                forwarded=sum(r['forwarded'] for r in rows),stale=sum(r['stale'] for r in rows))

def check(out,suite,verify):
    full=[]
    sums=[]
    for c in cases(suite):
        rows=parse(out,c)
        full.extend(rows)
        sums.append(summarize(c,rows))
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print(suite,':',len(sums),'sessions,',len(full),'steps,',sum(r['final'] for r in full),'TMEM checks')

def experiment(out,suite,workers):
    jobs=list(cases(suite))
    need(len({c.key for c in jobs})==len(jobs),'case names overlap')
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='sims_') as temp:
        stages={}
        with ThreadPoolExecutor(workers) as pool:
            pending=[]
            for case in jobs:
                config=case.config
                if config not in stages:
                    tag='g%db%d'%config
                    stages[config]=build(Path(temp)/tag,config,out)
                if case.mode>=2: tape(case.p,case.seed,case.size)
                pending.append(pool.submit(run,case,stages[config],out))
            try:
                for p in as_completed(pending): p.result()
            except Exception:
                for p in pending: p.cancel()
                raise
    check(out,suite,False)
    check(out,suite,True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('run','check'))
    p.add_argument('--suite',choices=SUITES+('all',),default='all')
    p.add_argument('--jobs',type=int,choices=range(1,7),default=3)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    vectors.check()
    if a.action=='run': tools()
    for suite in (SUITES if a.suite=='all' else (a.suite,)):
        if a.action=='run': experiment(dest(suite),suite,a.jobs)
        else: check(a.folder or SAVED/suite,suite,True)
if __name__=='__main__': main()
