"""Independent two-channel SW gather replay for a small write queue.

Deliberately limited to WPOST=0, CHASH=1, SW_FILL=1, SWW=1 or 4. Only SW writes
are issued outside the read phase. Reconstruct the queue entirely from SW
handshakes and accepted memory commands, including gaps with no signals.
Observe the RTL's actual queue count and push only as cross-checks.
"""
from common import *
from collections import deque,Counter

def sw_sequence(method,t,first,final,width):
    slot=t%256
    span=4*width
    for h in range(4):
        yield (131072+1024*h+slot*4)//4,15<<(slot*4%span)
        if method=='column':
            for i in range(128):yield (32768*h+256*i+slot)//4,1<<(slot%span)
        elif method=='grouped':
            for part in range(8):
                for j in range(0,4,width):yield (32768*h+4096*part+16*slot)//4+j,(1<<span)-1
    if method=='wc16' and (slot%16==15 or t==final):
        base=t-t%16
        for dim in range(512):
            for word in range(0,4,width):
                be=sum(1<<b for b in range(span) if max(first,base)<=base+4*word+b<=t)
                if be:yield 64*dim+(slot//16)*4+word,be

def replay(where,c,depth=4,width=1):
    need(depth in (4,8,16) and width in (1,4) and c.method in ('column','wc16','grouped'),'invalid gather case')
    tag=c.name
    folder=(where/'trace')if (where/'trace').is_dir() else where
    if folder!=where:
        rerun=read(folder/(tag+'.log'))
        original=read(where/(tag+'.log'))
        log_pass(rerun,tag+' gather replay')
        need(all(items(rerun,key)==items(original,key) for key in ('NCONFIG','NSTEP')) and
            (folder/(tag+'.hex')).read_bytes()==(where/(tag+'.hex')).read_bytes(),
            'observer changed native timing or bytes')
    cols='tick,t,accept,ready,word,be,push,q0,q1,cmd,we,a0,a1'
    lines=read(folder/(tag+'_traffic.csv')).splitlines()
    need(lines[0]==cols and len(lines)>10,'missing gather data')
    events=[tuple(map(int,x.split(',')))for x in lines[1:]]
    need(all(len(z)==13 for z in events) and all(x[0]<y[0]and x[1]<=y[1]for x,y in zip(events,events[1:])),
          'gather log order')
    by_t={t:[]for t in range(c.first,c.first+c.n)}
    for e in events:by_t[e[1]].append(e)
    summary={};split=[]
    for t,ev in by_t.items():
        expected=list(sw_sequence(c.method,t,c.first,c.first+c.n-1,width))
        inputs=[(x[4],x[5])for x in ev if x[2]]
        need(expected==inputs,'SW input sequence '+tag+' '+str(t))
        high={};timeline={x[0]:x for x in ev}
        inflight=[deque(),deque()];fills=[deque(),deque()]
        current=[None,None]
        writes=Counter();addresses=Counter();byte_masks=Counter()
        pushes=[];reasons=Counter()
        all_bytes=(1<<64)-1
        for tick in range(ev[0][0],ev[-1][0]+1):
            rec=timeline.get(tick)
            take,ready,word,be,push,q0,q1,cmd,we,a0,a1=rec[2:] if rec else (0,)*11
            qlen=tuple(map(len,inflight))
            if rec:
                need((q0,q1)==qlen and ready==int(max(qlen)<depth) and (not take or ready) and
                    (we&~cmd)==0 and (not take or (word<33792 and 0<be<(1<<(4*width)))),
                    'queue or grant '+str((tick,qlen,rec)))
            beat=word//16
            chan=(beat%2)^((beat//2).bit_count()%2)
            mask=be<<(4*((word%16)//width*width))
            if take:byte_masks[beat]|=mask
            for ch in (0,1):
                item=current[ch];new=bool(take and ch==chan)
                reason=''
                if item:
                    old,existing,since,begin=item
                    if new:
                        if beat!=old:reason='next_address'
                    elif qlen[ch]<depth:
                        if existing==all_bytes:reason='complete'
                        elif tick-since-1>=4:reason='idle'
                need(bool(push & (1<<ch))==bool(reason),
                     'gather command disagrees with replay '+str((tag,t,tick,ch,reason,rec)))
                if cmd&(1<<ch):
                    adr=(a0,a1)[ch]
                    block=2*adr+(ch^(adr.bit_count()&1))
                    if we&(1<<ch):
                        need(inflight[ch] and inflight[ch].popleft()==block,'write order')
                        writes[ch]+=1
                    else:need(fills[ch] and fills[ch].popleft()==block,'fill order')
                if reason:
                    need(qlen[ch]<depth and existing!=all_bytes,'unexpected full write')
                    inflight[ch].append(old);fills[ch].append(old)
                    addresses[old]+=1
                    report_row=dict(method=c.method,t=t,channel=ch,byte_address=old*64,
                                 first=begin,last=since,push=tick,mask=f'{existing:016x}',
                                 reason=reason,own_count=qlen[ch],other_count=qlen[1-ch])
                    if old in high:
                        prior=high[old]
                        need(prior['reason']=='idle' and not (int(prior['mask'],16)&existing)
                             and prior['push']<begin,'bad fragmented gather')
                        split.append(dict(method=c.method,t=t,channel=ch,byte_address=old*64,
                          first=prior['first'],last=prior['last'],early=prior['push'],next=begin,
                          gap=begin-prior['last']-1,earlier_mask=prior['mask'],later_mask=report_row['mask'],
                          own_count=prior['own_count'],other_count=prior['other_count']))
                    high[old]=report_row;reasons[reason]+=1
                    pushes.append((old,existing))
                    current[ch]=None
                if new:
                    if current[ch]:
                        old,existing,_,begin=current[ch]
                        need(old==beat and (existing&mask)==0,'duplicate SW byte')
                        current[ch]=old,existing|mask,tick,begin
                    else:current[ch]=beat,mask,tick,tick
        issued=Counter()
        for addr,mask in pushes:
            need(not (issued[addr]&mask),'overlapping pushed masks')
            issued[addr]|=mask
        need(issued==byte_masks and not any(current+inflight+fills) and
             sum(writes.values())==len(pushes) and sum(a>=2048 for a,_ in pushes)==4,
             'incomplete gather accounting')
        distinct=len(addresses)-4;physical=len(pushes)-4
        need(physical-distinct==sum(r['t']==t for r in split),'extra write accounting')
        summary[t]=dict(method=c.method,t=t,inputs=len(inputs)-4,distinct=distinct,writes=physical,
          extra=physical-distinct,c0=writes[0],c1=writes[1],pushed_on_change=reasons['next_address'],
          pushed_when_idle=reasons['idle'])
    return summary,split
