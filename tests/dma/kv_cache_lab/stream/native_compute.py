"""Direct QST, native DRAM, MXU and TMEM test, not a complete decoder.

At every step, run four 256-position MM instructions. The native B port
accepts only real MXU reads plus the optional 64-byte writes. No artificial
V scan. Compare unmodified column writes, serial WC16 and read reuse under
identical matrix FIFO depths and deterministic channel conditions.
"""
from common import *
from native import Setup,Trial
from dataclasses import dataclass
from functools import partial
from concurrent.futures import ThreadPoolExecutor,as_completed
import native,recycle,argparse,struct,vectors

@dataclass(frozen=True)
class Shape:
    depth:int=16
    reserve:int=32
    setup:Setup=Setup('default')
    @property
    def label(self):return f'{self.setup.label}_m{self.depth}_r{self.reserve}'

ROUTES=('column','serial','reuse')
def job(tag,path):
    attrs=dict(fast={},late=dict(rd=64,wr=24,gate=1),
               wrap=dict(first=510,n=3,rd=64,wr=24,gate=1),
               brief=dict(n=2),wrong=dict(n=1,damage=5))
    if tag.startswith('lane'):
        k=int(tag[4:])
        opt=dict(first=256+k*16+k*7%16,n=1,rd=37,wr=31,gate=1)
    else:opt=attrs[tag]
    return Trial('column' if path=='column' else 'wc16',tag+'_'+path,**opt)

def cases(short=False):
    triple=lambda *tags:[(k,p)for k in tags for p in ROUTES]
    if short:
        yield Shape(),triple('brief')+[('wrong','reuse')]
        return
    yield Shape(),triple('fast','late','wrap')+[('wrong','reuse')]
    yield Shape(64),triple('fast','late','wrap')+[('lane'+str(k),'reuse')for k in range(16)]
    for depth in (16,64):yield Shape(depth,8),[('late','reuse')]
    yield Shape(64,32,Setup('wide',width=4)),triple('fast','late')
    yield Shape(64,32,Setup('mask',fill=0)),triple('fast','late')
    # One board wrapper default is 1024. Do not label this an actual board
    # configuration: the other parameters, grants and channels are fixtures.
    yield Shape(1024),triple('late')

def damaged_result():
    # ACT lane 1, KV head 0, dimension 0. Recreate the downstream error
    # without reading either output word from the simulation log.
    a,g=vectors.reference(256,1)
    lo,hi=a.splitlines()[:2]
    scale=struct.unpack('>f',bytes.fromhex(lo[:8]))[0]
    coeff=vectors.numbers(lo[8:])+vectors.numbers(hi[8:])
    col=vectors.inputs()[1][0]
    old=col[:256]
    new=(col[256],)+col[1:256]
    def bits(values):
        return struct.pack('>f',sum(x*y for x,y in zip(coeff,values))*scale).hex()
    need(len(old)==len(new)==len(coeff)==256 and (old[0],new[0])==(8,74) and
         bits(new)==g.splitlines()[256] and bits(old)!=bits(new),'invalid negative control')
    return bits(old),bits(new)

