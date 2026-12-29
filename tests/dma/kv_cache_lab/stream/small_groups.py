"""V-only study of 4, 8 or 16 dimensions per group, two buffers.
QST still emits exactly 32 full payloads per step. Physical AW/W/B counts
include every fragment and every scale. The group is chosen before use.
"""
from common import *
from session import Case,tape
from analysis import load_int,pct
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,axi_batch as ax,payload,read_limit

GROUPS=(16,8,4)
def cases(g,brief=False):
    def make(tag,f=0,**kw):
        name=f'g{g}_{tag}'+(f'_{f}' if f else '')
        return tag,4,f,Case(name,v=2,**kw)
    for f in range(1,10):yield make('invalid',f,n=1)
    if brief:
        yield make('brief',n=2,mode=5,p=20,seed=731001)
        return
    yield make('period',first=255,n=3)
    yield make('wrap',first=510,n=3,mode=5,p=35,seed=20261227)
    yield make('fast',mode=0)
    yield make('long',mode=5,p=20,seed=731509,rd=96)
    for seed in (731001,761023,761057):
        for tag,mode in (('normal',4),('slow',5)):
            yield make(tag+('' if seed==731001 else '_'+str(seed)),mode=mode,p=20,seed=seed)

@lru_cache(32)
def picture(n,g):
    # Populate the history by its physical byte address, independently of
    # the group-by-group implementation used by the AXI payload validator.
    data,_=payload.source()
    raw=bytearray(131072)
    for t in range(max(0,n-256),n):
        for dim,byte in enumerate(data[t]):
            raw[(dim//g)*256*g+(t%256)*g+dim%g]=byte
    text=''.join(raw[j:j+16][::-1].hex()+'\n' for j in range(0,len(raw),16))
    need(text==''.join(f'{v:032x}\n'for v in payload.snapshot(n,True,g)),'inconsistent packers')
    if g==16:need(text==ax.initial_image(Case('packed',v=2,first=n)),'incompatible B16 image')
    return text

def prepare(root,brief,write=False,regenerate=False):
    records={}
    for g in GROUPS:
        out=root/f'g{g}'
        if write:out.mkdir(exist_ok=True)
        for tag,b,f,c in cases(g,brief):
            if c.mode<2:continue
            name=ax.stamp(c)
            file=out/name
            if write or regenerate:
                value=tape(c.p,c.seed,c.size)
                if write and not file.exists():file.write_text(value,encoding='ascii',newline='\n')
                need(read(file)==value,'pressure mismatch')
            row=dict(name=name,p=c.p,seed=c.seed,n=c.n,ticks=c.size,sha256=digest(file))
            need(file.stat().st_size==3*c.size and records.setdefault(name,row)==row,'unpaired pause tapes')
    report(root/'stimulus.csv',list(records.values()),not write)

def launch(root,jobs=1,brief=False,resume=False):
    prepare(root,brief,True)
    for g in GROUPS:
        out=root/f'g{g}'
        d=ax.sub(out,'b8',1);d.mkdir(exist_ok=resume)
        todo=[]
        for tag,b,f,c in cases(g,brief):
            picture(c.first,g)
            if resume and (d/(c.key+('.log' if f else '.hex'))).exists():
                raw=read(d/(c.key+'.log'))
                if f:ax.negative(raw,'b8',f)
                else:log_pass(raw,c.key)
            else:todo.append((tag,b,f,c))
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='sgroup_')as tmp:
            w=Path(tmp);ax.build(w,d,'b8',1,dims=g)
            with ThreadPoolExecutor(jobs) as pool:
                todo=[pool.submit(ax.execute,w,d,'b8',tag,b,f,c,image_text=picture(c.first,g))for tag,b,f,c in todo]
                try:
                    for task in as_completed(todo):task.result()
                except BaseException:
                    for task in todo:task.cancel()
                    raise

def inspect(out,g,tag,b,f,c):
    d=ax.sub(out,'b8',1)
    log=read(d/(c.key+'.log'))
    need(items(log,'GEOMETRY')==[dict(dimensions=g,words=32*g,segments=16//g)],'geometry')
    value=ax.inspect(out,'b8',1,tag,b,f,c,dims=g,packed=picture)
    meta=dict(dims=g,storage_bytes=512*g)
    if f:return dict(**meta,**value)
    s,rows,heads,captures=value
    if c.mode>=4:
        gates=bytes.fromhex(read(out/ax.stamp(c)))
        enabled=read_limit.enabled(gates)
    else:enabled=None
    need(s['writes']==c.n*512//g and s['scales']==4*c.n and s['commands']==c.n
         and s['max_inflight']<=8 and s['words']==c.n*2048 and s['drain']==0,
         'wrong amount of work or missing tail')
    base=0
    for i,x in enumerate(rows):
        y=items(log,'CHAIN')[i]
        z=items(log,'READER')[i]
        a=items(log,'STEP')[i]
        start=base+x['update']
        bound=read_limit.floor_time(start,*enabled,g)if enabled else 8192+16*(g-1)
        need(0<bound<=x['read'] and 0<a['first']<=y['first_sum'] and
             x['ack']==512//g and x['final']==2048 and x['idle']==1 and
             x['peakbuf']<=32*g+1 and y['reserved']<=32*g+64 and x['peakbus']<=8 and
             x['drain']==x['forwarded']==x['stale']==0,'geometry counts or bound '+c.key)
        # For periodic gates the unpaused bound is intentionally weaker.
        x.update(first_output=a['first'],first_sum=y['first_sum'],holds=z['holds'],
                 read_start=start,lower=bound,margin=x['read']-bound,**meta)
        base+=x['total']
    s.update(**meta,first_output=sum(x['first_output']for x in rows),holds=sum(x['holds']for x in rows),
             lower=sum(x['lower'] for x in rows),margin=sum(x['margin'] for x in rows))
    for r in heads+captures:r.update(**meta)
    return s,rows,heads,captures

def paired(records):
    for (tag,g),x in records.items():
        if g==16:continue
        a=records[tag,16]
        need(all(a[k]==x[k] for k in ('q','mode','prob','seed','first','n','rd','words',
            'fence','scales','commands','drain','qstb','rows')),'wrong control')
        saving=a['cycles']-x['cycles']
        need(saving==a['read']-x['read']-(x['update']-a['update']) and
             x['writes']*g==a['writes']*16,'arithmetic')
        yield dict(condition=tag,seed=x['seed'],dims=g,n=x['n'],storage_bytes=x['storage_bytes'],
             b16=a['cycles'],cycles=x['cycles'],saved=saving,pct=f"{pct(a['cycles'],x['cycles']):.5f}",
             first_earlier=a['first_output']-x['first_output'],read_saved=a['read']-x['read'],
             update_extra=x['update']-a['update'],more_writes=x['writes']-a['writes'],
             max16=a['slowest'],slowest=x['slowest'],tail16=a['final_step'],tail=x['final_step'])

def check(root,verify=True,brief=False,regenerate=False):
    prepare(root,brief,regenerate=regenerate)
    records={};steps=[];heads=[];bus=[];faults=[];snapshots={}
    for g in GROUPS:
        out=root/f'g{g}';d=ax.sub(out,'b8',1)
        code=read(d/'compile.log');link=read(d/'elab.log')
        need('ERROR:' not in code+link and 'Built simulation snapshot' in link and
             all('analyzing module '+n in code and 'work.'+n in link for n in
                 ('axi_rows','otpu_quant','otpu_mxu','small_reader','small_transpose','window_issue','tb_stream')),
             'missing build '+d.name)
        for tag,b,f,c in cases(g,brief):
            result=inspect(out,g,tag,b,f,c)
            if f:
                faults.append(result)
                continue
            s,r,h,y=result
            need((tag,g)not in records,'duplicate name')
            records[tag,g]=s;steps.extend(r);heads.extend(h);bus.extend(y)
            sig=digest(d/(c.key+'.hex'))
            need(snapshots.setdefault((g,c.first+c.n),sig)==sig,'session-dependent output')
    comparisons=list(paired(records))
    n=len(steps)
    need((len(records),n,len(heads),len(faults),len(bus),len(comparisons))==
         ((3,6,24,27,6,2) if brief else(30,426,1704,27,18,20)),'group coverage')
    need(sum(x['final']for x in steps)==n*2048 and
         all(x['enabled']==528 and x['to_mxu']==x['old_or_direct'] for x in bus),'incomplete validation')
    for name,data in [('sessions',list(records.values())),('steps',steps),('heads',heads),
                      ('captures',bus),('faults',faults),('pairs',comparisons)]:
        report(root/(name+'.csv'),data,verify)
    print(csv_text(comparisons),flush=True)

def score(root,verify=True):
    old=load_int(SAVED/'axi_batch/steps.csv')
    new=load_int(root/'steps.csv')
    rows=[]
    for tag in ('normal','slow','long','wrap'):
        group=[r for r in old if r['path']=='b8' and r['qstb']==1 and r['rows']==4 and r['condition']==tag]
        trial=[r for r in new if r['dims']==16 and r['condition']==tag]
        fields=[k for k in group[0] if k!='name']
        need(len(group)==len(trial)==(3 if tag=='wrap' else 17) and all(
             x[k]==y[k]for x,y in zip(group,trial)for k in fields),'G16 replay '+tag)
        rows.append(dict(condition=tag,cycles=sum(x['total'] for x in trial),steps=len(group),fields=len(fields)))
    need(sum(x['steps'] for x in rows)==54,'B16 reference coverage')
    report(root/'replay.csv',rows,verify)
    print('B16 reference steps matched: 54',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('check','run','demo','resume','score'))
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':
        d=a.folder or SAVED/'small_groups'
        brief=d.name.startswith('stream_small_groups_demo_')
        check(d,brief=brief,regenerate=True)
        if not brief:score(d)
    else:
        if a.action!='score':tools()
        d=a.folder if a.action in ('resume','score')else dest('small_groups_demo' if a.action=='demo'else 'small_groups')
        need(d and d.resolve().parent==(LAB/'runs').resolve() and
             re.fullmatch(r'stream_small_groups_(?:demo_)?\d{8}_\d{6}_\d+',d.name),'use original run folder')
        brief=d.name.startswith('stream_small_groups_demo_')
        if a.action!='score':launch(d,a.jobs,brief,a.action=='resume')
        check(d,False,brief,True);check(d,True,brief)
        if not brief:score(d,False);score(d)
