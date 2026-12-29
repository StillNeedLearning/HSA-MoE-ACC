"""Synthetic HP competition: measure both the MXU and a second reader's delay."""
from common import *
from session import Case,sources
from prefetch import parse_job
from bus_stats import quantile
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,vectors,statistics

def plans(short):
    if short:
        yield 4,1,0
        return
    for rd in (4,96):
        for pace in (0,1,4):
            for arrival in (0,1): yield rd,pace,arrival
    for arrival in (0,1):yield 64,4,arrival

def trials(short):
    for d,p,b in plans(short):
        for a in (0,4,5):
            c=Case(f'd{d}_p{p}_b{b}_a{a}',v=4,mode=0,n=1,rd=d)
            yield c,dict(policy=a,pace=p,latprof=0,arrival=b)

def build(stage,out,hint=False,rate=False,refill=False):
    prefix=stage/'source'
    prefix.mkdir()
    flags=('WITH_LOOKAHEAD','WITH_PEER','FILTER_SLOW')+(('SHARING_HINT',) if hint else ())
    if rate:flags+=('RATE_MEMORY',)
    if refill:flags+=('REFILL',)
    top=prefix/'tb_stream.sv'
    top.write_text(''.join(chr(96)+'define '+x+'\n' for x in flags)+read(HERE/'tb_stream.sv'),encoding='ascii')
    for f in ('peer.svh','read_policy.svh'):shutil.copyfile(HERE/f,stage/f)
    ctrl=HERE/'lookahead.sv'
    if hint:
        ctrl=prefix/'lookahead.sv'
        ctrl.write_text(chr(96)+'define SHARING_HINT\n'+read(HERE/'lookahead.sv'),encoding='ascii')
    compile_sim(stage,sources()[:-1]+[ctrl,top],'tb_stream')
    for f in ('compile.log','elab.log'):shutil.copyfile(stage/f,out/f)

def retrieve(out,c,o):
    # This is a shared single port. The no-contention parity check in
    # parse_job applies only to a private port.
    r=parse_job(out,c,o,shared=True)
    log=read(out/(c.key+'.log'))
    peers=items(log,'OTHER')
    traces=items(log,'SHARED')
    need(len(peers)==128 and len(traces)==4,'peer traffic')
    b=o['arrival']
    for i,x in enumerate(traces):
        need((x['seg'],x['arrival'],x['primary'],x['secondary'])==(2*i,b,128,32) and
             0<x['peak']<=8,'shared queue')
    raw=[]
    for i,x in enumerate(peers):
        j=i%32
        ts=32+(384*(j//8) if b else 48*j)
        need((x['seg'],x['n'],x['release'])==(2*(i//32),j,ts) and
             x['ar']>=ts and x['last']>=x['ar']+c.rd+15 and
             (j==0 or (x['ar']>peers[i-1]['ar'] and x['last']>=peers[i-1]['last']+16)),'peer order')
        raw.append(dict(name=c.key,**x,queue=x['ar']-ts,completion=x['last']-ts))
    latency=[x['completion'] for x in raw]
    r.update(arrival=b,peer_bytes=len(peers)*256,peak_total=max(t['peak'] for t in traces),
             waits=sum(t['waits'] for t in traces),peer_avg=f'{statistics.mean(latency):.3f}',
             peer_p50=quantile(latency,.5),peer_p95=quantile(latency,.95),peer_p99=quantile(latency,.99),
             peer_max=max(latency),extra_avg=f"{r['area']*16/r['read']:.3f}")
    return r,raw

def run(stage,out,c,o):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as tmp:
        w=Path(tmp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        shutil.copyfile(LAB/'data/incoming.hex',w/'incoming.hex')
        vectors.make(w,c.first,1,4,False)
        simulate(w,dict(**c.options,**o))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
    r,_=retrieve(out,c,o)
    print(c.key,'PASS, primary',r['read'],'peer P95',r['peer_p95'],flush=True)

def check(out,verify,short=False):
    rows=[]
    raw=[]
    for c,o in trials(short):
        r,others=retrieve(out,c,o)
        rows.append(r)
        raw.extend(others)
    pairs=[]
    for i in range(0,len(rows),3):
        x,y,z=rows[i:i+3]
        need(x['name'][:-1]==y['name'][:-1]==z['name'][:-1],'wrong shared control')
        pairs.append(dict(rd=x['rd'],pace=x['pace'],arrival=x['arrival'],
          demand=x['read'],fixed=y['read'],adaptive=z['read'],
          other_p95_demand=x['peer_p95'],other_p95_fixed=y['peer_p95'],other_p95_adaptive=z['peer_p95'],
          other_max_fixed=y['peer_max'],other_max_adaptive=z['peer_max'],
          extra_fixed=y['extra_avg'],extra_adaptive=z['extra_avg']))
    report(out/'steps.csv',rows,verify)
    report(out/'other.csv',raw,verify)
    report(out/'pairs.csv',pairs,verify)
    print(len(rows),'scenarios;',len(raw),'competing bursts; TMEM checks',sum(r['final'] for r in rows))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('run','demo','check'),default='check')
    p.add_argument('--folder',type=Path,default=SAVED/'peer')
    p.add_argument('--jobs',type=int,choices=range(1,4),default=1)
    a=p.parse_args()
    if a.action=='check':check(a.folder,True)
    else:
        tools()
        short=a.action=='demo'
        out=dest('peer_demo' if short else 'peer')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='peer_') as temp:
            stage=Path(temp)
            build(stage,out)
            with ThreadPoolExecutor(a.jobs) as pool:
                futures=[pool.submit(run,stage,out,c,o) for c,o in trials(short)]
                try:
                    for job in as_completed(futures):job.result()
                except Exception:
                    for job in futures:job.cancel()
                    raise
        check(out,False,short)
        check(out,True,short)
