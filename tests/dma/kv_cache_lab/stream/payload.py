"""Check actual AXI addresses, strobes, payloads and MXU input bytes for L4.
Applies to the lab's input vectors, bound region, four heads, 256 slots and
known initial state. Use ila.py for generic single-ID AXI captures.
"""
from common import *
from session import Case,tape
from itertools import groupby
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,assembled,mix,whole,window_batch,vectors,ila,bus_stats,endpoint,checkpoints

PATHS={'wc16':6,'fifo':4,'b4':2}
BASE=assembled.BASE
FIRST=255
STEPS=3
def case(path):return Case('bus_'+path,v=PATHS[path],first=FIRST,n=STEPS)
def build(td,d,key,heads=False):
    v=PATHS[key]
    if v==2:
        work=td/'consumer'
        whole.build(work,d,key,1,1,linear=True,extra=4,reader=True,endpoint=True,linked=True,pressure='payload')
    else:
        work=td
        mix.build(work,d,16,owner=True,window=True,assembled=True,route=3,interleaved=True,
                  endpoint=v,linked=True,release=v==6,
                  pressure='head_port' if heads=='port' else 'heads' if heads else 'payload')
    return work

def raw_log(d,key,heads=False):
    c=case(key)
    log=read(d/(c.key+'.log'))
    need(items(log,'DIRECT_LINK')==[dict(qst=1,bus=1,mxu=1)] and
         items(log,'RELEASE')==([dict(route=4)] if key=='wc16' else []),'missing direct link')
    need(bool(items(log,'PER_HEAD'))==bool(heads) and
         items(log,'HEAD_PORT')==([dict(rs=1)] if heads=='port' else []),'wrong host packing')
    r=checkpoints.observe(d,c,False)[0] if key=='wc16' and not heads else endpoint.parse(d,key,c)
    samples=items(log,'PAYLOAD')
    end=0
    need(len(samples)==len(r)==STEPS,'missing payload observations')
    for row,x in zip(r,samples):
        end+=row['total']
        need(x==dict(t=row['t'],ticks=row['total'],end_tick=end),'payload time span')
    return r

def run_one(out,key,resume=False,heads=False):
    d=out/key;d.mkdir(exist_ok=resume)
    if resume and (d/'payload.csv').is_file():
        raw_log(d,key,heads)
        return
    c=case(key)
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='observe_v_') as td:
        w=build(Path(td),d,key,heads)
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,w/f.name)
        vectors.make(w,c.first,c.n,c.q,False)
        opts=dict(authorized=1,probe=0,jump=16) if c.v==2 else dict(**window_batch.opts(4),sabotage=0)
        if c.v==4:opts['scan']=0
        try:simulate(w,dict(**c.options,**opts,damage=0))
        finally:
            for fn,target in [('run.log',c.key+'.log'),('payload.csv','payload.csv')]:
                if (w/fn).is_file():shutil.copyfile(w/fn,d/target)
    data=raw_log(d,key,heads)
    print('Captured',key,sum(r['total'] for r in data),'clocks',flush=True)

def run_captures(out,jobs=1,resume=False):
    with ThreadPoolExecutor(jobs) as pool:
        work=[pool.submit(run_one,out,k,resume) for k in PATHS]
        for t in as_completed(work):t.result()

@lru_cache(1)
def source():
    incoming=read(LAB/'data/incoming.hex').splitlines()
    scales=read(HERE/'qst.hex').splitlines()
    need(len(incoming)==513*32 and len(scales)==513*4 and all(len(x)==1032 for x in scales),
         'expected A5a L4 inputs')
    positions=[b''.join(bytes.fromhex(s)[::-1] for s in incoming[i:i+32]) for i in range(0,len(incoming),32)]
    return positions,[int(s[:8],16) for s in scales]

@lru_cache(14)
def snapshot(nxt,b,dims=16):
    need(0<=nxt<=513,'position range')
    data,_=source()
    slots=[bytes(512) for i in range(256)]
    for t in range(max(0,nxt-256),nxt):slots[t%256]=data[t]
    need(dims==16 or (b and dims in (4,8)),'group size')
    if b:raw=b''.join(x[j:j+dims] for j in range(0,512,dims) for x in slots)
    else:raw=b''.join(bytes(row) for row in zip(*slots))
    need(len(raw)==131072,'bad V size')
    return tuple(int.from_bytes(raw[j:j+16],'little') for j in range(0,len(raw),16))

