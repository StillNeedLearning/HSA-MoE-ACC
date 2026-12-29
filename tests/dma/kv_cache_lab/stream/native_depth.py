"""Isolate native return latency from gate order, service and MM timing.

All runs have ordered dual channels, the same periodic gates, 24 cycles to
write visibility, four disjoint MM commands released as soon as possible,
and 17 positions with a mandatory tail. Only the return delay, data FIFO,
and reservation capacity change within a method. The two queues are distinct.
"""
from common import *
from native_prefetch import Scheduled,Shape
from analysis import load_int,pct
from functools import partial
from concurrent.futures import ThreadPoolExecutor,as_completed
import native,native_prefetch as issue,argparse

LAGS=(32,64,96,120)
DEPTHS=(32,64,128,256,512)
def jobs(brief):
    if brief:
        yield Shape(64,32),[(96,'reuse')]
        yield Shape(128,32),[(96,'reuse')]
        return
    for depth in (64,128,32,256,512):
        methods=('reuse','serial','column') if depth in (64,128) else ('reuse',)
        yield Shape(depth,32),[(lag,m)for lag in LAGS for m in methods]
    for reserve in (64,128):
        for depth in (64,128,256):
            yield Shape(depth,reserve),[(lag,'reuse') for lag in (64,96,120)]

def config(rd,path,brief):
    return Scheduled('column' if path=='column' else 'wc16',f'r{rd}_{path}',rd=rd,wr=24,
                     n=2 if brief else 17,gate=1,sched=2)

def parse(out,shape,rd,path,brief):
    c=config(rd,path,brief)
    d=out/shape.label
    session,steps,heads,end=issue.detail(d,shape,'r'+str(rd),path,2,trial=c)
    for row in [session,*steps]:
        row['reserve']=shape.reserve
    for k,v in {**c.options,'join_reads':int(path=='reuse')}.items():
        need(f'-testplusarg {k}={v} ' in read(d/(c.name+'.log')),'missing options '+k)
    return session,steps,end

