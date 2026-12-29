"""Cost of moving a full V cache between the two physical layouts."""
from common import *
from session import tape
import argparse

def cases():
    for mode in (0,1): yield mode,8,0,0
    for p in (10,20,35):
        for seed in range(20261223,20261228):
            for m,d in ((4,8),(5,24)): yield m,d,p,seed

def casepath(out,c):
    return out/('m%d_d%d_p%d_s%d.log'%c)

def parse(out,c):
    m,d,p,s=c
    log=read(casepath(out,c))
    log_pass(log,c)
    rows=items(log,'MOVE')
    need(len(rows)==3,'move count')
    for r,(direction,errors,live) in zip(rows,((0,0,1),(1,0,0),(0,1,0))):
        need(r['mode']==m and r['delay']==d and r['published']==live and r['errors']==errors and
             r['reverse']==direction and r['read']>=8192 and r['write']>=8192 and
             r['total']==r['read']+r['write']+1 and r['bursts']==512,'invalid migration')
    need(rows[0]['total']==rows[2]['total'],'late fault should be on same tape')
    return dict(mode=m,delay=d,prob=p,seed=s,to_B=rows[0]['total'],to_original=rows[1]['total'],
                round_trip=rows[0]['total']+rows[1]['total'],read=rows[0]['read'],write=rows[0]['write'],
                failed_B_held_old=int(rows[2]['published']==0))

def check(out,verify):
    rows=[parse(out,c) for c in cases()]
    report(out/'migrations.csv',rows,verify)
    print(len(rows),'conditions passed both directions and final-response fault test')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('check','run'))
    p.add_argument('--folder',type=Path,default=SAVED/'layout')
    a=p.parse_args()
    if a.action=='check':
        check(a.folder,True)
        return
    tools()
    out=dest('layout')
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='layout_') as temp:
        work=Path(temp)
        compile_sim(work,[LAB/'rtl/otpu_axi_rs.sv',HERE/'layout_tile.sv',HERE/'tb_layout.sv'],'tb_layout')
        for f in ('compile.log','elab.log'): shutil.copyfile(work/f,out/f)
        shutil.copyfile(LAB/'data/incoming.hex',work/'incoming.hex')
        for c in cases():
            m,d,p,s=c
            (work/'pause.hex').write_text(tape(p or 20,s or 20261223,65536),encoding='ascii',newline='\n')
            simulate(work,dict(mode=m,delay=d))
            shutil.copyfile(work/'run.log',casepath(out,c))
            print(parse(out,c),flush=True)
    check(out,False)
    check(out,True)
if __name__=='__main__': main()
