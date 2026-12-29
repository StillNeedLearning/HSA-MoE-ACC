"""Does one to four bursts of extra storage close the rolling/dual gap?"""
from common import *
from session import Case,summarize
from analysis import load_int
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,whole,endpoint

# One-burst, two-burst, four-burst and two direct controls. Same read
# credits and up to four bursts of address lookahead in every treatment.
DESIGNS={'tiny16':(1,16),'tiny32':(1,32),'tiny64':(1,64),'roll':(1,0),'dual':(0,0)}
def cases(key,short=False):
    def one(label,first=256,mode=5,p=20,seed=20261223,n=1,rd=4):
        return Case(key+'_'+label,v=2,first=first,mode=mode,p=p,seed=seed,n=n,rd=rd)
    if short:
        yield one('one')
        return
    yield one('steady',mode=0,p=0,seed=0)
    yield one('repeat',mode=1,p=0,seed=0)
    yield one('slow',n=17)
    yield one('wrap',first=510,n=3,p=35,seed=20261227)
    yield one('later',first=480,n=17,p=35,seed=20261225)
    yield one('latency',n=2,rd=96,seed=20261226)

def parse(out,key,c):
    roll,depth=DESIGNS[key]
    data=endpoint.parse(out,'b4' if roll else 'b8',c,depth)
    log=read(out/(c.key+'.log'))
    need(items(log,'INGRESS')==([dict(slots=depth,width=128)]*3 if depth else [])
         and items(log,'DIRECT_LINK')==[dict(qst=1,bus=1,mxu=1)],'incomplete direct ingress setup')
    stat=items(log,'ELASTIC')
    reader=items(log,'READER')
    need(len(stat)==len(reader)==c.n,'queue instrumentation')
    for x,r,marks in zip(stat,data,reader):
        need(r['t']==x['t'] and 0<x['core']<=(256 if roll else 512) and x['queue']==depth and
             0<=x['peak']<=depth and bool(x['peak'])==bool(depth) and
             x['core']<=r['peakbuf']<=x['core']+x['peak']+1 and x['peak']<=x['area']<=x['peak']*r['read']
             and r['reserved']<=(320 if roll else 576) and 0<=marks['holds']<=r['stall'] and
             r['final']==2048 and r['ack']==32,'bad queue occupancy '+str(x))
        r.update(spare=depth,core_peak=x['core'],in_peak=x['peak'],in_area=x['area'],blocked=marks['holds'])
    return data

def tile_test(out,key):
    roll,depth=DESIGNS[key]
    if not depth:return []
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='queue_tile_') as td:
        stage=Path(td)
        compile_sim(stage,[HERE/'tile_transpose.sv',HERE/'tb_tile.sv'],'tb_tile',
                    dict(ROLL=roll,EARLY=1,INGRESS=depth))
        for name in ('compile.log','elab.log'):shutil.copyfile(stage/name,out/('tile_'+name))
        simulate(stage,{})
        shutil.copyfile(stage/'run.log',out/'tile.log')
    return check_tile(out,key)

def check_tile(out,key):
    _,depth=DESIGNS[key]
    if not depth:return []
    log=read(out/'tile.log')
    log_pass(log,key)
    data=items(log,'TILE')
    need(items(log,'INGRESS')==[dict(slots=depth,width=128)] and len(data)==3,'missing tile test')
    for j,r in enumerate(data):
        n=96 if j==1 else 32
        need((r['roll'],r['early'],r['seq'],r['tiles'],r['words'])==(1,1,j,n,n*256)
             and r['peak']<=257+depth and r['simultaneous']>0 and
             (r['stalls']>0)==bool(j) and (j!=0 or r['first']==18),'tile check')
    return [dict(design=key,**r) for r in data]