def writes(key,t,mask,drain,base,*,dims=16):
    b=key=='b4'
    words=snapshot(t+1,b,dims)
    slot=t%256
    _,scales=source()
    for h in range(4):
        w=base+131072+1024*h+(slot//4)*16
        shift=(slot%4)*4
        yield 'scale',w,15<<shift,scales[t*4+h]<<(8*shift)
        if key=='fifo':
            for j in range(128*h,128*(h+1)):
                a=j*16+slot//16
                yield 'V',base+16*a,1<<(slot%16),words[a]
        if b:
            for j in range(h*128//dims,(h+1)*128//dims):
                a,lane=divmod((j*256+slot)*dims,16)
                yield 'V',base+16*a,((1<<dims)-1)<<lane,words[a]
    if key=='wc16' and drain:
        for j in range(512):
            a=j*16+slot//16
            yield 'V',base+16*a,mask,words[a]

def byte_check(key,t,d,address,actual,wanted,mask=65535):
    if actual==wanted:return
    for lane in range(16):
        got=(actual>>(8*lane))&255
        expected=(wanted>>(8*lane))&255
        if (mask>>lane)&1 and got!=expected:
            raise RuntimeError(f't={t} {key} cycle={d["cycle"]} addr=0x{address+lane:08X} '
                               f'lane={lane} expected={expected} got={got}')

def checked_step(rows,key,t,base,committed,last,stat=None,*,dims=16):
    # Check the five handshake channels before matching requests and data.
    # AW and W need not arrive on the same edge, but must match in order.
    if stat is None:_,_,stat=bus_stats.profile(rows)
    def seq(ch):return [r for r in rows if r[ch+'valid'] and r[ch+'ready']]
    aw,w,b,ar,r,o=[seq(k) for k in bus_stats.CHANNELS]
    wc=key=='wc16'
    group=key=='b4'
    slot=t%256
    flush=not wc or slot%16==15 or last
    mask=sum(1<<(n%16) for n in range(committed,t+1))
    target=list(writes(key,t,mask,flush,base,dims=dims))
    need(len(aw)==len(w)==len(b)==len(target),f't={t} wrong number of writes or missing drain')
    need(len(ar)==512 and len(r)==len(o)==8192,f't={t} incomplete V window')
    for j,x in enumerate(ar):
        need(x['araddr']==base+256*j and x['arlen']==15,f't={t} AR #{j} expected 0x{base+256*j:08X}')
    before=snapshot(committed if wc else t+1,group,dims)
    after=snapshot(t+1,False)
    for j,(u,v) in enumerate(zip(r,o)):
        # The output is always canonical, even with a grouped physical layout.
        byte_check('R',t,u,base+j*16,u['rdata'],before[j])
        byte_check('OUT',t,v,base+j*16,v['outdata'],after[j])
        # Each transposed output uses bytes from dims consecutive input words.
        tile=dims*16
        source_index=(j//tile)*tile+((j%16)+1)*dims-1 if group else j
        need(r[source_index]['cycle']<v['cycle'],f't={t} output before its inputs at word {j}')
    for i,(aa,d,(what,addr,keep,value)) in enumerate(zip(aw,w,target)):
        need(aa['awaddr']==addr and aa['awlen']==0,f't={t} {what} AW #{i} expected 0x{addr:08X}')
        need(d['wstrb']==keep,f't={t} {what} WSTRB #{i} expected 0x{keep:04X}')
        byte_check('W_'+what,t,d,addr,d['wdata'],value,keep)
        if wc and what=='V':
            need(max(aa['cycle'],d['cycle'])>r[(addr-base)//16]['cycle'],f't={t} wrote V before its matching R')
        else:
            need(b[i]['cycle']<ar[0]['cycle'],f't={t} read V before QST completed')
    enabled=16+512*(t+1-committed if flush else 0)
    need(stat['write_enabled_bytes']==enabled and stat['read_bytes']==131072,'effective payload mismatch')
    first=(slot//16)
    code_index,code_lane=divmod(slot*dims,16)
    loc=(slot%16)*8
    return dict(layout=key,t=t,cycles=stat['cycles'],ar=len(ar),read_words=len(r),
                out_words=len(o),scale_writes=4,v_writes=len(w)-4,enabled=enabled,
                pending_slots=0 if flush else t+1-committed,
                source_word_address=f'0x{base+(code_index if group else first)*16:08X}',
                canonical_word_address=f'0x{base+first*16:08X}',
                old_or_direct=(r[first]['rdata']>>loc)&255 if not group else (r[code_index]['rdata']>>(code_lane*8))&255,
                to_mxu=(o[first]['outdata']>>loc)&255,
                rechecked_bytes=16*(len(r)+len(o))+enabled)

def audit(rows,key,base,first,count,*,dims=16):
    need(key in PATHS and 0<=base<=0xfffdf000 and base%256==0,'invalid mode, region size or base alignment')
    need(0<=first and 1<=count and first+count<=513,'requested fixture range')
    previous=None;committed=first;result=[]
    for j,(t,seq) in enumerate(groupby(rows,lambda x:x['token'])):
        frame=list(seq)
        need(t==j+first and j<count,'skipped, repeated or unexpected token')
        need(previous is None or frame[0]['cycle']==previous+1,'inter-token clock gap')
        previous=frame[-1]['cycle']
        r=checked_step(frame,key,t,base,committed,j==count-1,dims=dims)
        if not r['pending_slots']:committed=t+1
        result.append(r)
    need(len(result)==count and committed==first+count,'missing last token or undrained cache')
    return result

def load(path,aliases=None,continuous=False,radix=None):
    with path.open(encoding='utf-8-sig',newline='') as f:
        rows,flags=ila.convert(f,aliases,continuous,radix)
    need(flags['output'] and flags['token'] and flags['payloads']=='rdata,wdata,outdata',
         'expected token, outvalid, outready and all three data buses')
    return rows

def corruptions(rows):
    # Make changes on single accepted beats not preceded by a stall.
    # The altered traces still pass a generic AXI handshake checker.
    ixs={ch:[i for i,d in enumerate(rows) if d[ch+'valid'] and d[ch+'ready']]
         for ch in bus_stats.CHANNELS}
    def free(ch,t,start=0,end=None):
        seq=[i for i in ixs[ch] if rows[i]['token']==t]
        return next(i for i in seq[start:end] if not (i and rows[i-1][ch+'valid'] and not rows[i-1][ch+'ready']))
    def change(j,**values):
        bad=rows.copy();bad[j]=dict(rows[j],**values)
        return bad
    def flip(j,k,bit):
        return change(j,**{k:rows[j][k]^(1<<bit)})
    def wrong(j,k,bit):
        # If this transfer was stalled, change the ENTIRE valid interval
        # to keep a legal, stable handshake with a semantically wrong word.
        ch=k[:-4]
        bad=rows.copy()
        while True:
            bad[j]=dict(rows[j],**{k:rows[j][k]^(1<<bit)})
            if not j or not (rows[j-1][ch+'valid'] and not rows[j-1][ch+'ready']):break
            j-=1
        return bad
    v=free('w',257,4)
    scale=next(j for j in ixs['w'] if rows[j]['token']==256)
    out=next(j for j in ixs['out'] if rows[j]['token']==256)
    need((rows[out]['outdata']&255)==74,'missing forwarding sample')
    yield 'bit_flip_out',wrong(out,'outdata',1),'OUT'
    # Below, explicitly replace 74 by the old DDR octet 8 under any stall.
    bad=rows.copy()
    while True:
        bad[out]=dict(rows[out],outdata=rows[out]['outdata']^74^8)
        if not out or not (rows[out-1]['outvalid'] and not rows[out-1]['outready']):break
        out-=1
    yield 'bypassed_forwarding',bad,'OUT'
    yield 'old_read',wrong(free('r',257),'rdata',6),' R '
    yield 'wrong_scale',wrong(scale,'wdata',1),'W_scale'
    yield 'wrong_code',flip(v,'wdata',8),'W_V'
    yield 'wrong_mask',flip(v,'wstrb',1),'WSTRB'
    yield 'wrong_destination',flip(free('aw',257,4),'awaddr',8),'V AW'
    yield 'wrong_origin',flip(free('ar',256),'araddr',8),' AR '
    yield 'wrong_base',rows,' AR ' # exercised with a different base

def negative(rows):
    records=[]
    for name,bad,why in corruptions(rows):
        # Only the changed frame needs to be profiled again. All frames
        # are individually closed and their boundary order is checked by audit.
        touched={b['token'] for a,b in zip(rows,bad) if a is not b}
        if name=='wrong_base':touched={FIRST}
        need(len(touched)==1,'one damaged frame expected')
        t,=touched
        step=[d for d in bad if d['token']==t]
        _,_,stat=bus_stats.profile(step)
        try:checked_step(step,'wc16',t,BASE+256 if name=='wrong_base' else BASE,
                         255 if t==255 else 256,t==257,stat)
        except RuntimeError as error:
            need(why in str(error),'unexpected rejection: '+str(error))
            records.append(dict(case=name,handshake_ok=1,detected=1,detail=str(error)))
        else:raise RuntimeError('accepted wrong bytes '+name)
    # An inactive WDATA lane carries no semantic value. Flipping such a
    # bit on a nonstalled transfer must not create a spurious mismatch.
    j=next(i for i,r in enumerate(rows) if r['token']==257 and r['wstrb']==3 and
           r['wvalid'] and r['wready'] and not (rows[i-1]['wvalid'] and not rows[i-1]['wready']))
    good=rows.copy();good[j]=dict(rows[j],wdata=rows[j]['wdata']^(1<<80))
    need(audit(good,'wc16',BASE,FIRST,STEPS)==audit(rows,'wc16',BASE,FIRST,STEPS),'inactive WDATA')
    return records

def check(out,verify=True):
    data=[];steps=[];evidence=[]
    for key in PATHS:
        path=out/key/'payload.csv'
        stats=raw_log(out/key,key)
        rows=list(bus_stats.data_file(path))
        checked=audit(rows,key,BASE,FIRST,STEPS)
        for r,s in zip(checked,stats):
            need((r['t'],r['cycles'],r['v_writes'],r['scale_writes'],r['pending_slots']==0)==
                 (s['t'],s['total'],s['ack'],s['scales'],bool(s['idle'])),'raw counters')
        data.extend(checked)
        steps.extend([{k:x[k] for k in ('name','t','variant','q','group','banks','mode','prob','seed',
                        'read','drain','update','total','ack','final','scales','idle')} for x in stats])
        if key=='wc16':
            need(audit(load(path,radix=10),key,BASE,FIRST,STEPS)==checked,'probe import')
            evidence=negative(rows)
    for n in range(3):
        r=[z for z in data if z['t']==n+FIRST]
        need(len(r)==3 and len(set(z['to_mxu'] for z in r))==1,'mismatched output bytes')
    need(len(evidence)==9 and len(steps)==9,'coverage')
    for file,group in (('audit',data),('steps',steps),('rejects',evidence)):
        report(out/(file+'.csv'),group,verify)
    print(csv_text(data),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','inspect','resume'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--capture',type=Path)
    p.add_argument('--layout',choices=PATHS,default='wc16')
    p.add_argument('--address',type=lambda s:int(s,0),default=BASE)
    p.add_argument('--first',type=int,default=FIRST)
    p.add_argument('--count',type=int,default=STEPS)
    p.add_argument('--map',type=Path)
    p.add_argument('--base',type=int,choices=(2,10,16))
    p.add_argument('--continuous',action='store_true')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'payload')
    elif a.action=='inspect':
        path=a.capture or SAVED/'payload'/a.layout/'payload.csv'
        if not a.capture:print('Replaying XSim data only. No board measurement.')
        rows=load(path,ila.mapping(a.map),a.continuous,a.base if a.capture else 10)
        print(csv_text(audit(rows,a.layout,a.address,a.first,a.count)))
    else:
        tools()
        resume=a.action=='resume'
        d=a.folder if resume else dest('payload')
        need(d and d.resolve().parent==(LAB/'runs').resolve() and
             re.fullmatch(r'stream_payload_\d{8}_\d{6}_\d+',d.name),'use original run folder')
        run_captures(d,a.jobs,resume)
        check(d,False)
        check(d)
