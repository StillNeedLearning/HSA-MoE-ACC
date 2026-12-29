"""Match the six AXI/consumer gate counts and vary only how stalls cluster."""
from common import *
from session import Case,summarize
from concurrent.futures import ThreadPoolExecutor,as_completed
from functools import lru_cache
from collections import Counter
import argparse,random,endpoint,mix,whole,window_batch,vectors,bus_stats

SEEDS=(20261229,20261230)
DESIGNS={'wc16':(6,1,0),'fifo':(4,1,0),'b4':(2,1,0),'b8':(2,0,0),'b_plus':(2,1,16)}
ORDERS=('mixed','cluster')
CHANNELS=tuple(bus_stats.CHANNELS)
BLOCK=320

@lru_cache(8)
def matched(seed,size):
    # Twenty different times, four pauses per channel without replacement.
    # Repeat each six-bit sample 16 times in the clustered trace, then use
    # the exact same rows in shuffled order for the matched control.
    rng=random.Random(seed)
    shuffle=random.Random(seed+1000)
    a=bytearray();b=bytearray()
    while len(a)<size:
        sample=[63]*20
        for j in range(6):
            for i in rng.sample(range(20),4):sample[i]^=1<<j
        piece=[r for r in sample for _ in range(16)]
        b.extend(piece)
        shuffle.shuffle(piece);a.extend(piece)
        need(Counter(a[-BLOCK:])==Counter(b[-BLOCK:]),'gate vector histogram')
    return bytes(a[:size]),bytes(b[:size])

def trials(key,short):
    for seed in (SEEDS[:1] if short else SEEDS):
        for order,kind in enumerate(ORDERS):
            yield Case(f'{key}_{seed}_{kind}',v=DESIGNS[key][0],n=2 if short else 17,seed=seed,mode=5,p=20),order

def hex_path(out,c,order):return out/f'gate_{c.seed}_{ORDERS[order]}.hex'
def trace_file(d,c):return d/(c.key+'_axi.csv')
def gates(out,short,verify):
    for c,j in trials('wc16',short):
        raw=matched(c.seed,c.size)[j]
        f=hex_path(out,c,j)
        code=''.join(f'{x:02x}\n' for x in raw)
        if not verify:f.write_text(code,encoding='ascii',newline='\n')
        need(read(f)==code,'gate trace changed '+str(f))

def build(stage,d,key):
    v,roll,n=DESIGNS[key]
    if v==2:
        whole.build(stage/'src_b',d,key,roll,1,linear=True,extra=4,reader=True,
                    endpoint=True,ingress=n,linked=True,pressure=True)
        return stage/'src_b'
    mix.build(stage,d,16,owner=True,window=True,assembled=True,route=3,interleaved=True,endpoint=v,
              linked=True,release=v==6,pressure=True)
    return stage

def capture(key,c):return int(key=='wc16' and c.seed==SEEDS[0])

@lru_cache(8)
def rolling(seed,size,order):
    return cumulative(matched(seed,size)[order])

def cumulative(raw):
    import array
    sums=array.array('I',[0])
    last=0
    for b in raw:
        last=(33*last+b)&0xffffffff
        sums.append(last)
    return sums

def parse(d,key,c,order,*,external_sums=None,shape=None,extra=4):
    v,roll,depth=DESIGNS[key] if shape is None else shape
    need(v==c.v and (shape is None or v==2),'pressure path mismatch')
    f=d/(c.key+'.log')
    s=read(f)
    need(items(s,'PRESSURE')==[dict(order=order,vector_id=c.seed,capture=capture(key,c))]
         and items(s,'DIRECT_LINK')==[dict(qst=1,bus=1,mxu=1)] and
         items(s,'RELEASE')==([dict(route=4)] if v==6 else []) and
         items(s,'INGRESS')==([dict(slots=depth,width=128)]*3 if depth else []),
         'pressure test identity')
    src=('b4' if roll else 'b8') if v==2 else key
    rows=endpoint.parse(d,src,c,depth,extra=extra)
    samples=items(s,'SAMPLES')
    lanes=items(s,'LANE')
    need(len(rows)==len(samples)==c.n and len(lanes)==6*c.n,'missing pressure stats')
    end=0;counts=[]
    sums=rolling(c.seed,c.size,order) if external_sums is None else external_sums
    for i,(r,x) in enumerate(zip(rows,samples)):
        end+=r['total']
        need(end<=c.size and x==dict(t=c.first+i,ticks=r['total'],cumulative=end,check=sums[end]),
             'gate schedule did not advance with elapsed time '+str(x))
        for j,y in enumerate(lanes[i*6:i*6+6]):
            n=(4+r['ack']) if j<3 else 512 if j==3 else 8192
            need((y['t'],y['idx'],y['accepted'])==(r['t'],j,n) and 0<=y['longest']<=y['waiting']
                 and y['waiting']+n<=r['total'],'invalid lane record')
            counts.append(dict(name=c.name,channel=CHANNELS[j],**y))
    if capture(key,c):
        ch,timing,total=bus_stats.profile(bus_stats.data_file(trace_file(d,c)))
        need(total['cycles']==rows[-1]['total'] and total['read_bytes']==131072 and
             total['token_spans']==1 and total['write_enabled_bytes']==512*(2 if c.n==2 else 1)+16,
             'trace fence or final byte count')
        for a,z in zip(ch,counts[-6:]):
            need((a['channel'],a['accepted'],a['stall_cycles'],a['max_stall'])==
                 (z['channel'],z['accepted'],z['waiting'],z['longest']),'CSV versus RTL counters')
    return rows,counts

