"""Actual MM issue/consumer lookahead on the default native path.

The same QST/DDR/MXU/TMEM fixture as native_compute.py. All four MM
commands read authorized rows and write disjoint output ranges. QD=2 is
unchanged. Only timing of start and go is varied at the command boundary.
"""
from common import *
from native_compute import Shape,Trial,ROUTES
from dataclasses import dataclass
from functools import partial
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int,pct
import native,native_compute,argparse

@dataclass(frozen=True)
class Scheduled(Trial):
    sched:int=0
    @property
    def options(self):return dict(**super().options,sched=self.sched)

def case(tag,path,sched):
    c=native_compute.job('late' if tag=='short' else tag,path)
    return Scheduled(c.method,f'{tag}_{path}_s{sched}',first=c.first,n=2 if tag=='short' else c.n,
                     rd=c.rd,wr=c.wr,gate=c.gate,sched=sched)

def shapes(short=False):
    if short:
        yield Shape(64),[('short',r,k) for r in ROUTES for k in (2,1,0)]
        return
    for depth in (32,64,16,1024):
        pending=[('late',r,k) for k in ((2,0,1)if depth in (32,64)else(2,0))for r in ROUTES]
        if depth==64:pending.extend((tag,r,k) for tag in ('fast','wrap')for k in (2,0)for r in ROUTES)
        yield Shape(depth),pending

def inspect(d,config,c,shape,join):
    return native_compute.inspect(d,config,c,shape,join)

def detail(d,shape,tag,path,sched,trial=None):
    c=trial if trial is not None else case(tag,path,sched)
    need(c.sched==sched and c.method==('column' if path=='column' else 'wc16'),'schedule mismatch')
    data=inspect(d,shape.setup,c,shape,path=='reuse')
    log=read(d/(c.name+'.log'))
    need('-testplusarg sched='+str(sched)+' ' in log,'schedule not supplied')
    heads=items(log,'MMTIME');queues=items(log,'OCCUPANCY')
    need(len(heads)==4*c.n and len(queues)==c.n,'missing time stamp')
    identity=dict(name=shape.label+'_'+c.name,condition=tag,mx_depth=shape.depth,
                  path=path,sched=sched,variant=4 if path=='column' else 6,group=16,banks=4,q=4,
                  first=c.first,n=c.n,rd=c.rd,wr=c.wr,gate=c.gate)
    records=[];steps=[]
    for j,(x,q)in enumerate(zip(data,queues)):
        seg=heads[4*j:4*j+4]
        need(q['t']==x['t'] and q['sched']==sched and q['depth']==shape.depth and
             0<q['stored']<=q['slots']<=shape.depth and x['mx_outstanding']<=q['slots'] and
             0<=q['full']<=x['read'] and 0<=q['denied']<=x['read'],'invalid occupancy')
        lead=0;retired=0
        for h,y in enumerate(seg):
            need(y['t']==x['t'] and y['h']==h and
                 0<=y['accept']<y['go']<y['c0']<y['c1']<y['done'] and
                 y['accept']<y['ar0']<y['ar1']<y['r1']<y['done'] and
                 y['ar0']+c.rd<=y['r0']<y['c0'] and y['ar1']+c.rd<=y['r1'] and
                 y['c0']<y['write0']<y['write1']<y['done'] and
                 y['write1']-y['write0']>=511 and y['c1']-y['c0']>=511,'bad issue order '+str(y))
            if h==0:
                need(y['accept']==0 and y['go']==1 and x['mx_first']==y['r0'],'first issue')
                prev=0
            else:
                z=seg[h-1];prev=z['done']
                need(z['ar1']<y['accept'] and z['r1']<y['r0'] and
                     z['c1']<y['c0'] and z['write1']<y['write0'] and prev<y['done'] and
                     (h<2 or y['accept']>=seg[h-2]['done']),'crossing heads or command depth')
                if sched==0:need(y['accept']==prev,'unmatched serial baseline')
                if sched==1:need(y['go']==max(prev,y['accept']+1),'release was early')
                lead+=int(y['r0']<prev);retired+=int(y['c0']<prev)
            if sched!=1:need(y['go']==y['accept']+1,'unexpected release delay')
            records.append(dict(**identity,**y,prev_done=prev,
                       early_data=int(y['r0']<prev),early_mac=int(y['c0']<prev)))
        need(seg[-1]['done']==x['done']-x['before_mm'] and (sched==2 or retired==0),'completion mismatch')
        steps.append(dict(**identity,**x,slots=q['slots'],stored=q['stored'],full=q['full'],
                          denied=q['denied'],early_data=lead,early_mac=retired))
    sums={k:sum(x[k]for x in steps)for k in ('total','read','update','drain','mx_active','mx_starve',
          'mx_reads','mx_returns','final','w_v','r_v','early_data','early_mac','denied','full','blocked')}
    peaks={'peak_'+k:max(x[k]for x in steps)for k in ('slots','stored','mx_outstanding','reserved','total')}
    return dict(**identity,**sums,**peaks),steps,records,(d/(c.name+'.hex')).read_bytes()