def inspect(d,cfg,c,shape,join):
    raw=read(d/(c.name+'.log'))
    need(items(raw,'LINK')==[dict(mx_depth=shape.depth,recycle=int(join),reserve=shape.reserve)],
         'native MXU mode '+c.name)
    core=items(raw,'COMPUTE')
    if c.damage:
        got,want=damaged_result()
        need(c.damage==5 and join and not core and not items(raw,'NSTEP') and 'ALL PASS' not in raw and
             items(raw,'OLD_BYTE')==[dict(t=256,before=74,received=8)] and
             re.findall(r'(?m)^Fatal: (.*)$',raw)==[
               f'EXPECTED_MXU_MISMATCH addr=512 got={got} want={want}'],
             'stale value did not reach the final result')
        return []
    if join:data=recycle.parse(d,cfg,c,shape.reserve)
    else:
        data=native.parse(d,cfg,c)
        need(not items(raw,'RECYCLE'),'extraneous writeback')
        for r in data:r.update(peak=0,reserved=0,blocked=0,busy=0,from_last=0)
    need(len(data)==len(core)==c.n and 'OLD_BYTE' not in raw,'incomplete core run')
    phase=3
    for i,(r,m) in enumerate(zip(data,core),1):
        phase+=r['total']
        need(m['t']==r['t'] and m['requested']==m['delivered']==1024 and
             m['results']==m['readback']==m['active']==m['scales']==2048 and
             m['start']==r['update']+1 and m['done']<=r['update']+r['read'] and
             m['check']==r['total'] and m['hidden']==2308*i and m['phase']==phase and
             m['active']+m['starve']<=r['read'] and 0<m['peak']<=shape.depth and
             c.rd<=m['first']<r['read'] and 0<=m['raw_busy']<=r['read'] and
             (m['reuse_busy']>=512 if join and r['flush'] else m['reuse_busy']==0),
             'MM, publication, phase or cost mismatch '+str((r,m)))
        r.update(mx_reads=m['requested'],mx_returns=m['delivered'],mx_active=m['active'],
               mx_starve=m['starve'],mx_first=m['first'],mx_outstanding=m['peak'],
               done=m['done'],before_mm=m['start'],mm_to_publish=r['total']-m['done'],
               raw_busy=m['raw_busy'],reuse_busy=m['reuse_busy'],phase=phase,
               excluded=m['hidden'],final=m['readback'])
    return data

