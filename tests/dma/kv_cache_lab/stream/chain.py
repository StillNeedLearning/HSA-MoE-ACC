"""Overlap the next V segment with the current MM, keeping one upstream MXU."""
from common import *
from concurrent.futures import ThreadPoolExecutor,as_completed
from session import Case,tape,trio,sources,summarize
from qst import QUANT,parse_qst
import vectors,argparse

def cases(demo=False):
    if demo:
        yield from trio(Case('quick',n=1))
        return
    for mode in (1,5,0,4):
        title=f'm{mode}' if mode<4 else f'm{mode}_s20261223'
        yield from trio(Case(title,mode=mode,p=20 if mode>=4 else 0,seed=20261223 if mode>=4 else 0))
    for start in (253,510):
        yield from trio(Case(f'wrap{start}',first=start,n=min(5,513-start),mode=5,p=35,seed=20261227))

def build(stage,out):
    prefix=stage/'source'
    prefix.mkdir()
    top=prefix/'tb_stream.sv'
    top.write_text(chr(96)+'define WITH_QST\n'+chr(96)+'define WITH_CHAIN\n'+read(HERE/'tb_stream.sv'),encoding='ascii')
    for name in ('qfront.svh','read_chain.svh'): shutil.copyfile(HERE/name,stage/name)
    compile_sim(stage,sources()[:-1]+[QUANT,HERE/'window_issue.sv',top],'tb_stream')
    for f in ('compile.log','elab.log'): shutil.copyfile(stage/f,out/f)

def parse_chain(out,c):
    rows=parse_qst(out,c)
    log=read(out/(c.key+'.log'))
    events=items(log,'CHAIN')
    minimum=0 if items(log,'WINDOW_FEEDBACK') else 1
    need(len(events)==c.n,'missing chain')
    for e,r in zip(events,rows):
        need(e['t']==r['t'] and e['reads']==512 and minimum<=e['early']<=512 and
              e['reserved']<=(256 if c.v==2 else 128) and 0<=e['ready']<=(7 if c.v==2 else 3),
              'incorrect reservation')
        r.update(early=e['early'],ready=e['ready'],first_sum=e['first_sum'],reserved=e['reserved'])
    return rows

def check_denied(log):
    need('EXPECTED_DENIED_NO_AR' in log and re.search('(?im)^fatal:',log) and 'STEP ' not in log
         and 'ALL PASS' not in log,'unauthorized prefetch check')

def run(stage,out,c,deny=False):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as temp:
        w=Path(temp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'): shutil.copyfile(f,w/f.name)
        vectors.make(w,c.first,c.n,c.q,False)
        if c.mode>=2: (w/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        log=simulate(w,dict(**c.options,probe=0,authorized=int(not deny)))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
        if deny:
            check_denied(log)
            return
    rows=parse_chain(out,c)
    print(c.key,len(rows),'PASS',sum(r['total'] for r in rows),'cycles',rows[0]['ready'],'ready boundaries',flush=True)

def check(out,verify,demo=False):
    check_denied(read(out/'denied_v2.log'))
    full=[]
    sums=[]
    for c in cases(demo):
        rows=parse_chain(out,c)
        s=summarize(c,rows)
        s.update(ready=sum(r['ready'] for r in rows),transition_count=c.n*(7 if c.v==2 else 3),
                 early_bursts=sum(r['early'] for r in rows),first_sum=sum(r['first_sum'] for r in rows))
        full.extend(rows)
        sums.append(s)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print(len(sums),'sessions;',len(full),'steps;',sum(x['final'] for x in full),'TMEM checks')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('run','demo','check'),default='check')
    p.add_argument('--jobs',type=int,choices=range(1,6),default=2)
    p.add_argument('--folder',type=Path,default=SAVED/'chain')
    args=p.parse_args()
    if args.action=='check':
        check(args.folder,True)
        return
    tools()
    demo=args.action=='demo'
    out=dest('chain_demo' if demo else 'chain')
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='chain_') as tmp:
        stage=Path(tmp)
        build(stage,out)
        run(stage,out,Case('denied',v=2,n=1),True)
        with ThreadPoolExecutor(args.jobs) as pool:
            tasks=[pool.submit(run,stage,out,c) for c in cases(demo)]
            try:
                for task in as_completed(tasks): task.result()
            except Exception:
                for task in tasks: task.cancel()
                raise
    check(out,False,demo)
    check(out,True,demo)
if __name__=='__main__':main()
