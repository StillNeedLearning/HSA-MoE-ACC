"""Do we need two whole transpose tiles or just more read lead?

On the same contiguous B image compare 4 or 8 extra burst reservations,
always with at most 8 in-flight reads. Cross with 4, 4.5 and 8 KiB of data
storage. Replay the exact same random schedules and paired clustered inputs.
"""
from common import *
from session import Case,tape,summarize
from dataclasses import replace
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int
import argparse,pressure,whole,checkpoints

# (mode, rolling, ingress words, extra address limit)
PATHS={'lead8':(2,1,0,8),'mid8':(2,1,32,8),'dual8':(2,0,0,8),
       'base':(2,1,0,4),'mid':(2,1,32,4),'dual':(2,0,0,4),
       'large':(2,1,64,4),'wc16':(6,1,0,4),'fifo':(4,1,0,4)}
DELAY=(4,52,80,96,112,144)
SIX=('base','lead8','mid','mid8','dual','dual8')
MORE=('mid','large','mid8')
def trials(key,short):
    if short:
        if key in ('lead8','mid8'):
            yield 'demo',Case(key+'_demo',v=2,mode=5,p=20,seed=20261226,n=2,rd=96),2
        return
    v=PATHS[key][0]
    if key in SIX:
        for rd in DELAY:
            label='d'+str(rd)
            yield label,Case(key+'_'+label,v=2,mode=5,p=20,seed=20261226,n=2,rd=rd),2
    if key!='large':
        yield 'long',Case(key+'_long',v=v,mode=5,p=20,seed=731509,n=17,rd=96),2
    if key in MORE:
        for c,order in pressure.trials('b4',False):
            label=c.name[3:]
            yield label,replace(c,name=key+'_'+label),order

def target(d,c,j):
    if j==2:return d/f'tape_{c.seed}_{c.n}.hex'
    return pressure.hex_path(SAVED/'pressure',c,j)

@lru_cache(10)
def sums(path):
    return pressure.cumulative(bytes.fromhex(read(path)))

def prepare(d,short,write=False):
    sources={}
    for key in PATHS:
        for label,c,j in trials(key,short):
            path=target(d,c,j)
            if path in sources:continue
            if j==2:
                txt=tape(c.p,c.seed,c.size)
                if write:path.write_text(txt,encoding='ascii',newline='\n')
                need(read(path)==txt,'random replay mismatch')
            else:
                need(pressure.matched(c.seed,c.size)[j]==bytes.fromhex(read(path)),'pressure replay changed')
            need(len(sums(path))==c.size+1,'unexpected input length')
            sources[path]=dict(name=path.name,reused=int(j!=2),seed=c.seed,cycles=c.size,order=j,sha256=digest(path))
    report(d/'stimulus.csv',list(sources.values()),not write)

def params(d,key,c,j):
    v,roll,depth,extra=PATHS[key]
    return dict(external_sums=sums(target(d,c,j)),shape=(v,roll,depth) if v==2 else None,extra=extra)

def inspect(out,key,c,j):
    v,roll,depth,extra=PATHS[key]
    d=out/key
    rows,_=pressure.parse(d,key,c,j,**params(out,key,c,j))
    if v==6:need(checkpoints.observe(d,c,False)[0]==rows,'WC reference')
    if v==2:
        log=read(d/(c.key+'.log'))
        obs,events=items(log,'ELASTIC'),items(log,'READER')
        need(len(obs)==len(events)==len(rows) and items(log,'HEADROOM')==
             [dict(t=r['t'],extra=extra,capacity=256*(2-roll)) for r in rows],'reader geometry')
        for r,x,y in zip(rows,obs,events):
            need(x['t']==r['t'] and x['queue']==depth and 0<x['core']<=256*(2-roll)
                 and 0<=x['peak']<=depth and bool(x['peak'])==bool(depth)
                 and x['core']<=r['peakbuf']<=x['peak']+x['core']+1
                 and 0<=y['holds']<=r['stall'] and 0<r['reserved']<=256*(2-roll)+extra*16
                 and r['peakbus']<=8 and not r['changes'] and y['extra']==extra,'tile accounting')
            r.update(input_peak=x['peak'],holds=y['holds'])
    return rows