def check(out,verify=True,short=False):
    series={};sessions=[];steps=[];heads=[];pairs=[];layout=[];focus=[]
    report(out/'source.csv',native.provenance(),verify)
    for shape,assign in shapes(short):
        d=out/shape.label
        for f,pat in [('compile.log','analyzing module otpu_mxu'),('elab.log','Built simulation snapshot')]:
            raw=read(d/f)
            need(pat in raw and 'ERROR:' not in raw,'schedule build')
        for tag,path,k in assign:
            test=detail(d,shape,tag,path,k)
            i=(shape.depth,tag,path,k)
            need(i not in series,'duplicate schedule')
            series[i]=test
            sessions.append(test[0]);steps.extend(test[1]);heads.extend(test[2])
            if path=='reuse' and shape.depth==64 and tag in ('late','short'):
                for x in test[2][:4]:
                    focus.append({key:x[key]for key in ('sched','t','h','accept','go','ar0','r0',
                                 'c0','c1','write0','write1','done','prev_done')})
    for (depth,tag,path,k),(x,xs,h,end)in series.items():
        a,baseline,_,old=series[depth,tag,path,0]
        need(end==old and all(x[t]==a[t] for t in ('first','n','rd','wr','gate','mx_active','mx_reads',
                'mx_returns','final','w_v','r_v')) and xs[0]['update']==baseline[0]['update'] and
             xs[0]['mx_first']==baseline[0]['mx_first'],'unmatched conditions')
        if k:
            pairs.append(dict(depth=depth,condition=tag,path=path,n=x['n'],sched=k,
                 serial=a['total'],advance=x['total'],saved=a['total']-x['total'],
                 pct=f"{pct(a['total'],x['total']):.4f}",max_before=a['peak_total'],max_after=x['peak_total'],
                 starve_before=a['mx_starve'],starve_after=x['mx_starve'],early_data=x['early_data'],
                 early_mac=x['early_mac'],edges=x['n']*3,slots=x['peak_slots'],stored=x['peak_stored'],
                 peak_pending=x['peak_mx_outstanding'],reserve=x['peak_reserved'],queue_full=x['full'],
                 blocked=x['blocked']))
        if path=='reuse':
            (f,_,_,u),(b,bs,_,v)=[series[depth,tag,m,k]for m in ('column','serial')]
            need(u==v==end and all(f[z]==b[z]==x[z]for z in ('first','n','final','mx_reads','rd','wr','gate')) and
                 b['w_v']==x['w_v'] and x['r_v']==0 and f['w_v']==512*x['n'],'cost pairing')
            for l,r in zip(bs,xs):
                need(l['update']==r['update'],'mismatched updates')
                if l['flush']:break
                need(l['total']==r['total'] and l['mx_starve']==r['mx_starve'],'pre-fence mismatch')
            layout.append(dict(depth=depth,condition=tag,n=x['n'],sched=k,column=f['total'],wc_alone=b['total'],
                        wc_reuse=x['total'],vs_column=f"{pct(f['total'],x['total']):.4f}",
                        vs_wc=f"{pct(b['total'],x['total']):.4f}",column_max=f['peak_total'],
                        wc_max=b['peak_total'],reuse_max=x['peak_total'],column_starve=f['mx_starve'],
                        wc_starve=b['mx_starve'],reuse_starve=x['mx_starve']))
    need((len(sessions),len(steps),len(heads),len(pairs),len(layout),len(focus))==
         ((9,18,72,6,3,12) if short else (42,630,2520,24,14,12)),'missing experiments')
    for name,data in [('steps',steps),('sessions',sessions),('heads',heads),('pairs',pairs),
                      ('methods',layout),('focus',sorted(focus,key=lambda x:(x['sched'],x['h'])))]:
        report(out/(name+'.csv'),data,verify)
    print(csv_text(layout),flush=True)

