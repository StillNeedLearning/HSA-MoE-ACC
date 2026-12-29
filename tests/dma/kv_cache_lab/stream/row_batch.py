"""Four QST ROW inputs in groups of 1, 2 or 4. Native dual-channel test.
Unmodified quantizer and real writes with remapped scale tags. No change
to the final V/scale layout. Command and system hazard ownership are driven
by the testbench. Only for committed, exclusively owned heads. Not a board.
"""
from common import *
from dataclasses import dataclass
from functools import partial
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int,pct
from native_prefetch import Scheduled,Shape
import native,native_prefetch as issue,argparse

@dataclass(frozen=True)
class Batch(Scheduled):
    bundle:int=1
    guard_test:int=0
    @property
    def options(self):
        return dict(**super().options,bundle=self.bundle,guard_test=self.guard_test)

ERRORS=('scale_tag','code_address','mask','write_incomplete','early_done','changed_slot',
        'three_rows','packing_busy','lost_permission')
METHODS=('reuse','column','serial')
def job(tag,path,nrows,flaw=0):
    env=dict(brief=(256,2,64,24,1),fast=(256,17,8,8,0),late=(256,17,64,24,1),
             wrap=(510,3,64,24,1),large=(256,17,120,24,1),wr96=(256,17,8,96,1),
             reject=(256,1,64,24,1))
    first,n,r,w,g=env[tag]
    return Batch('column' if path=='column' else 'wc16',f'{tag}_{path}_{nrows}_{flaw}',
                 first=first,n=n,rd=r,wr=w,gate=g,sched=2,bundle=nrows,guard_test=flaw)

def trials(brief=False):
    tests=[(tag,path,b)for tag in (('brief',)if brief else ('late','fast','wrap','large','wr96'))
           for path in METHODS for b in (4,1,2)]
    yield Shape(64),tests,True
    if not brief:
        for cfg in (native.Setup('masked',fill=0),native.Setup('shallow',depth=4)):
            yield Shape(64,32,cfg),[(k,p,b)for k in ('late','wr96')for p in ('reuse','column')for b in (4,1)],False

def failure(d,c):
    raw=read(d/(c.name+'.log'))
    n=c.guard_test
    result=re.findall(r'(?m)^Fatal: EXPECTED_ROW_FAULT test=(\d+) partial=(\d+) readable=0$',raw)
    need(n and len(result)==1 and int(result[0][0])==n and raw.count('Fatal:')==1 and
         not any(items(raw,x) for x in ('NSTEP','MMTIME','COMPUTE','RECYCLE','ROW_TIME')) and
         items(raw,'BUNDLE')==[dict(rows=4,flaw=n)] and 'ALL PASS' not in raw,'failure not blocked '+raw[-1180:])
    count=int(result[0][1])
    need(count==(0 if n in (5,7) else 4 if n in (4,8) else 2),'wrong partial scale count')
    return dict(path=c.method,case=ERRORS[n-1],written_to_sw=count,private_ready=0)

def interpret(d,cfg,c,shape,join):
    if c.guard_test:
        failure(d,c)
        return []
    return issue.inspect(d,cfg,c,shape,join)

def run(out,workers,brief,resume):
    for sh,tests,faults in trials(brief):
        d=out/sh.label;d.mkdir(exist_ok=resume)
        tasks=[(job(tag,path,b),path=='reuse') for tag,path,b in tests]
        if faults:
            tasks.extend((job('reject',p,4,k),p=='reuse')for p in ('reuse','column')for k in range(1,10))
        todo=[]
        for c,j in tasks:
            if resume and (d/(c.name+('.log'if c.guard_test else '.hex'))).exists():
                interpret(d,sh.setup,c,sh,j)
            else:todo.append((c,j))
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='qrows_')as td:
            w=Path(td)
            native.build(w,d,sh.setup,sh.reserve,sh.depth,True,row_test=True)
            with ThreadPoolExecutor(workers)as pool:
                fs=[pool.submit(native.execute,w,d,sh.setup,c,partial(interpret,shape=sh,join=j),j)
                   for c,j in todo]
                try:
                    for f in as_completed(fs):f.result()
                except BaseException:
                    for f in fs:f.cancel()
                    raise