def check(out,verify=True,short=False):
    prepare(out,short)
    records=[];steps=[];by={};pairs=[];cluster=[]
    for key,(v,roll,depth,extra) in PATHS.items():
        for label,c,j in trials(key,short):
            data=inspect(out,key,c,j)
            r=summarize(c,data)
            r.update(path=key,condition=label,rd=c.rd,trace=target(out,c,j).name,
                     extra=extra,storage=(256*(2-roll)+depth)*16 if v==2 else 'na',
                     peak_address=max(x['peakbus'] for x in data),
                     peak_reserved=max(x.get('reserved',0) for x in data),
                     peak_data=max(x['peakbuf'] for x in data),
                     queue_peak=max(x.get('input_peak',0) for x in data),
                     holds=sum(x.get('holds',0) for x in data) if v==2 else 'na')
            need(r['writes']==(32*c.n if v==2 else 512*c.n if v==4 else 1024),'write counts')
            records.append(r)
            by.setdefault(label,{})[key]=r
            for x in data:
                item={k:x[k] for k in ('name','variant','q','t','mode','prob','seed','rd','scales','group','banks',
                         'update','read','drain','total','final','ack','aw','peakbus','peakbuf','starve','idle')}
                steps.append(dict(condition=label,path=key,**item,reserved=x.get('reserved',0),
                                  queue_peak=x.get('input_peak',0),holds=x.get('holds','na')))
    def durations(g,names):return {k:g[k]['cycles'] for k in names}
    def peaks(g,names):return {k+'_max':g[k]['slowest'] for k in names}
    old=load_int(SAVED/'ingress/pairs.csv')
    prev=load_int(SAVED/'pressure/pairs.csv')
    for label,g in by.items():
        a=next(iter(g.values()))
        for r in g.values():
            need(all(a[z]==r[z] for z in ('mode','n','q','first','seed','prob','rd','trace')),
                 'unpaired reader input')
        if short:
            need(set(g)=={'lead8','mid8'},'demo coverage')
            pairs.append(dict(condition=label,**durations(g,g)))
        elif label=='long' or label.startswith('d'):
            need(set(g)==set(SIX)|({'wc16','fifo'} if label=='long' else set()),'latency paths')
            if label=='d96':
                base,=[x for x in old if x['condition']=='latency']
                for k,prior in [('base','roll'),('mid','tiny32'),('dual','dual')]:
                    need(g[k]['cycles']==base[prior] and g[k]['slowest']==base[prior+'_max'] and
                         g[k]['holds']==base[prior+'_blocked'],'control changed '+k)
            pairs.append(dict(condition=label,n=a['n'],rd=a['rd'],**durations(g,SIX),**peaks(g,SIX),
                         wc16=g.get('wc16',{}).get('cycles','na'),fifo=g.get('fifo',{}).get('cycles','na'),
                         saved_lead=g['base']['cycles']-g['lead8']['cycles'],
                         saved_mid=g['mid']['cycles']-g['mid8']['cycles'],
                         lead_vs_dual=g['dual']['cycles']-g['lead8']['cycles'],
                         mid8_vs_dual=g['dual']['cycles']-g['mid8']['cycles']))
        else:
            need(set(g)==set(MORE),'matched paths')
            prev_row,=[x for x in prev if str(x['seed'])+'_'+x['order']==label]
            need(prev_row['seed']==a['seed'] and a['n']==prev_row['steps']==17 and
                 min(r['cycles'] for r in g.values())>=prev_row['matched_prefix'],'pressure prefix')
            cluster.append(dict(**prev_row,**durations(g,MORE),**peaks(g,MORE)))
    need((len(records),len(steps),len(pairs),len(cluster))==
         ((2,4,1,0) if short else (56,412,7,4)),'headroom and latency coverage')
    for k,data in (('sessions',records),('steps',steps),('pairs',pairs),('pressure',cluster)):
        if data:report(out/(k+'.csv'),data,verify)
    print(csv_text(pairs),flush=True)
    if cluster:print(csv_text(cluster),flush=True)

def run(out,short,jobs,resume):
    prepare(out,short,not resume)
    for key,(v,roll,depth,extra) in PATHS.items():
        d=out/key
        todo=[]
        for label,c,j in trials(key,short):
            if resume and (d/(c.key+'.log')).exists():inspect(out,key,c,j)
            else:todo.append((c,j))
        if not todo:continue
        d.mkdir(exist_ok=resume)
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='head_start_') as td:
            w=Path(td)
            if v==2:
                w=w/'consumer'
                whole.build(w,d,key,roll,1,linear=True,extra=extra,reader=True,endpoint=True,
                            linked=True,ingress=depth,pressure=True)
            else:
                w=pressure.build(w,d,key)
            with ThreadPoolExecutor(jobs) as pool:
                pending={pool.submit(pressure.execute,w,d,key,c,j,external_tape=target(out,c,j),
                         **params(out,key,c,j)):(c,j) for c,j in todo}
                try:
                    for t in as_completed(pending):
                        t.result()
                        inspect(out,key,*pending[t])
                except Exception:
                    for t in pending:t.cancel()
                    raise
    check(out,False,short)
    check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','check','resume'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'head_start')
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('head_start_demo' if short else 'head_start')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
          ('stream_head_start_demo_' if short else 'stream_head_start_')+r'\d{8}_\d{6}_\d+',out.name),
          'use original run folder')
        run(out,short,a.jobs,a.action=='resume')