def score(out,verify=True):
    # The previous sequential scheduler was compiled without the overlap
    # machinery. Check all shared steps and the final physical images.
    base=load_int(SAVED/'native_compute/steps.csv')
    now=load_int(out/'steps.csv')
    result=[]
    for shape,tasks in shapes():
        if shape.depth==32:continue
        for tag,path,k in tasks:
            if k:continue
            a=[z for z in base if z['mx_depth']==shape.depth and z['setup']=='default' and
               z['reserve']==32 and z['condition']==tag and z['path']==path]
            b=[z for z in now if z['mx_depth']==shape.depth and z['condition']==tag and z['path']==path and not z['sched']]
            keys=sorted((set(a[0])&set(b[0]))-{'name'})
            need(len(a)==len(b)==a[0]['n'] and len(keys)>=35 and
                 all(all(x[p]==y[p]for p in keys)for x,y in zip(a,b)),'original MM control changed')
            old=native_compute.job(tag,path).name
            current=case(tag,path,0).name
            need((SAVED/'native_compute'/shape.label/(old+'.hex')).read_bytes()==
                 (out/shape.label/(current+'.hex')).read_bytes(),'different snapshots')
            result.append(dict(depth=shape.depth,condition=tag,path=path,compared_steps=len(a),
                               fields=len(keys),matching_bytes=135168,cycles=sum(x['total']for x in a)))
    need(len(result)==15 and sum(x['compared_steps'] for x in result)==213,'cross-check coverage')
    report(out/'replay.csv',result,verify)
    print('PASS: independent sequential controls',flush=True)

def run(out,jobs,resume,short):
    for shape,assign in shapes(short):
        d=out/shape.label;d.mkdir(exist_ok=resume)
        pending=[]
        for tag,path,k in assign:
            c=case(tag,path,k)
            if resume and (d/(c.name+'.hex')).is_file():detail(d,shape,tag,path,k)
            else:pending.append((c,path=='reuse'))
        if not pending:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='ahead_mx_')as td:
            w=Path(td)
            native.build(w,d,shape.setup,shape.reserve,shape.depth,schedule=True)
            with ThreadPoolExecutor(jobs)as pool:
                work=[pool.submit(native.execute,w,d,shape.setup,c,partial(inspect,shape=shape,join=j),j)
                      for c,j in pending]
                try:
                    for f in as_completed(work):f.result()
                except Exception:
                    for f in work:f.cancel()
                    raise
    check(out,False,short);check(out,True,short)
    if not short and (SAVED/'native_compute/steps.csv').exists():score(out,False);score(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','demo','run','resume','score'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':
        out=a.folder or SAVED/'native_prefetch'
        check(out);score(out)
    else:
        if a.action!='score':tools()
        out=a.folder if a.action in ('resume','score') else dest(
            'native_prefetch_demo' if a.action=='demo' else 'native_prefetch')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             r'stream_native_prefetch_(?:demo_)?\d{8}_\d{6}_\d+',out.name),'use original native schedule')
        if a.action=='score':
            check(out);score(out,False);score(out)
        else:run(out,a.jobs,a.action=='resume',out.name.startswith('stream_native_prefetch_demo_'))
