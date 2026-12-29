"""Separate queue depth from SW input width in 17 delayed native steps.

No MXU. The exact same retained V image, scales, reader and two channels
are checked as in native.py. Every new command stream is replayed with
an independent gather timer and a model of both physical write queues.
"""
from common import *
from analysis import load_int
import argparse,native,native_gather

def cases():
    trials=next(t for g,t in native.cases(False) if g.label=='small')
    for width,depth in [(1,8),(1,16),(4,4),(4,8),(4,16)]:
        yield native.Setup(f'width{width}_q{depth}',width=width,depth=depth),trials

def check(out,verify=True):
    curves=[];steps=[];gathers=[];splits=[];all_totals={}
    archive=SAVED/'native'
    old=load_int(archive/'sessions.csv')
    for setup in ('small','default','wide'):
        for s in old:
            if s['setup']==setup and s['condition']=='late':
                all_totals[s['width'],s['depth'],s['method']]=s
    report(out/'source.csv',native.provenance(),verify)
    for cfg,tests in cases():
        d=out/cfg.label
        for fn in ('compile.log','elab.log'):
            raw=read(d/fn)
            need('ERROR:' not in raw and ('analyzing module tb_native' in raw if fn=='compile.log'
                 else 'Built simulation snapshot' in raw),'queue experiment build')
        for c in tests:
            data=native.parse(d,cfg,c)
            actual,extra=native_gather.replay(d,c,cfg.depth,cfg.width)
            ident=dict(width=cfg.width,depth=cfg.depth)
            gathers.extend(dict(**ident,**x)for x in actual.values())
            splits.extend(dict(**ident,**x)for x in extra)
            steps.extend(dict(**ident,method=c.method,**x)for x in data)
            totals={k:sum(x[k] for x in data) for k in ('total','update','read','drain','r_v','w_v','codes')}
            need(len(data)==17 and totals['r_v']==totals['w_v'] and
                 (d/(c.name+'.hex')).read_bytes()==(archive/'default'/(c.name+'.hex')).read_bytes(),
                 'bytes changed with wait times')
            all_totals[cfg.width,cfg.depth,c.method]=dict(**ident,**totals,rd=c.rd,wr=c.wr,gate=c.gate,
                  first=c.first,n=c.n,method=c.method,setup=cfg.label,worst=max(x['total'] for x in data))
    for width in (1,4):
        for depth in (4,8,16,32):
            for method in native.METHODS[:3]:
                r=all_totals[width,depth,method]
                ref=all_totals[width,32,method]
                need((r['n'],r['first'],r['gate'],r['rd'],r['wr'])==(17,256,1,64,24)
                  and r['codes']==ref['codes'] and r['r_v']==r['w_v'] and r['w_v']>=ref['w_v'],
                  'inconsistent queue comparison')
                curves.append(dict(width_bytes=4*width,queue=depth,method=method,
                   source=r['setup'],total=r['total'],update=r['update'],read=r['read'],drain=r['drain'],
                   worst=r['worst'],sw_v=r['codes'],physical_v=r['w_v'],extra=r['w_v']-ref['w_v'],
                   gap_vs_32=r['total']-ref['total'],cycles_vs_32=f"{100*(r['total']/ref['total']-1):.4f}"))
    need(len(steps)==len(gathers)==255 and len(curves)==24 and all(s['gap']>=5 for s in splits),
         'native queue coverage')
    for fn,rows in [('steps',steps),('gather',gathers),('pairs',curves),('splits',splits)]:
        if rows:report(out/(fn+'.csv'),rows,verify)
    print(csv_text(curves),flush=True)

def run(out,resume):
    for cfg,tests in cases():
        d=out/cfg.label;d.mkdir(exist_ok=resume)
        todo=[]
        for c in tests:
            if resume and all((d/(c.name+ext)).exists() for ext in ('.hex','.log','_traffic.csv')):
                native.parse(d,cfg,c)
            else:todo.append(c)
        if todo:
            with tempfile.TemporaryDirectory(dir=get_cache(),prefix='sw_queue_') as td:
                w=Path(td);native.build(w,d,cfg)
                for c in todo:native.execute(w,d,cfg,c)
    check(out,False);check(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','resume'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'native_queues')
    else:
        tools()
        out=a.folder if a.action=='resume' else dest('native_queues')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and
             re.fullmatch(r'stream_native_queues_\d{8}_\d{6}_\d+',out.name),'use original native queue run')
        run(out,a.action=='resume')