def detail(d,sh,tag,path,bundle):
    c=job(tag,path,bundle)
    record,steps,_,binary=issue.detail(d,sh,tag,path,2,c)
    raw=read(d/(c.name+'.log'))
    need(items(raw,'BUNDLE')==[dict(rows=bundle,flaw=0)] and
         all(f'-testplusarg {k}={v} ' in raw for k,v in
             {**c.options,'join_reads':int(path=='reuse')}.items()),'row settings')
    rows=items(raw,'ROW_TIME')
    need(len(rows)==4*c.n,'one row per KV head')
    records=[]
    common=dict(bundle=bundle,config=sh.setup.label)
    record.update(**common,commands=c.n*4//bundle,scales=4*c.n,waiting=0,stalls=0)
    for i,r in enumerate(steps):
        a=rows[4*i:4*(i+1)]
        tail_wait=0
        for h,y in enumerate(a):
            need(y['t']==r['t'] and y['h']==h and y['cmd']==1+h//bundle and
                 y['tag']==0x22000+4*h and y['addr']==131072+1024*h+(r['t']%256)*4 and
                 0<=y['first']<y['scale']<y['code']<y['tail']<y['end_tick']<=r['update'] and
                 y['busy']in (0,1) and y['tail']-y['code']>=(127 if path=='column'else 31),
                 'placement, row boundary or command length '+str(y))
            if h%bundle:
                need(y['first']==a[h-1]['first'] and y['end_tick']==a[h-1]['end_tick'] and
                     a[h-1]['tail']<y['scale'],'inside row group')
            else:
                need(y['first']==(a[h-1]['end_tick'] if h else 0),'missing command completion')
            if (h+1)%bundle==0:tail_wait+=y['end_tick']-y['tail']
            records.append(dict(name=record['name'],**common,condition=tag,path=path,**y))
        need(a[-1]['end_tick']==r['update']<r['before_mm'] and len({y['addr']//64 for y in a})==4
             and r['scales']==r['w_s']==4 and r['r_s']==4*sh.setup.fill,'unpublished scale writes')
        r.update(**common,commands=4//bundle,waiting=tail_wait)
        record['waiting']+=tail_wait
        record['stalls']+=r['stalls']
    return record,steps,records,binary

def check(out,verify=True,brief=False):
    sessions=[];steps=[];heads=[];faults=[];pair=[];methods=[];focus=[]
    report(out/'source.csv',native.provenance(),verify)
    for sh,tests,negatives in trials(brief):
        series={};d=out/sh.label
        compile_log=read(d/'compile.log')
        need('ERROR:' not in compile_log and all('analyzing module '+v in compile_log for v in
          ('otpu_quant','qst_rows','otpu_native_dram','otpu_mxu','native_reuse')) and
          'Built simulation snapshot' in read(d/'elab.log'),'bad build '+d.name)
        if negatives:
            for path in ('reuse','column'):
                for k in range(1,10):faults.append(failure(d,job('reject',path,4,k)))
        for tag,path,b in tests:
            q,r,a,img=detail(d,sh,tag,path,b)
            key=(tag,path,b)
            need(key not in series,'duplicate row experiment')
            series[key]=(q,r,img)
            sessions.append(q);steps.extend(r);heads.extend(a)
            if sh.setup.label=='default' and tag in ('late','brief') and path=='reuse':
                focus.extend(a[:4])
        for tag,path,b in tests:
            x,r,img=series[tag,path,b]
            y,base,reference=series[tag,path,1]
            fields=('t','scales','codes','w_s','r_s','w_v','r_v','mask','stale','forwarded',
                    'released','flush','mx_reads','mx_returns','mx_active','final','rd','wr','gate','excluded')
            need(img==reference and len(base)==len(r) and all(a[k]==z[k] for k in fields for a,z in zip(base,r)),
                 'bundle changed the physical workload')
            if b!=1:
                pair.append(dict(config=sh.setup.label,condition=tag,path=path,rows=b,n=x['n'],
                     old_commands=y['commands'],commands=x['commands'],one=y['total'],batched=x['total'],
                     saved=y['total']-x['total'],pct=f"{pct(y['total'],x['total']):.5f}",
                     update_one=y['update'],update_after=x['update'],remaining_one=y['read']+y['drain'],
                     remaining_after=x['read']+x['drain'],max_one=y['peak_total'],max_after=x['peak_total'],
                     tail_one=y['waiting'],tail_after=x['waiting'],stalls_one=y['stalls'],stalls_after=x['stalls']))
            if path=='reuse':
                col,_,flat=series[tag,'column',b]
                need(img==flat and col['w_v']==512*x['n'] and not x['r_v'] and
                     x['final']==col['final']==x['n']*2048,'unmatched original column')
                compare=dict(config=sh.setup.label,condition=tag,rows=b,n=x['n'],column=col['total'],
                    column_writes=col['w_v'],reuse=x['total'],reuse_writes=x['w_v'],
                    saved_column=f"{pct(col['total'],x['total']):.5f}",column_max=col['peak_total'],
                    reuse_max=x['peak_total'],serial='na',saved_serial='na')
                if (tag,'serial',b)in series:
                    s,sp,ff=series[tag,'serial',b]
                    need(img==ff and s['w_v']==x['w_v'],'wrong serial image')
                    for u,v in zip(sp,r):
                        need(u['update']==v['update'],'unequal first update')
                        if v['flush']:break
                        need(u['total']==v['total'],'mismatch before first flush')
                    compare.update(serial=s['total'],saved_serial=f"{pct(s['total'],x['total']):.5f}")
                methods.append(compare)
    need((len(sessions),len(steps),len(heads),len(faults),len(pair),len(methods),len(focus))==
       ((9,18,72,18,6,3,12)if brief else(61,911,3644,18,38,23,12)),'multi-row coverage')
    for key,rows in [('sessions',sessions),('steps',steps),('heads',heads),('pairs',pair),
                     ('methods',methods),('faults',faults),('focus',sorted(focus,key=lambda z:(z['bundle'],z['h'])))]:
        report(out/(key+'.csv'),rows,verify)
    print(csv_text(methods),flush=True)

def score(out,verify=True):
    data=load_int(out/'steps.csv')
    older={k:load_int(SAVED/k/'steps.csv') for k in ('native_prefetch','native_depth')}
    checked=[]
    for tag in ('late','fast','wrap','large'):
        trial='native_depth' if tag=='large' else 'native_prefetch'
        condition='r120' if tag=='large' else tag
        for path in METHODS:
            prior=[d for d in older[trial] if d['condition']==condition and d['mx_depth']==64 and
                   d['sched']==2 and d['path']==path and d.get('reserve',32)==32]
            new=[d for d in data if d['condition']==tag and d['config']=='default' and d['bundle']==1 and d['path']==path]
            cols=[k for k in prior[0] if k not in ('name','condition','reserve')]
            need(len(prior)==len(new)==(3 if tag=='wrap'else 17) and all(
                x[k]==y[k] for x,y in zip(prior,new)for k in cols),'single head mismatch '+tag+path)
            checked.append(dict(condition=tag,source=trial,path=path,steps=len(new),fields=len(cols),
                         total=sum(r['total']for r in new)))
    need(len(checked)==12 and sum(x['steps']for x in checked)==162,'baseline replay')
    report(out/'replay.csv',checked,verify)
    print('PASS: same one-head timing, write counts and reads as earlier controls',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('run','demo','resume','score','check'))
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':
        d=a.folder or SAVED/'row_batch';brief=d.name.startswith('stream_row_batch_demo_')
        check(d,brief=brief)
        if not brief:score(d)
    else:
        if a.action!='score':tools()
        d=a.folder if a.action in ('resume','score') else dest('row_batch_demo' if a.action=='demo' else 'row_batch')
        need(d and d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
            r'stream_row_batch_(?:demo_)?\d{8}_\d{6}_\d+',d.name),'use original row experiment directory')
        brief=d.name.startswith('stream_row_batch_demo_')
        if a.action!='score':run(d,a.jobs,brief,a.action=='resume')
        check(d,False,brief);check(d,True,brief)
        if not brief:score(d,False);score(d)
