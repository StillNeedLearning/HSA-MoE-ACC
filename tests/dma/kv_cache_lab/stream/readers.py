"""Pair a complete 4 KiB transpose reader with the 8 KiB control and matched FIFO."""
from common import *
from session import Case,summarize
from analysis import load_int,pct,threshold
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,whole

# Each parameter set also has a post-route report under area_readers.
CONFIGS={'dual':(0,False,0),'reuse':(1,False,0),'reuse4':(1,False,4),'linear4':(1,True,4)}

def config(key):
    roll,line,extra=CONFIGS[key]
    return ('linear' if line else key,roll,1)

def plan(key):
    roll,line,extra=CONFIGS[key]
    def case(m,n,j):
        return Case(f'{key}_m{m}_j{j}',v=2,mode=m,n=n,p=20 if m>=4 else 0,seed=20261223 if m>=4 else 0),j
    if key in ('dual','reuse'):
        for mode in (1,5):yield case(mode,1,0)
        return
    if not line:
        for m in (1,5):yield case(m,1,16)
    for m in (1,5,0,4):
        yield case(m,17 if line or m in (1,5) else 1,16 if line else 0)
    for t in (253,510):
        yield Case(f'{key}_wrap{t}',v=2,first=t,n=min(5,513-t),mode=5,p=35,seed=20261227),16 if line else 8

def parse(out,key,c,j,ingress=0,*,linear_extra=None):
    roll,line,extra=CONFIGS[key]
    if linear_extra is not None:
        need(line and linear_extra in (4,8),'unknown continuous reader credit')
        extra=linear_extra
    data=whole.parse_whole(out,config(key),c,j,extra,ingress)
    log=read(out/(c.key+'.log'))
    metrics=items(log,'READER')
    need(len(metrics)==len(data),'no assembled reader checks')
    for r,a in zip(data,metrics):
        need((a['t'],a['requests'],a['inputs'],a['outputs'],a['linear'],a['extra'])==
             (r['t'],512,8192,8192,int(line),extra) and 0<=a['holds']<=r['stall'],'reader data path')
        r.update(reader='linear'+str(extra) if line else key,output_holds=a['holds'],extra=extra)
    return data

def compare(out,records,verify):
    main=load_int(SAVED/'whole/steps.csv')
    single=load_int(SAVED/'headroom/steps.csv')
    chains={(r['name'],r['v']):r for r in load_int(SAVED/'chain/sessions.csv')}
    batches={(r['name'],r['group']):r for r in load_int(SAVED/'window_batch/sessions.csv')}
    moves={r['mode']:r for r in load_int(SAVED/'sequential/migrations.csv')}
    def same(a,b):
        for k in ('t','q','mode','seed','prob','delay','rd','credit','total','first','read','update',
                  'stall','final','aw','ack','peakbuf','peakbus','reserved'):
            need(a[k]==b[k],'reader mismatch '+k+' '+a['name']+' '+b['name'])
    for key,k in (('dual','two_early'),('reuse','rolling')):
        for m in (1,5):
            v=records[f'{key}_m{m}_j0'][1][0]
            old,=[x for x in main if x['name']==f'{k}_m{m}' and x['t']==256]
            same(v,old)
    pairs=[]
    for m in (0,1,4,5):
        linear,ldata=records[f'linear4_m{m}_j16']
        regular,rdata=records[f'reuse4_m{m}_j0']
        for a,b in zip(ldata,rdata):same(a,b)
        for j in ((0,16) if m in (1,5) else (0,)):
            r=records[f'reuse4_m{m}_j{j}'][1][0]
            s,=[x for x in single if x['name']==f'e4_m{m}_j{j}']
            same(r,s)
        title=f'm{m}' if m<4 else f'm{m}_s20261223'
        f,b,w=[chains[title,k] for k in (4,2,6)]
        best=batches[title,16]
        move=moves[m]
        for x in (f,b,w,best):
            need(all(x[k]==linear[k] for k in ('n','mode','prob','seed','first','q')),'mismatched comparison')
        need((move['prob'],move['seed'])==(linear['prob'],linear['seed']),'wrong movement')
        duration=linear['cycles']
        pairs.append(dict(condition=title,steps=linear['n'],fifo=f['cycles'],half_b=b['cycles'],
            wc_serial=w['cycles'],wc_batch=best['cycles'],linear4=duration,linear_max=linear['slowest'],
            fifo_max=f['slowest'],half_max=b['slowest'],wc_max=best['slowest'],linear_avg=linear['avg'],
            vs_fifo=f"{pct(f['cycles'],duration):.5f}",vs_wc_batch=f"{pct(best['cycles'],duration):.5f}",
            vs_half_b=f"{pct(b['cycles'],duration):.5f}",v_writes=linear['writes'],migration=move['to_B'],
            round_trip=move['round_trip'],incl_move=duration+move['to_B'],
            to_beat_fifo=threshold(move['to_B'],f['cycles']-duration,17),
            to_beat_wc=threshold(move['to_B'],best['cycles']-duration,17),
            round_trip_vs_fifo=threshold(move['round_trip'],f['cycles']-duration,17)))
    report(out/'pairs.csv',pairs,verify)

def check(out,verify,paired):
    records={}
    all_steps=[]
    sums=[]
    for key in CONFIGS:
        whole.check_denied(read(out/f'{key}_denied_v2.log'))
        for c,j in plan(key):
            data=parse(out,key,c,j)
            r=summarize(c,data)
            r.update(reader=key,jump=j,reserved=max(x['reserved'] for x in data),
                     peakbuf=max(x['peakbuf'] for x in data),nonseq=sum(x['changes'] for x in data),
                     holds=sum(x['output_holds'] for x in data),extra=CONFIGS[key][2])
            records[c.name]=r,data
            all_steps.extend(data);sums.append(r)
    need(len(records)==18 and len(all_steps)==126,'reader test count')
    report(out/'steps.csv',all_steps,verify)
    report(out/'sessions.csv',sums,verify)
    if paired:compare(out,records,verify)
    print(len(records),'assembled cases,',len(all_steps),'steps,',sum(r['final'] for r in all_steps),'TMEM checks')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','compare','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'readers')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action!='run':check(a.folder,a.action=='check',True)
    else:
        tools()
        out=dest('readers')
        for key in ('reuse4','linear4','dual','reuse'):
            roll,line,extra=CONFIGS[key]
            with tempfile.TemporaryDirectory(dir=get_cache(),prefix='reader_') as root:
                stage=Path(root)/'stage'
                whole.build(stage,out,key,roll,1,linear=line,extra=extra,reader=True)
                whole.run(stage,out,config(key),Case(key+'_denied',n=1,v=2),0,True,extra)
                with ThreadPoolExecutor(a.jobs) as pool:
                    tasks=[pool.submit(whole.run,stage,out,config(key),c,j,False,extra) for c,j in plan(key)]
                    try:
                        for t in as_completed(tasks):t.result()
                    except Exception:
                        for t in tasks:t.cancel()
                        raise
                for c,j in plan(key):parse(out,key,c,j)
        paired=all((SAVED/k/'steps.csv').exists() for k in ('whole','headroom','window_batch','sequential'))
        check(out,False,paired)
        check(out,True,paired)
