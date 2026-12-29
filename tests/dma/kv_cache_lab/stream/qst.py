"""Drive the actual OpenTPU QST path before the measured MXU test."""
from common import *
from session import Case,trio,tape,parse,summarize,sources
from concurrent.futures import ThreadPoolExecutor,as_completed
import vectors,argparse
QUANT=LAB.parents[2]/'third_party/opentpu/rtl/vpu/otpu_quant.sv'

def suite(short=False):
    if short:
        yield from trio(Case('short',n=2))
        return
    for m in (1,0):
        yield from trio(Case(f'm{m}',mode=m))
    for m in (4,5):
        for seed in (20261223,20261224,20261225):
            yield from trio(Case(f'm{m}_s{seed}',mode=m,p=20,seed=seed))
    for t in (253,510):
        yield from trio(Case(f'wrap{t}',first=t,n=min(5,513-t),mode=5,p=35,seed=20261227))
    for g,b in ((4,4),(8,4),(16,1)):
        yield Case(f'm1_g{g}b{b}',group=g,banks=b)

def build(stage,case,out):
    stage.mkdir()
    prefix=stage/'source'
    prefix.mkdir()
    top=prefix/'tb_stream.sv'
    top.write_text(chr(96)+'define WITH_QST\n'+read(HERE/'tb_stream.sv'),encoding='ascii')
    shutil.copyfile(HERE/'qfront.svh',stage/'qfront.svh')
    compile_sim(stage,sources()[:-1]+[QUANT,top],'tb_stream',dict(GROUP=case.group,BANKS=case.banks))
    for f in ('compile.log','elab.log'): shutil.copyfile(stage/f,out/(stage.name+'_'+f))
    return stage

def verify_probe(log):
    need('EXPECTED_SHARED_IDLE_WAIT head=0 blocked=64 partial=8/32' in log and
          'ALL PASS' not in log and 'STEP ' not in log and re.search('(?im)^fatal:',log),'unexpected idle probe result')

def run(case,stage,out,probe=False):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as temp:
        w=Path(temp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'): shutil.copyfile(f,w/f.name)
        vectors.make(w,case.first,case.n,case.q,False)
        if case.mode>=2: (w/'pause.hex').write_text(tape(case.p,case.seed,case.size),encoding='ascii',newline='\n')
        log=simulate(w,dict(**case.options,probe=int(probe)))
        shutil.copyfile(w/'run.log',out/(case.key+'.log'))
        if probe:
            verify_probe(log)
            print('PASS: expected stall with one shared write idle',flush=True)
            return
    rows=parse_qst(out,case)
    print('QST',case.key,len(rows),'PASS,',sum(x['total'] for x in rows),'cycles',flush=True)

def parse_qst(out,c,whole=False,*,dims=16):
    full=parse(out,c,True,whole,dims=dims)
    log=read(out/(c.key+'.log'))
    traces=items(log,'QTRACE')
    need(len(traces)==len(full) and 'probe=0' in log,'missing QST trace '+c.key)
    for r,trace in zip(full,traces):
        need(trace['t']==r['t'] and trace['scales']==4 and trace['elapsed']==r['update'] and
             trace['direct']=={4:512,2:512//dims,6:0}[c.v] and trace['local']==(32 if c.v==6 else 0),'invalid QST trace')
        r.update(scales=trace['scales'],local_beats=trace['local'],qst_stall=trace['freezes'],head0=trace['head0'])
    return full

def check(out,verify,short=False):
    verify_probe(read(out/'shared_idle_v6.log'))
    full=[]
    sums=[]
    for c in suite(short):
        rows=parse_qst(out,c)
        full.extend(rows)
        s=summarize(c,rows)
        s.update(scale_aw=sum(r['scales'] for r in rows),stall_q=sum(r['qst_stall'] for r in rows))
        sums.append(s)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print('QST:',len(sums),'sessions,',len(full),'steps,',sum(r['final'] for r in full),'TMEM checks')

def experiment(out,workers,short=False):
    jobs=list(suite(short))
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='qst_') as temp:
        stages={}
        with ThreadPoolExecutor(workers) as pool:
            pending=[]
            for c in jobs:
                config=c.config
                if config not in stages:
                    tag='g%db%d'%config
                    stages[config]=build(Path(temp)/tag,c,out)
                    if len(stages)==1: run(Case('shared_idle',n=1),stages[config],out,True)
                if c.mode>=2: tape(c.p,c.seed,c.size)
                pending.append(pool.submit(run,c,stages[config],out))
            try:
                for p in as_completed(pending): p.result()
            except Exception:
                for p in pending: p.cancel()
                raise
    check(out,False,short)
    check(out,True,short)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('run','demo','check'))
    p.add_argument('--jobs',type=int,choices=range(1,6),default=2)
    p.add_argument('--folder',type=Path,default=SAVED/'qst')
    a=p.parse_args()
    vectors.check()
    if a.action=='check':
        check(a.folder,True)
    else:
        tools()
        experiment(dest('qst' if a.action=='run' else 'qstdemo'),a.jobs,a.action=='demo')
if __name__=='__main__': main()