def check(out,verify=True,short=False):
    logs=[];totals=[];failures=[];pairs=[];limits=[];series={};lanes=set()
    report(out/'source.csv',native.provenance(),verify)
    for shape,assignments in cases(short):
        d=out/shape.label;cfg=shape.setup
        text=read(d/'compile.log')
        need('ERROR:' not in text and all('analyzing module '+key in text for key in
          ('otpu_native_dram','otpu_quant','vcombine','native_forward','native_reuse',
           'otpu_mxu','otpu_actram','otpu_tmem','tb_native')),'missing native core module')
        text=read(d/'elab.log')
        need('ERROR:' not in text and 'Built simulation snapshot' in text,'elaboration')
        for tag,path in assignments:
            c=job(tag,path)
            r=inspect(d,cfg,c,shape,path=='reuse')
            if c.damage:
                s=read(d/(c.name+'.log'))
                got,want=re.search(r'addr=512 got=(\w+) want=(\w+)',s).groups()
                need(got!=want,'no data damage')
                need((got,want)==damaged_result(),'wrong expected TMEM value')
                failures.append(dict(t=256,logical=74,forced=8,address=512,got=got,want=want))
                continue
            if tag.startswith('lane'):lanes.add(c.first%256//16)
            context=dict(name=shape.label+'_'+c.name,variant=4 if path=='column' else 6,
                 group=16,banks=4,q=4,setup=cfg.label,condition=tag,path=path,width=cfg.width,
                 fill=cfg.fill,mx_depth=shape.depth,reserve=shape.reserve,first=c.first,n=c.n,rd=c.rd,
                 wr=c.wr,gate=c.gate)
            logs.extend(dict(**context,**x)for x in r)
            sums={k:sum(x[k]for x in r)for k in ('total','update','read','drain','mx_active',
                 'mx_starve','mx_reads','mx_returns','final','forwarded','stale','r_v','w_v',
                 'r_s','w_s','scan','raw_busy','reuse_busy','blocked','mm_to_publish')}
            s=dict(**context,**sums,worst=max(x['total']for x in r),peak_mx=max(x['mx_outstanding']for x in r),
                   reserved_peak=max(x['reserved']for x in r),stored_peak=max(x['peak']for x in r))
            totals.append(s)
            key=(cfg.label,shape.depth,shape.reserve,tag,path)
            need(key not in series,'duplicate native combination')
            series[key]=(s,r,(d/(c.name+'.hex')).read_bytes())
    for (setup,depth,reserve,tag,path),(v,r,end) in series.items():
        if path!='reuse' or tag.startswith('lane'):continue
        cfg=setup,depth,32,tag
        a,ar,original=series[cfg+('column',)]
        b,br,serial=series[cfg+('serial',)]
        need(original==serial==end and all(a[k]==b[k]==v[k]for k in
              ('first','width','fill','gate','rd','wr','n','mx_active','mx_reads','final')),
              'unequal native experiments')
        need(b['forwarded']==v['forwarded'] and b['stale']==v['stale'] and a['w_v']==512*a['n']
             and b['w_v']==v['w_v'] and not v['r_v'],'write counts')
        for x,y in zip(br,r):
            need(x['update']==y['update'],'update drift')
            if y['flush']:break
            need(x['total']==y['total'] and x['mx_starve']==y['mx_starve'],'pre-flush drift')
        if reserve!=32:
            other=series[cfg+('reuse',)][0]
            limits.append(dict(setup=setup,condition=tag,mx_depth=depth,small=reserve,large=32,
                small_total=v['total'],large_total=other['total'],delta=v['total']-other['total'],
                small_wait=v['blocked'],large_wait=other['blocked'],small_peak=v['reserved_peak'],
                large_peak=other['reserved_peak']))
        pct=lambda x,y:f"{100*(x-y)/x:.4f}"
        pairs.append(dict(setup=setup,condition=tag,mx_depth=depth,reserve=reserve,n=v['n'],
              column=a['total'],serial=b['total'],reuse=v['total'],column_max=a['worst'],
              serial_max=b['worst'],reuse_max=v['worst'],vs_column=pct(a['total'],v['total']),
              vs_serial=pct(b['total'],v['total']),serial_vs_column=pct(a['total'],b['total']),
              update_delta=v['update']-b['update'],read_delta=v['read']-b['read'],
              drain_delta=v['drain']-b['drain'],saved=b['total']-v['total'],
              column_starve=a['mx_starve'],serial_starve=b['mx_starve'],reuse_starve=v['mx_starve'],
              peak_mx=v['peak_mx'],reserved_peak=v['reserved_peak'],blocked=v['blocked']))
    need(all(x['saved']+sum(x[k+'_delta']for k in ('update','read','drain'))==0 for x in pairs),
         'net native savings')
    need((len(totals),len(logs),len(pairs),len(failures),len(limits))==
         ((3,6,1,1,0) if short else (51,527,13,1,2)),'native matrix coverage '+
         str((len(totals),len(logs),len(pairs),len(failures),len(limits))))
    if not short:need(lanes==set(range(16)),'untested native lanes')
    for name,rows in (('sessions',totals),('steps',logs),('pairs',pairs),('faults',failures),('limits',limits)):
        if rows:report(out/(name+'.csv'),rows,verify)
    print(csv_text(pairs),flush=True)

def run(out,jobs,resume,short):
    for shape,assignments in cases(short):
        d=out/shape.label;d.mkdir(exist_ok=resume)
        todo=[]
        for tag,path in assignments:
            c=job(tag,path)
            join=path=='reuse'
            parser=partial(inspect,shape=shape,join=join)
            if resume and (d/(c.name+'.log')).exists() and (c.damage or (d/(c.name+'.hex')).exists()):
                parser(d,shape.setup,c)
            else:todo.append((c,parser,join))
        if not todo:continue
        print('Build',shape.label,flush=True)
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='ncompute_')as td:
            w=Path(td)
            native.build(w,d,shape.setup,shape.reserve,shape.depth)
            with ThreadPoolExecutor(jobs)as pool:
                pending=[pool.submit(native.execute,w,d,shape.setup,c,p,j) for c,p,j in todo]
                try:
                    for f in as_completed(pending):f.result()
                except Exception:
                    for f in pending:f.cancel()
                    raise
    check(out,False,short);check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','demo','run','resume'),default='check',nargs='?')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'native_compute')
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('native_compute_demo' if short else 'native_compute')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             r'stream_native_compute_(?:demo_)?\d{8}_\d{6}_\d+',out.name),'use original compute run')
        if a.action=='resume':short=out.name.startswith('stream_native_compute_demo_')
        run(out,a.jobs,a.action=='resume',short)
