"""XSim: verify committed V updates, byte masks, stalls, drains and fault handling."""
from common import *
from concurrent.futures import ThreadPoolExecutor
import argparse
CONFIGS=((16,4),(8,4),(4,4),(16,1),(16,8))

def check(folder,g,b,n):
    run=folder/f'g{g}b{b}'
    log=read(run/'sweep.log')
    log_pass(log,run)
    d,=items(log,'SWEEP')
    x,=items(log,'EXTRA')
    count=(n+g-1)//g
    need((d['group'],d['banks'],d['tokens'],d['drains'],d['tail'],d['reads'],d['forwarded'],d['audited'])==
         (g,b,n,count,int(n%g!=0),(n+1)*8192,n*512,count*8192),'sweep count')
    need(0<d['stale']<=d['forwarded'] and x['tokens']==26 and x['errors']==3 and
         x['blocked']>0 and x['split']>0,'coverage')
    neg=read(run/'no_forward.log')
    need('EXPECTED_NO_FORWARD_FAIL word=0' in neg and 'ALL PASS' not in neg and
         re.search('(?i)fatal:',neg),'negative control did not fail at word 0')
    print('PASS',d,'+ extra cases',flush=True)
    return d

def run(folder,g,b,n,interleaved=False):
    out=folder/f'g{g}b{b}'
    out.mkdir()
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='combine_') as p:
        work=Path(p)
        src=HERE/'vcombine.sv'
        if interleaved:
            need(b==4,'four input lanes required for BANK_XOR')
            src=work/'src'/'vcombine.sv'
            src.parent.mkdir()
            src.write_text(chr(96)+'define BANK_XOR\n'+read(HERE/'vcombine.sv'),encoding='ascii')
        compile_sim(work,[src,HERE/'tb_wc.sv'],'tb_wc',dict(GROUP=g,BANKS=b))
        for file in ('compile.log','elab.log'): shutil.copyfile(work/file,out/file)
        shutil.copyfile(LAB/'data/incoming.hex',work/'incoming.hex')
        for neg,name in ((1,'no_forward'),(0,'sweep')):
            log=simulate(work,dict(count=n,negative=neg),3600)
            shutil.copyfile(work/'run.log',out/(name+'.log'))
            if neg: need('EXPECTED_NO_FORWARD_FAIL word=0' in log,'unexpected control result\n'+log[-800:])
            else: log_pass(log,out)
    return check(folder,g,b,n)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run','smoke'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=range(1,6),default=2)
    p.add_argument('--folder',type=Path,default=SAVED/'unit')
    args=p.parse_args()
    if args.action=='check':
        report(args.folder/'sweep.csv',[check(args.folder,g,b,513) for g,b in CONFIGS],True)
        return
    tools()
    out=dest('unit')
    smoke=args.action=='smoke'
    with ThreadPoolExecutor(args.jobs) as pool:
        tasks=[pool.submit(run,out,g,b,3 if smoke else 513) for g,b in (CONFIGS[:1] if smoke else CONFIGS)]
        report(out/'sweep.csv',[t.result() for t in tasks])
if __name__=='__main__': main()
