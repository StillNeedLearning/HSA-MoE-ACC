"""Place each pair of B16 half-windows next to one another in DDR."""
from common import *
from session import Case,tape,summarize
from analysis import load_int,pct,threshold
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,whole,layout

CONFIG=('linear',1,1)
def movement():
    for c in layout.cases():
        if c[0]<4 or (c[2]==20 and c[3]==20261223):yield c

def tests(short=False):
    if short:
        yield Case('short',v=2,n=1),16
        return
    for mode in (1,5,0,4):
        yield Case(f'linear_m{mode}',v=2,mode=mode,seed=20261223 if mode>=4 else 0,
                   p=20 if mode>=4 else 0),16
    for start in (253,510):
        yield Case(f'linear_wrap{start}',v=2,first=start,n=min(5,513-start),mode=5,seed=20261227,p=35),16

def migration_run(out,cases=None):
    out.mkdir()
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='seqmove_') as td:
        work=Path(td)
        d=work/'source'
        d.mkdir()
        top=d/'tb_layout.sv'
        top.write_text(chr(96)+'define CONTIGUOUS_GROUP\n'+read(HERE/top.name),encoding='ascii')
        compile_sim(work,[LAB/'rtl/otpu_axi_rs.sv',HERE/'layout_tile.sv',top],'tb_layout')
        for f in ('compile.log','elab.log'):shutil.copyfile(work/f,out/f)
        shutil.copyfile(LAB/'data/incoming.hex',work/'incoming.hex')
        for c in (movement() if cases is None else cases):
            m,delay,p,s=c
            (work/'pause.hex').write_text(tape(p or 20,s or 20261223,65536),encoding='ascii',newline='\n')
            simulate(work,dict(mode=m,delay=delay))
            shutil.copyfile(work/'run.log',layout.casepath(out,c))
            print(layout.parse(out,c),flush=True)

def check(out,verify,paired,short=False):
    whole.check_denied(read(out/'denied_v2.log'))
    charges={}
    for c in movement():
        need(items(read(layout.casepath(out/'migration',c)),'CONTIGUOUS')==
             [dict(tiles=32,bytes=131072)],'unexpected address mapping')
        r=layout.parse(out/'migration',c)
        charges[r['mode']]=r
    report(out/'migrations.csv',list(charges.values()),verify)
    full=[]
    sums=[]
    for c,j in tests(short):
        rows=whole.parse_whole(out,CONFIG,c,j)
        need(all(x['changes']==x['gap_cycles']==x['acc']==0 for x in rows),'non-sequential access')
        r=summarize(c,rows)
        r.update(nonseq=0,penalty=j,ready=sum(x['ready'] for x in rows),acc=0)
        full.extend(rows);sums.append(r)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print(len(full),'steps,',sum(x['final'] for x in full),'TMEM checks, no nonsequential AR')
    if not paired:return
    # Reuse only runs with identical conditions, read schedule and arithmetic.
    history=load_int(SAVED/'whole/steps.csv')
    chains={(r['name'],r['v']):r for r in load_int(SAVED/'chain/sessions.csv')}
    pairs=[]
    for r in sums:
        if r['n']!=17:continue
        mode=r['mode']
        key=f'm{mode}' if mode<4 else f'm{mode}_s20261223'
        base=[x for x in history if x['name']==f'rolling_m{mode}']
        trial=[x for x in full if x['name']==r['name']]
        need(len(base)==len(trial)==17,'missing tiled baseline')
        for a,b in zip(base,trial):
            need(all(a[k]==b[k] for k in ('t','mode','seed','prob','q','update','read','total','first',
                    'peakbuf','peakbus','stall','compute','final','aw','ack')),'unexplained zero-gap difference')
        f,b,w=[chains[key,v] for v in (4,2,6)]
        cost=charges[mode]
        need((cost['prob'],cost['seed'])==(r['prob'],r['seed']),'unmatched transfer')
        n=r['cycles']
        pairs.append(dict(mode=mode,fifo=f['cycles'],half_b=b['cycles'],wc=w['cycles'],
             linear=n,slowest=r['slowest'],linear_no_gap_equivalent=1,
             saved_over_fifo=f"{pct(f['cycles'],n):.5f}",saved_over_wc=f"{pct(w['cycles'],n):.5f}",
             move=cost['to_B'],round_trip=cost['round_trip'],after_move=n+cost['to_B'],
             beats_fifo_after=threshold(cost['to_B'],f['cycles']-n,17),
             beats_wc_after=threshold(cost['to_B'],w['cycles']-n,17)))
    need(len(pairs)==4 and len(full)==76,'sequential sweep size')
    report(out/'pairs.csv',pairs,verify)
    print('PASS: 68 matched zero-gap steps, 8 wrap steps and 4 migration regimes')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','compare','demo'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'sequential')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action in ('compare','check'):check(a.folder,a.action=='check',True)
    else:
        tools()
        short=a.action=='demo'
        out=dest('seqdemo' if short else 'sequential')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='sequential_') as tmp:
            stage=Path(tmp)/'linear'
            whole.build(stage,out,*CONFIG,linear=True)
            whole.run(stage,out,CONFIG,Case('denied',v=2,n=1),0,True)
            with ThreadPoolExecutor(a.jobs) as pool:
                jobs=[pool.submit(whole.run,stage,out,CONFIG,c,j) for c,j in tests(short)]
                try:
                    for fut in as_completed(jobs):fut.result()
                except Exception:
                    for fut in jobs:fut.cancel()
                    raise
        migration_run(out/'migration')
        paired=not short and (SAVED/'whole/steps.csv').exists()
        check(out,False,paired,short)
        check(out,True,paired,short)
