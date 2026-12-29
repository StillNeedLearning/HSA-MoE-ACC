"""Commit dirty words behind the final ordered read, with measured R/W arbitration."""
from common import *
from session import Case,tape,sources,summarize
from qst import QUANT,parse_qst
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,vectors

def plans(short=False):
    # Key controls: independent R/W, exclusive data port, and read/write switches.
    if short:
        for shared,turn,power in ((0,0,0),(1,4,0),(1,4,3)):
            yield Case(f'demo_s{shared}t{turn}b{power}',n=1),shared,turn,power
        return
    for mode in (1,5):
        for shared,turn,power in ((0,0,0),(1,0,0),(1,4,0),(1,4,3),(1,8,3),(1,4,4),(1,4,5)):
            yield Case(f'm{mode}_s{shared}t{turn}b{power}',mode=mode,n=1,
                      seed=20261223 if mode==5 else 0,p=20 if mode==5 else 0),shared,turn,power
    for mode in (1,5):
        for shared,turn,power in ((0,0,0),(1,4,3)):
            yield Case(f'long_m{mode}_s{shared}t{turn}b{power}',mode=mode,
                       seed=20261223 if mode==5 else 0,p=20 if mode==5 else 0),shared,turn,power
    # Last dirty group is slot column 15, as opposed to 0 or 1 in the main cases.
    yield Case('wrap',first=254,n=4,p=35,mode=5,seed=20261227),1,4,3

def build(stage,out):
    prefix=stage/'source'
    prefix.mkdir()
    top=prefix/'tb_stream.sv'
    top.write_text(chr(96)+'define WITH_QST\n'+chr(96)+'define WITH_SCAN_FLUSH\n'+read(HERE/'tb_stream.sv'),encoding='ascii')
    for name in ('qfront.svh','scan.svh'):shutil.copyfile(HERE/name,stage/name)
    combine=prefix/'vcombine.sv'
    combine.write_text(chr(96)+'define WITH_SCAN_FLUSH\n'+read(HERE/'vcombine.sv'),encoding='ascii')
    compile_sim(stage,sources()[:-2]+[QUANT,combine,HERE/'flush_queue.sv',top],'tb_stream')
    for f in ('compile.log','elab.log'):shutil.copyfile(stage/f,out/f)

def check_fault(log):
    need('EXPECTED_SCAN_B_FAILURE preserved=1 ack=512' in log and re.search('(?im)^fatal:',log)
         and 'ALL PASS' not in log and 'STEP ' not in log,'scan fault test failed\n'+log[-1100:])

def parse_scan(out,c,s,t,b):
    rows=parse_qst(out,c)
    traces=items(read(out/(c.key+'.log')),'SCAN')
    need(len(traces)==sum(r['ack']!=0 for r in rows),'missing flush')
    events={r['t']:r for r in traces}
    for r in rows:
        d=events.get(r['t'],{})
        if r['ack']:
            need((d['shared'],d['turn'],d['logbatch'])==(s,t,b) and
                 d['residual']==r['drain'] and 0<d['peak']<=32 and
                 ((not s and not d['changes']) or (s and not d['simultaneous'] and d['changes']>0)),
                 'unrealistic bus sharing')
        r.update(shared=s,turn=t,batch=1<<b,changes=d.get('changes',0),
                 simultaneous=d.get('simultaneous',0),peak_queue=d.get('peak',0))
    return rows

def run(stage,out,c,s,t,b,inject=0):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as temp:
        w=Path(temp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,w/f.name)
        vectors.make(w,c.first,c.n,c.q,False)
        if c.mode>=2:(w/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        log=simulate(w,dict(**c.options,probe=0,shared=s,turn=t,batch=b,inject=inject))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
        if inject:
            check_fault(log)
            return
    rows=parse_scan(out,c,s,t,b)
    print(c.key,c.n,'PASS, total',sum(r['total'] for r in rows),'last',rows[-1]['total'],flush=True)

def check(out,verify,short=False):
    check_fault(read(out/'bad_b_v6.log'))
    full=[]
    sums=[]
    for c,s,t,b in plans(short):
        rows=parse_scan(out,c,s,t,b)
        d=summarize(c,rows)
        d.update(shared=s,turn=t,batch=1<<b,changes=sum(r['changes'] for r in rows),
                simultaneous=sum(r['simultaneous'] for r in rows),peak_queue=max(r['peak_queue'] for r in rows))
        full.extend(rows)
        sums.append(d)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print(len(sums),'sessions;',len(full),'steps;',sum(x['final'] for x in full),'TMEM checks')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('run','demo','check'),default='check')
    p.add_argument('--jobs',type=int,choices=range(1,6),default=1)
    p.add_argument('--folder',type=Path,default=SAVED/'scan')
    a=p.parse_args()
    if a.action=='check':
        check(a.folder,True)
        return
    tools()
    short=a.action=='demo'
    out=dest('scan_demo' if short else 'scan')
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='scan_') as tmp:
        stage=Path(tmp)
        build(stage,out)
        run(stage,out,Case('bad_b',n=1),1,4,3,1)
        with ThreadPoolExecutor(a.jobs) as pool:
            tasks=[pool.submit(run,stage,out,*plan) for plan in plans(short)]
            try:
                for task in as_completed(tasks):task.result()
            except Exception:
                for task in tasks:task.cancel()
                raise
    check(out,False,short)
    check(out,True,short)
if __name__=='__main__': main()