def execute(w,d,key,c,order,*,external_tape=None,external_sums=None,shape=None,extra=4):
    need((external_tape is None)==(external_sums is None),'supply trace and check values together')
    with tempfile.TemporaryDirectory(dir=w,prefix='job_') as td:
        j=Path(td)
        shutil.copytree(w/'xsim.dir/stream',j/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,j/f.name)
        vectors.make(j,c.first,c.n,c.q,False)
        shutil.copyfile(hex_path(d.parent,c,order) if external_tape is None else external_tape,j/'pause.hex')
        opts=dict(authorized=1,probe=0,jump=16) if c.v==2 else dict(**window_batch.opts(4),sabotage=0)
        if c.v==4:opts['scan']=0
        observe=capture(key,c)
        try:
            simulate(j,dict(**c.options,**opts,damage=0,order=order,vector_id=c.seed,capture=observe),seconds=7200)
        finally:
            if (j/'run.log').is_file():shutil.copyfile(j/'run.log',d/(c.key+'.log'))
            if (j/'axi.csv').is_file():shutil.copyfile(j/'axi.csv',trace_file(d,c))
    rows,_=parse(d,key,c,order,external_sums=external_sums,shape=shape,extra=extra)
    print(c.name,sum(x['total'] for x in rows),flush=True)

def checks_for_input(c,order,length):
    from itertools import groupby
    data=matched(c.seed,c.size)[order][:length]
    for j,k in enumerate(CHANNELS):
        mask=1<<j
        periods=[len(list(g)) for value,g in groupby(data,lambda v:v&mask) if not value]
        need(sum(periods)*5==length,'unbalanced matched gate block')
        yield dict(seed=c.seed,order=ORDERS[order],channel=k,matched_ticks=length,stopped=sum(periods),
                   periods=len(periods),longest=max(periods),p95=bus_stats.quantile(periods,.95))

def check(out,verify=True,short=False):
    steps=[];lanes=[];sessions=[];conditions={};input_rows=[];pairs=[]
    gates(out,short,True)
    keys=('wc16','fifo','b_plus') if short else tuple(DESIGNS)
    for key in keys:
        for c,j in trials(key,short):
            rows,signals=parse(out/key,key,c,j)
            lanes.extend(signals)
            stat=summarize(c,rows)
            stat.update(path=key,order=ORDERS[j])
            for ch in CHANNELS:
                group=[x for x in signals if x['channel']==ch]
                stat[ch+'_stall']=sum(x['waiting'] for x in group)
                stat[ch+'_run']=max(x['longest'] for x in group)
            sessions.append(stat)
            conditions.setdefault(c.seed,{}).setdefault(j,{})[key]=stat
            for r in rows:
                steps.append(dict(path=key,order=ORDERS[j],**{k:r[k] for k in
                          ('name','t','variant','group','banks','q','mode','prob','seed','rd','scales','update',
                           'read','drain','total','ack','final','idle','peakbuf','peakbus','starve','forwarded')}))
    for seed,orders in conditions.items():
        length=BLOCK*(min(r['cycles'] for g in orders.values() for r in g.values())//BLOCK)
        for j,by in orders.items():
            c=next(v for v,z in trials('wc16',short) if v.seed==seed and j==z)
            input_rows.extend(checks_for_input(c,j,length))
            w=by['wc16'];f=by['fifo']
            for r in by.values():
                need(all(w[k]==r[k] for k in ('n','first','seed','prob','mode','q')),'unpaired workload')
            pairs.append(dict(seed=seed,order=ORDERS[j],matched_prefix=length,steps=c.n,
                    **{k:by[k]['cycles'] for k in keys},**{k+'_max':by[k]['slowest'] for k in keys},
                    wc_saving=f"{100*(1-w['cycles']/f['cycles']):.5f}",
                    fastest=min(keys,key=lambda k:by[k]['cycles']),
                    smallest_peak=min(keys,key=lambda k:by[k]['slowest'])))
    need((len(steps),len(lanes),len(pairs))==((12,72,2) if short else (340,2040,4)),'matched coverage')
    for file,values in (('sessions',sessions),('pairs',pairs),('steps',steps),('channels',lanes),('input',input_rows)):
        report(out/(file+'.csv'),values,verify)
    print(csv_text(pairs),flush=True)

def run(out,short,jobs,resume):
    gates(out,short,resume)
    for key in (('wc16','fifo','b_plus') if short else DESIGNS):
        d=out/key
        d.mkdir(exist_ok=resume)
        todo=[]
        for c,j in trials(key,short):
            if resume and (d/(c.key+'.log')).is_file():parse(d,key,c,j)
            else:todo.append((c,j))
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='pressure_') as td:
            w=build(Path(td),d,key)
            with ThreadPoolExecutor(jobs) as pool:
                tasks=[pool.submit(execute,w,d,key,c,j) for c,j in todo]
                try:
                    for fut in as_completed(tasks):fut.result()
                except Exception:
                    for fut in tasks:fut.cancel()
                    raise
    check(out,False,short)
    check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','resume','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'pressure')
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('pressure_demo' if short else 'pressure')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
             ('stream_pressure_demo_' if short else 'stream_pressure_')+r'\d{8}_\d{6}_\d+',out.name),
             'use the original run folder')
        run(out,short,a.jobs,a.action=='resume')
