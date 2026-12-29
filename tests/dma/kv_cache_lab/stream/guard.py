"""Exercise a hardware completion guard with actual V QST and MXU requests."""
from common import *
from session import Case,tape,sources,summarize
from qst import QUANT,parse_qst
import vectors,argparse

REASONS=('draft','layer','slot','head','scale_error','busy')

def build(stage,out):
    prefix=stage/'source'
    prefix.mkdir()
    top=prefix/'tb_stream.sv'
    top.write_text(chr(96)+'define WITH_QST\n'+chr(96)+'define WITH_GUARD\n'+read(HERE/'tb_stream.sv'),encoding='ascii')
    for name in ('qfront.svh','guard_bind.svh'):shutil.copyfile(HERE/name,stage/name)
    compile_sim(stage,sources()[:-1]+[QUANT,HERE/'qst_guard.sv',top],'tb_stream')
    for f in ('compile.log','elab.log'):shutil.copyfile(stage/f,out/f)

def trials(short):
    yield Case('pair',n=2)
    if short:return
    yield Case('m1')
    yield Case('wrap253',first=253,n=5,mode=5,p=35,seed=20261227)
    yield Case('wrap510',first=510,n=3,mode=5,p=35,seed=20261227)
    yield Case('forced',first=271,n=5,fence=2,mode=5,seed=20261226,p=20)

def check_refusal(log,i):
    need(f'EXPECTED_GUARD_REFUSAL reason={i} public=0 reads=0' in log and
         'ALL PASS' not in log and 'STEP ' not in log and re.search('(?im)^fatal:',log),'guard missed reason '+str(i)+'\n'+log[-1200:])

def inspect(out,c):
    rows=parse_qst(out,c)
    trace=items(read(out/(c.key+'.log')),'GUARD')
    need(len(rows)==len(trace),'no guard markers')
    for tx,r in zip(trace,rows):
        need(tx==dict(t=r['t'],starts=4,private_done=4,reads=512,visible=1,external=r['idle']),'early completion')
        r.update(private_done=4,visible=1,read_bursts=512)
    return rows

def test(stage,out,c,reason=0):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as temp:
        w=Path(temp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,w/f.name)
        vectors.make(w,c.first,c.n,c.q,False)
        if c.mode>=2: (w/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        log=simulate(w,dict(**c.options,probe=0,guardcase=reason))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
    if reason:
        check_refusal(log,reason)
        print('Refused',REASONS[reason-1],flush=True)
    else:
        rows=inspect(out,c)
        print(c.key,len(rows),'steps,',sum(r['total'] for r in rows),'cycles',flush=True)

def check(out,verify,short=False,compare=False):
    full=[]
    sums=[]
    for i,reason in enumerate(REASONS,1):
        check_refusal(read(out/(reason+'_v6.log')),i)
    for c in trials(short):
        rows=inspect(out,c)
        if compare and c.name not in ('pair','forced'):
            before=parse_qst(SAVED/'qst',c)
            for x,y in zip(before,rows):
                need(all(x[k]==y[k] for k in x),'guard changed a result')
        full.extend(rows)
        sums.append(summarize(c,rows))
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print('Guard:',len(full),'steps;',len(REASONS),'expected refusals,',sum(r['private_done'] for r in full),'head completions')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','demo'),nargs='?',default='check')
    p.add_argument('--folder',type=Path,default=SAVED/'guard')
    a=p.parse_args()
    if a.action=='check':
        check(a.folder,True,False,True)
        return
    tools()
    short=a.action=='demo'
    out=dest('guard_demo' if short else 'guard')
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='guard_') as tmp:
        stage=Path(tmp)
        build(stage,out)
        for i,reason in enumerate(REASONS,1):
            test(stage,out,Case(reason,n=1),i)
        for c in trials(short):
            test(stage,out,c)
    check(out,False,short)
    check(out,True,short)
if __name__=='__main__':main()
