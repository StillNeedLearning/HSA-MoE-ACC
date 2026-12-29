"""Read a single-ID 128-bit AXI trace at one slave boundary, one sample per clock.
Use 'python -B stream/bus_stats.py your.csv' for an external trace. No FPGA tool needed.
The trace must begin and end idle (no unobserved requests). LEN is AXI beats minus one.
"""
from common import *
from collections import deque,Counter
from math import ceil
import argparse

CHANNELS={'aw':('awaddr','awlen'),'w':('wstrb','wlast'),'b':('bresp',),
          'ar':('araddr','arlen'),'r':('rlast','rresp'),'out':()}
FIELDS=['cycle','token']+[key for ch,data in CHANNELS.items() for key in (ch+'valid',ch+'ready',*data)]
OPTIONAL=('awid','bid','arid','rid','awsize','arsize','awburst','arburst','wdata','rdata','outdata')

def data_file(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        need(reader.fieldnames and set(FIELDS)<=set(reader.fieldnames),'missing columns '+str(FIELDS))
        need(len(set(reader.fieldnames))==len(reader.fieldnames),'duplicate column')
        keys=FIELDS+[k for k in OPTIONAL if k in reader.fieldnames]
        for i,row in enumerate(reader,2):
            try:
                yield {k:int(row[k],16 if row[k].lower().startswith('0x') else 10) for k in keys}
            except (TypeError,ValueError,AttributeError) as e:
                raise ValueError('invalid trace line '+str(i)) from e

def quantile(data,q):
    if not data:return None
    return sorted(data)[ceil(q*len(data))-1]

def profile(rows):
    counts=Counter()
    peak=Counter()
    run=Counter()
    holds={}
    ids={}
    aw=deque();w=deque();b=deque();ar=deque()
    lat={'ar_first_valid':[],'ar_first_accept':[],'ar_last_accept':[],'pair_bvalid':[],'pair_baccept':[]}
    first=None;last=None;token=None;wlen=0;nbytes=0
    def accept(d,c):
        v,r=d[c+'valid'],d[c+'ready']
        need(v in (0,1) and r in (0,1),f'{i} {c}: bad handshake')
        meta=tuple(d[k] for k in CHANNELS[c])
        if c+'data' in d:
            payload=d[c+'data']
            need(not v or 0<=payload<(1<<128),f'{i} {c}: expected 128-bit data')
            meta+=(payload,)
        if v and c in ('aw','ar'):
            need(d.get(c+'size',4)==4 and d.get(c+'burst',1)==1,f'{i} expected a 16-byte INCR transfer')
        if v and c in ('aw','ar','b','r') and c+'id' in d:
            side='read' if c in ('ar','r') else 'write'
            ident=d[c+'id']
            need(ident>=0 and ids.setdefault(side,ident)==ident,f'{i} {side}: multiple or mismatched IDs')
        if c in holds:
            need(v and holds[c]==meta,f'{i} {c}: dropped valid or changed stalled control')
        counts[c+'_valid']+=v
        counts[c+'_ready_low']+=1-r
        if v and not r:
            holds[c]=meta
            counts[c+'_stalls']+=1
            run[c]+=1
            peak[c+'_stall_run']=max(peak[c+'_stall_run'],run[c])
        else:
            holds.pop(c,None)
            run[c]=0
        counts[c+'_accepted']+=v*r
        return v and r
    def address(d,c):
        start=d[c+'addr'];beats=d[c+'len']+1
        need(0<=start and start%16==0 and 1<=beats<=256 and (start%4096)+16*beats<=4096,f'{i} {c}: alignment/burst/4 KiB boundary')
        return beats
    for d in rows:
        i=d['cycle']
        if first is None:first=i
        need(last is None or i==last+1,f'nonconsecutive cycle {i}')
        last=i
        if token!=d['token']:counts['token_spans']+=1;token=d['token']
        ok={ch:accept(d,ch) for ch in CHANNELS}
        # Handle responses before postings on this edge, so that a response
        # cannot be matched against a request accepted on the very same edge.
        if d['rvalid']:
            need(ar and d['rresp']==0 and d['rlast']==int(ar[0][1]==1),f'{i} orphan/error/last R')
            a=ar[0]
            if not a[2]:lat['ar_first_valid'].append(i-a[0]);a[2]=True
            if ok['r']:
                if not a[3]:lat['ar_first_accept'].append(i-a[0]);a[3]=True
                a[1]-=1
                if not a[1]:lat['ar_last_accept'].append(i-a[0]);ar.popleft()
        if d['bvalid']:
            need(b and d['bresp']==0,f'{i} orphan/error B')
            if not b[0][1]:lat['pair_bvalid'].append(i-b[0][0]);b[0][1]=True
            if ok['b']:lat['pair_baccept'].append(i-b[0][0]);b.popleft()
        if ok['ar']:ar.append([i,address(d,'ar'),False,False])
        if ok['aw']:aw.append((i,address(d,'aw')))
        if ok['w']:
            need(0<=d['wstrb']<65536 and d['wlast'] in (0,1),f'{i} invalid strobe/last')
            nbytes+=bin(d['wstrb']).count('1')
            wlen+=1
            if d['wlast']:w.append((i,wlen));wlen=0
        if aw and w:
            aa,ll=aw.popleft()
            ww,nn=w.popleft()
            need(ll==nn,f'{i} mismatched WLAST and AWLEN')
            b.append([max(aa,ww),False])
        peak['read_outstanding']=max(peak['read_outstanding'],len(ar))
        peak['aw_outstanding']=max(peak['aw_outstanding'],len(aw)+len(b))
    need(first is not None,'empty trace')
    need(not (ar or aw or w or b or wlen or holds),'trace ends with outstanding work')
    channels=[]
    for ch in CHANNELS:
        issued=counts[ch+'_valid'];stalls=counts[ch+'_stalls']
        channels.append(dict(channel=ch,valid_cycles=issued,accepted=counts[ch+'_accepted'],
             stall_cycles=stalls,blocked_pct=f'{100*stalls/issued:.4f}' if issued else 'na',
             max_stall=peak[ch+'_stall_run'],ready_low_cycles=counts[ch+'_ready_low']))
    timing=[dict(interval=k,count=len(values),p50=quantile(values,.5),p95=quantile(values,.95),
            p99=quantile(values,.99),max=max(values,default=None)) for k,values in lat.items()]
    summary=dict(cycles=last-first+1,token_spans=counts['token_spans'],read_bytes=counts['r_accepted']*16,
             write_bus_bytes=counts['w_accepted']*16,write_enabled_bytes=nbytes,
             max_reads=peak['read_outstanding'],max_aw=peak['aw_outstanding'])
    return channels,timing,summary

def check(out,verify):
    rows=list(data_file(out/'axi.csv'))
    channels,timing,d=profile(rows)
    need(d['cycles']==10876+11812 and d['token_spans']==2 and d['read_bytes']==262144 and
         d['write_bus_bytes']==8320 and d['write_enabled_bytes']==1056,'wave totals')
    need([r['accepted'] for r in channels]==[520,520,520,1024,16384,16384],'handshakes')
    for k,v in [('channels',channels),('latency',timing),('bus',[d])]:
        report(out/(k+'.csv'),v,verify)
    # Corrupt one field at a time. Each independent inconsistency must fail.
    for key,trigger,change in [('araddr','ar',4080),('bresp','b',2),('rlast','r',1),('wlast','w',0),
                               ('arsize','ar',3),('awburst','aw',0),('cycle','r',-1),('bvalid','b',2)]:
        i=next(k for k,r in enumerate(rows) if r[trigger+'valid'] and r[trigger+'ready'])
        bad=rows.copy()
        bad[i]=dict(rows[i],**{key:change})
        try: profile(bad)
        except RuntimeError: pass
        else: raise RuntimeError('missed corrupted trace: '+key)
    try:profile(rows[:next(i for i,r in enumerate(rows) if r['bvalid'])])
    except RuntimeError:pass
    else: raise RuntimeError('missed truncated trace')
    bad=rows.copy()
    i=next(i for i,r in enumerate(rows) if r['arvalid'] and not r['arready'])
    bad[i+1]=dict(rows[i+1],arvalid=0)
    try:profile(bad)
    except RuntimeError:pass
    else:raise RuntimeError('missed an AR request lost under backpressure')
    bad=rows.copy()
    for j,i in enumerate([i for i,r in enumerate(rows) if r['arvalid']][:2]):
        bad[i]=dict(rows[i],arid=j)
    try:profile(bad)
    except RuntimeError:pass
    else:raise RuntimeError('silently processed a multi-ID trace')
    return d

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('trace',type=Path,nargs='?',default=SAVED/'wave/axi.csv')
    args=p.parse_args()
    a,b,d=profile(data_file(args.trace))
    print(csv_text([d]),csv_text(a),csv_text(b),sep='\n')