def check(out,verify=True,brief=False):
    report(out/'source.csv',native.provenance(),verify)
    data={}; steps=[]; sessions=[];images=set()
    for shape,tasks in jobs(brief):
        for f,match in [('compile.log','analyzing module otpu_mxu'),('elab.log','Built simulation snapshot')]:
            log=read(out/shape.label/f)
            need(match in log and 'ERROR:' not in log,'missing build '+shape.label)
        for rd,path in tasks:
            s,rows,end=parse(out,shape,rd,path,brief)
            key=(shape.depth,shape.reserve,rd,path)
            need(key not in data and len(rows)==s['n'] and s['mx_reads']==s['mx_returns']==s['n']*1024
                 and s['final']==s['n']*2048,'incomplete sweep')
            data[key]=(s,rows);steps.extend(rows);sessions.append(s);images.add(end)
    need(len(images)==1 and len(sessions)==(2 if brief else 54) and len(steps)==(4 if brief else 918),
         'depth sweep image or session count')
    def get(m,r,lag,path='reuse'):return data[m,r,lag,path][0]
    def check_prefix(a,b):
        for x,y in zip(a,b):
            need(x['update']==y['update'],'update mismatch before visibility')
            if x['flush']:break
            need(all(x[k]==y[k]for k in ('total','read','drain','mx_starve','mx_active','mx_first','phase')),
                 'different behavior before write-back')
    prices=[];matches=[];tables=[('sessions',sessions),('steps',steps)]
    for lag in ((96,) if brief else LAGS):
        names=(64,128) if brief else DEPTHS
        group=[get(m,32,lag) for m in names]
        need(len({x['w_v']for x in group})==1,'depth changed write work')
        for key in ('total','peak_total','mx_starve','peak_slots','peak_stored','peak_mx_outstanding','blocked'):
            matches.append(dict(rd=lag,stat=key,**{'d'+str(m):x[key]for m,x in zip(names,group)}))
        if brief:continue
        for m in (64,128):
            col=get(m,32,lag,'column')
            ser=get(m,32,lag,'serial')
            reuse=get(m,32,lag)
            need(col['w_v']==8704 and ser['w_v']==reuse['w_v']==1024 and not reuse['r_v'],'traffic')
            check_prefix(data[m,32,lag,'serial'][1],data[m,32,lag,'reuse'][1])
            prices.append(dict(rd=lag,mx=m,column=col['total'],serial=ser['total'],reuse=reuse['total'],
                col_max=col['peak_total'],serial_max=ser['peak_total'],reuse_max=reuse['peak_total'],
                reuse_vs_column=f"{pct(col['total'],reuse['total']):.5f}",
                reuse_vs_serial=f"{pct(ser['total'],reuse['total']):.5f}"))
    tables.append(('queues',matches))
    if not brief:
        reserves=[];replays=[]
        for lag in (64,96,120):
            for m in (64,128,256):
                groups=[get(m,r,lag) for r in (32,64,128)]
                for reserve in (64,128):check_prefix(data[m,32,lag,'reuse'][1],data[m,reserve,lag,'reuse'][1])
                row=dict(rd=lag,mx=m)
                for k in ('total','peak_total','blocked','peak_reserved'):
                    row.update({k+'_'+str(r):v[k] for r,v in zip((32,64,128),groups)})
                reserves.append(row)
        # Unchanged 64-cycle test points must reproduce earlier scheduled runs.
        prior=load_int(SAVED/'native_prefetch/steps.csv')
        for m,path in ((32,'reuse'),(64,'column'),(64,'serial'),(64,'reuse')):
            old=[v for v in prior if v['condition']=='late' and v['mx_depth']==m and v['sched']==2 and v['path']==path]
            current=data[m,32,64,path][1]
            cols=[k for k in old[0] if k not in ('condition','name')]
            need(len(old)==len(current)==17 and all(u[k]==v[k] for u,v in zip(old,current)for k in cols),'replay differs')
            replays.append(dict(mx=m,path=path,fields=len(cols),steps=len(old),cycles=sum(v['total']for v in old)))
        tables.extend([('methods',prices),('reserves',reserves),('replay',replays)])
    for key,rows in tables:report(out/(key+'.csv'),rows,verify)
    print(csv_text([x for x in matches if x['stat']=='total']),flush=True)

def run(out,workers,resume,brief):
    for shape,tasks in jobs(brief):
        d=out/shape.label;d.mkdir(exist_ok=True)
        todo=[]
        for rd,path in tasks:
            c=config(rd,path,brief)
            if resume and (d/(c.name+'.hex')).exists():parse(out,shape,rd,path,brief)
            else:todo.append((c,path=='reuse'))
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='mx_range_')as td:
            w=Path(td)
            native.build(w,d,shape.setup,shape.reserve,shape.depth,schedule=True)
            print('Depth',shape.depth,'Reservation',shape.reserve,flush=True)
            with ThreadPoolExecutor(workers)as pool:
                pending=[pool.submit(native.execute,w,d,shape.setup,c,partial(issue.inspect,shape=shape,join=j),j)
                         for c,j in todo]
                try:
                    for f in as_completed(pending):f.result()
                except BaseException:
                    for f in pending:f.cancel()
                    raise
    check(out,False,brief);check(out,True,brief)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','demo','run','resume'),nargs='?',default='check')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':
        d=a.folder or SAVED/'native_depth'
        check(d,brief=d.name.startswith('stream_native_depth_demo_'))
    else:
        tools()
        d=a.folder if a.action=='resume' else dest('native_depth_demo' if a.action=='demo' else 'native_depth')
        need(d and d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             r'stream_native_depth_(?:demo_)?\d{8}_\d{6}_\d+',d.name),'use the original run directory')
        run(d,a.jobs,a.action=='resume',d.name.startswith('stream_native_depth_demo_'))