def check(out,verify=True,short=False,baseline=None):
    tiles=[];sessions=[];steps=[];comparisons=[];by={}
    for key,(roll,depth) in DESIGNS.items():
        if short and key!='tiny16':continue
        d=out/key
        tiles.extend(check_tile(d,key))
        for c in cases(key,short):
            data=parse(d,key,c)
            label=c.name.split('_')[-1]
            rows=[]
            for r in data:
                selected={m:r[m] for m in ('name','t','variant','group','banks','mode','q','seed','prob','rd',
                        'update','read','drain','total','final','ack','aw','idle','scales','peakbus','peakbuf',
                        'reserved','first','stall','starve','spare','core_peak','in_peak','in_area','blocked')}
                rows.append(dict(condition=label,design=key,**selected))
            steps.extend(rows)
            s=summarize(c,data)
            s.update(design=key,condition=label,rd=c.rd,spare=depth,logical_bytes=(256*(2-roll)+depth)*16,
                     blocked=sum(x['blocked'] for x in rows),peak=max(x['peakbuf'] for x in rows),
                     peak_queue=max(x['in_peak'] for x in rows),peak_ar=max(x['peakbus'] for x in rows),
                     extra_avg=f"{16*sum(x['in_area'] for x in rows)/s['read']:.3f}")
            sessions.append(s)
            by.setdefault(label,{})[key]=s
    if not short:
        controls=load_int((baseline or SAVED/'endpoint')/'steps.csv')
        for label,g in by.items():
            a=g['roll'];b=g['dual']
            for key,r in g.items():
                need(all(a[k]==r[k] for k in ('n','first','prob','seed','mode','rd','q','group','writes')),
                     'mismatched treatment')
                need(r['writes']==32*r['n'] and r['peak_ar']<=8,'workload accounting')
            if label in ('repeat','slow','wrap'):
                for path,key in (('b4','roll'),('b8','dual')):
                    name=path+'_'+dict(repeat='m1',slow='m5',wrap='wrap')[label]
                    expected=[x for x in controls if x['name']==name][:a['n']]
                    got=[x for x in steps if x['design']==key and x['condition']==label]
                    need(len(expected)==len(got) and all(x[k]==y[k] for x,y in zip(expected,got)
                        for k in ('t','mode','seed','prob','total','read','update','final','ack')),
                        'direct control mismatch '+name)
            comparisons.append(dict(condition=label,n=a['n'],mode=a['mode'],prob=a['prob'],seed=a['seed'],
                  rd=a['rd'],**{k:g[k]['cycles'] for k in ('roll','tiny16','tiny32','tiny64','dual')},
                  **{k+'_max':v['slowest'] for k,v in g.items()},
                  **{k+'_blocked':v['blocked'] for k,v in g.items()}))
        need((len(tiles),len(sessions),len(steps))==(9,30,205),'queue coverage')
        report(out/'pairs.csv',comparisons,verify)
        print(csv_text(comparisons))
    for fn,data in (('tiles',tiles),('sessions',sessions),('steps',steps)):report(out/(fn+'.csv'),data,verify)

def run(out,short,jobs,resume,baseline):
    for key,(roll,depth) in DESIGNS.items():
        if short and key!='tiny16':continue
        d=out/key
        d.mkdir(exist_ok=resume)
        if resume and (d/'tile.log').is_file():check_tile(d,key)
        else:tile_test(d,key)
        todo=[]
        for c in cases(key,short):
            if resume and (d/(c.key+'.log')).exists():parse(d,key,c)
            else:todo.append(c)
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='elastic_') as td:
            w=Path(td)/'reader'
            whole.build(w,d,key,roll,1,linear=True,extra=4,reader=True,endpoint=True,ingress=depth,linked=True)
            with ThreadPoolExecutor(jobs) as pool:
                tasks={pool.submit(endpoint.execute,w,d,'b4' if roll else 'b8',c,0,depth):c for c in todo}
                try:
                    for t in as_completed(tasks):
                        t.result();parse(d,key,tasks[t])
                except Exception:
                    for t in tasks:t.cancel()
                    raise
    check(out,False,short,baseline)
    check(out,True,short,baseline)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','resume','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--baseline',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=2)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'ingress',baseline=a.baseline)
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('ingress_demo' if short else 'ingress')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and out.name.startswith(
             'stream_ingress_demo_' if short else 'stream_ingress_'),'use original run')
        run(out,short,a.jobs,a.action=='resume',a.baseline)
