"""Conditional lower bound for a fixed, in-order V scan.
Hold the actual start of each step's read phase fixed. Ignore addresses,
read latency, capacity, TMEM stalls and epilogue. Even a zero-latency
machine can accept only one input and one output beat on an enabled tick.
A tile stores 256 positions x G dimensions at 16 bytes per beat.
Only compare the bound with a run that uses the corresponding G and order.
"""
from common import *
from bisect import bisect_left
from analysis import load_int
import argparse

def enabled(tape):
    need(max(tape)<64,'bad stimulus')
    return ([i for i,a in enumerate(tape)if a&16],[i for i,a in enumerate(tape)if a&32])

def floor_time(start,ins,outs,g,words=8192):
    ia=bisect_left(ins,start)
    oa=bisect_left(outs,start)
    need(g in (4,8,16) and words%(g*16)==0 and ia+words<=len(ins) and
         oa+words<=len(outs),'insufficient tape or geometry')
    # For the first dimension in each tile, output word j uses positions
    # 16*j..16*j+15 -> the first (j+1)*g input beats. Later dimensions
    # use the same positions and follow in order. Every constraint on
    # output position a forces the final output to be at least words-1-a
    # more enabled ticks later.
    shift=oa
    for k in range(0,words,16*g):
        for j in range(16):
            slot=bisect_left(outs,ins[ia+k+g*(j+1)-1])
            shift=max(shift,slot-k-j)
    need(shift+words<=len(outs),'short output tape')
    return outs[shift+words-1]-start+1

def greedy(tape,start,g,n=8192):
    # Independent explicit per-clock schedule with unlimited storage.
    i=j=0
    for t in range(start,len(tape)):
        if tape[t]&16 and i<n:i+=1
        last_pos=(j%16)*16+15
        last_needed=((j//(16*g))*256+last_pos)*g+g-1
        if tape[t]&32 and i*16>last_needed:
            j+=1
            if j==n:return t-start+1
    raise RuntimeError('short reference tape')

def check(out,verify=True):
    base=SAVED/'stability'
    raw=load_int(base/'steps.csv')
    data={}
    for x in raw:
        if x['path'] in ('b4','b8','b_plus'):
            data.setdefault((x['prob'],x['seed'],x['condition'],x['path']),[]).append(x)
    for g in (16,8,4):
        clocks=bytes([48])*20000
        need(floor_time(0,*enabled(clocks),g)==greedy(clocks,0,g)==8192+16*(g-1),'unpaused bound')
    records=[];series=[];prev=None
    for (p,s,tag,path),track in sorted(data.items()):
        if (p,s)!=prev:
            tape=bytes.fromhex(read(base/f'pause_{p}_{s}.hex'))
            ins,outs=enabled(tape);prev=p,s
        t=0;tr=[]
        for j,x in enumerate(track):
            start=t+x['update']
            floors={g:floor_time(start,ins,outs,g)for g in (4,8,16)}
            if j==0:
                for g,v in floors.items():
                    need(greedy(tape,start,g)==v,'bound and explicit scheduling differ')
            need(0<floors[4]<=floors[8]<=floors[16]<=x['read'] and
                 x['total']==x['update']+x['read']+x['drain'] and x['final']==2048,
                 'impossible lower bound or invalid read start')
            tr.append(dict(condition=tag,seed=s,path=path,t=x['t'],read_start=start,
                read=x['read'],g16=floors[16],margin=x['read']-floors[16],
                ideal_g8=floors[8],ideal_g4=floors[4]))
            t+=x['total']
        need(len(tr)==17,'incomplete scan')
        records.extend(tr)
        sums={k:sum(x[k]for x in tr)for k in ('read','g16','margin','ideal_g8','ideal_g4')}
        series.append(dict(condition=tag,seed=s,path=path,cycles=t,**sums,
              ratio_read=f"{sums['margin']/sums['read']*100:.5f}",
              ratio_body=f"{sums['margin']/t*100:.5f}"))
    summary=[]
    for path in ('b4','b8','b_plus'):
        for tag in ('normal','slow','wrap'):
            subset=[r for r in series if r['path']==path and r['condition']==tag]
            need(len(subset)==8,'seeds')
            summary.append(dict(condition=tag,path=path,seeds=8,
               **{k+'_'+lbl:fn(float(x[k])for x in subset)for k in ('ratio_read','ratio_body')
                  for lbl,fn in [('min',min),('max',max)]}))
    need(len(series)==72 and len(records)==1224,'read limit coverage')
    for key,rows in [('bounds',records),('sessions',series),('ranges',summary)]:
        report(out/(key+'.csv'),rows,verify)
    print(csv_text(summary))

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',nargs='?',choices=('run','check'),default='check')
    ap.add_argument('--folder',type=Path)
    a=ap.parse_args()
    if a.action=='run':
        d=dest('read_limit');check(d,False);check(d)
    else:check(a.folder or SAVED/'read_limit')
