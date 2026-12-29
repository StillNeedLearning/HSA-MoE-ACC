"""B12: match a concrete single-slice OpenTPU host KV placement.

Only V and V-scale writes are exercised. K is a deterministic canary in the
real host format. Replay all actual bus transfers into the host memory image.
The offline check uses only the standard library. --host regenerates four
placements via the checked-out runtime.place, and needs numpy.
"""
from common import *
from analysis import load_int
from itertools import groupby
from concurrent.futures import ThreadPoolExecutor
import argparse,payload,bus_stats,endpoint

BASE=payload.BASE
SPAN=4*67584
UP=LAB.parents[2]/'third_party/opentpu'
HOST=('runtime.py','compiler.py','fp32.py','quant.py')
KEYS=('wc16','fifo')
def origins():
    return [dict(source='opentpu/'+s,sha256=digest(UP/'opentpu'/s)) for s in HOST]

def addresses(offset):
    return [dict(h=h,k=start,ks=start+32768,vt=start+33792,vs=start+66560)
            for h in range(4) for start in (offset+67584*h,)]

def crossings(start):
    rows=[h['vt']+j*256 for h in addresses(start)for j in range(128)]
    bad=[x for x in rows if x%4096+256>4096]
    return dict(base=start,aligned=int(start%256==0),reads=len(rows),would_cross=len(bad),
                first_bad=hex(bad[0])if bad else 'none',end_bad=hex(bad[0]+255)if bad else 'none')

def place(out,verify):
    import numpy as np
    sys.path.insert(0,str(UP))
    from opentpu import runtime as rt
    need(Path(rt.__file__).resolve()==(UP/'opentpu/runtime.py').resolve(),'wrong host library')
    cfg=rt.Config(S=1,D=128,MCOLS=2,WG=1,GALL=False,DRAM_BYTES=512*1024)
    raw=b''.join(bytes.fromhex(x[8:])[::-1] for x in read(HERE/'qst.hex').splitlines())
    values=np.frombuffer(raw,dtype='<f4').reshape(513,4,128)
    # Synthetic K guard with different values across heads, tokens and dimensions.
    key=((np.arange(4*256*128,dtype=np.int32)*37%251-125)/8).astype('<f4').reshape(4,256,128)
    allocations=[]
    for n in range(255,259):
        v=np.zeros((4,256,128),np.float32)
        for t in range(n):v[:,t%256]=values[t]
        obj=rt.KVCache(key,v,256)
        mem,_,args=rt.place(cfg,{'kv':obj})
        desc=args[0]['kv']
        alloc=[dict(h=h,**r) for h,r in desc.heads.items()]
        need(alloc==addresses(0) and mem.next==SPAN and desc.wg==1 and
             all(desc.vt(h).rs==256 for h in range(4)),'unexpected host layout')
        if n==255:
            # One four-byte input, then the same input with a padding
            # allocation, gives a real counterexample to assuming 256B.
            one=rt.Input(np.zeros((1,1),dtype=np.float32))
            for args,expect in (({},0),({'input':one},128),({'input':one,'pad':one},256)):
                mem2,_,args2=rt.place(cfg,{**args,'kv':obj})
                desc2=args2[0]['kv']
                need([dict(h=h,**r)for h,r in desc2.heads.items()]==addresses(expect),'alignment fixture')
                allocations.append(crossings(desc2.heads[0]['k']))
            report(out/'alignment.csv',allocations,verify)
            report(out/'offsets.csv',alloc,verify)
        f=out/f'next_{n}.bin'
        raw=mem.images[0][:SPAN].tobytes()
        if not verify:f.write_bytes(raw)
        need(f.read_bytes()==raw,'host image changed at '+str(n))

def images(out):
    report(out/'sources.csv',origins(),True)
    report(out/'offsets.csv',addresses(0),True)
    report(out/'alignment.csv',[crossings(i)for i in (0,128,256)],True)
    result={}
    _,scales=payload.source()
    for n in range(255,259):
        raw=(out/f'next_{n}.bin').read_bytes()
        need(len(raw)==SPAN,'incomplete host image')
        vt=b''.join(x.to_bytes(16,'little')for x in payload.snapshot(n,False))
        for a in addresses(0):
            h=a['h'];slot=bytearray(1024)
            for t in range(n):
                j=t%256*4
                slot[j:j+4]=scales[t*4+h].to_bytes(4,'little')
            need(raw[a['vt']:a['vs']]==vt[32768*h:32768*(h+1)] and
                 raw[a['vs']:a['vs']+1024]==slot,'host V or scale byte mismatch')
            k=raw[a['k']:a['vt']]
            need(any(k) and (n==255 or k==result[255][a['k']:a['vt']]),'unstable guard')
        result[n]=raw
    return result

def physical(relative):
    need(0<=relative<135168,'out-of-range virtual address')
    if relative<131072:
        h,delta=divmod(relative,32768)
        return 67584*h+33792+delta
    h,delta=divmod(relative-131072,1024)
    return 67584*h+66560+delta

def logical(addr,read_access=False):
    need(BASE<=addr<BASE+SPAN,'outside KV allocation')
    h,d=divmod(addr-BASE,67584)
    need(d>=33792,'access to K or its scale')
    if d<66560:return BASE+32768*h+d-33792
    need(not read_access,'read outside V rows')
    return BASE+131072+1024*h+d-66560

def translate(row):
    y=dict(row)
    for ch in ('ar','aw'):
        if row[ch+'valid']:
            a=row[ch+'addr']
            y[ch+'addr']=logical(a,ch=='ar')
            need(BASE+physical(y[ch+'addr']-BASE)==a,'noninvertible host address')
    return y

def replay(frame,key,t,ram,expected,meta,commands,*,bundle=1):
    def accepted(ch):return [r for r in frame if r[ch+'valid'] and r[ch+'ready']]
    ar,r,aw,w,b,o=map(accepted,('ar','r','aw','w','b','out'))
    need(len(aw)==len(w)==len(b)==meta['ack']+4 and
         len(ar)==512 and len(r)==len(o)==8192,'unmatched bus')
    # AW and W may arrive on different clocks. Index transactions in bus
    # order, then apply the strobed bytes at the later handshake. V reads
    # must see exactly the image after earlier writes, before a WC drain.
    events=[]
    for i,x in enumerate(r):
        ix=i//16
        a=ar[ix]['araddr']-BASE+16*(i%16)
        need(ar[ix]['arlen']==15 and ar[ix]['cycle']<x['cycle'],'read origin')
        events.append((x['cycle'],0,a,x['rdata'],65535))
    for y,z in zip(aw,w):
        need(y['awlen']==0,'unexpected burst write')
        events.append((max(y['cycle'],z['cycle']),1,y['awaddr']-BASE,z['wdata'],z['wstrb']))
    for tick,do_write,a,data,mask in sorted(events):
        need(0<=a<SPAN and a%16==0 and a%67584>=33792,'out of range at '+str(tick))
        block=data.to_bytes(16,'little')
        if do_write:
            for j in range(16):
                if (mask>>j)&1:ram[a+j]=block[j]
        else:need(ram[a:a+16]==block,'bad physical read '+hex(BASE+a))
    active=t%256
    live=expected[t+1]
    out_bytes=b''.join(x['outdata'].to_bytes(16,'little')for x in o)
    rows=[];delta=0
    for j,a in enumerate(addresses(0)):
        k,vt,vs=a['k'],a['vt'],a['vs']
        need(ram[k:vt]==live[k:vt],'K or its scale was modified')
        need(ram[vs:vs+1024]==live[vs:vs+1024],'missed scale')
        need(out_bytes[j*32768:(j+1)*32768]==live[vt:vs],'stale output for host head')
        delta+=sum(x!=y for x,y in zip(ram[vt:vs],live[vt:vs]))
        q=commands[j]
        need(q['t']==t and q['h']==j and q['stride']==(256 if key=='fifo'else 1)
             and bundle in (1,2,4) and 0<=q['at']<meta['update'] and
             (q['at']==0 if j==0 else (commands[j-1]['at']==q['at'] if j%bundle else
                commands[j-1]['at']<q['at'])),'QST handoff order')
        code=vt+active
        scale=vs+4*active
        first_code=BASE+code//16*16
        first_scale=BASE+scale//16*16
        def write_to(dest):
            hit=[i for i,x in enumerate(aw) if x['awaddr']==dest]
            need(len(hit)<=1,'duplicate head sample')
            if not hit:return -1,0,-1
            i=hit[0]
            return max(aw[i]['cycle'],w[i]['cycle'])-frame[0]['cycle'],w[i]['wstrb'],b[i]['cycle']-frame[0]['cycle']
        sw,sm,sb=write_to(first_scale);cw,cm,cb=write_to(first_code)
        need(q['at']<sw<sb<meta['update'] and sm==15<<(4*(active%4)),'wrong scale handshake')
        need((cw>=0)==bool(meta['idle']) and ar[128*j]['araddr']==BASE+vt,'first code write or row')
        idx=2048*j+active//16
        lane=active%16
        rows.append(dict(path=key,t=t,head=j,slot=active,qst_at=q['at'],qst_stride=q['stride'],
             host_v_offset=code,host_vs_offset=scale,v_byte=f'0x{BASE+code:08X}',
             v_aw=f'0x{first_code:08X}' if cw>=0 else 'none',v_mask=f'0x{cm:04X}',
             v_at=cw,v_b=cb,vs_aw=f'0x{first_scale:08X}',vs_mask=f'0x{sm:04X}',vs_at=sw,vs_b=sb,
             ar=f'0x{ar[j*128]["araddr"]:08X}',ddr=(r[idx]['rdata']>>(8*lane))&255,
             core=(o[idx]['outdata']>>(8*lane))&255,published=meta['idle']))
    need(bool(delta)==(not meta['idle']) and (meta['idle']==0 or ram==live),'host publication mismatch')
    return rows,delta

def check_map(out):
    raw=read(out/'mapper/run.log')
    log_pass(raw,'head_map')
    need(items(raw,'MAP')==[dict(regions=3,writes=25344,reads=1536,page_ends=96,rejected=256)],'mapping sweep')

def check(out,verify=True,host=False,registered=False):
    if host:place(out,True)
    snapshots=images(out);check_map(out)
    results=[];steps=[];summary=[];failures=[]
    saved=load_int(SAVED/'payload/steps.csv')
    for key in KEYS:
        d=out/key
        c=payload.case(key)
        raw=read(d/(c.key+'.log'))
        need('analyzing module head_window' in read(d/'compile.log') and
             'Built simulation snapshot' in read(d/'elab.log') and
             items(raw,'PER_HEAD')==[dict(base=BASE,stride=67584,vt=33792,vs=66560)],'not a per-head run')
        phase=items(raw,'HEADS');cmd=items(raw,'HCMD')
        data=payload.raw_log(d,key,'port' if registered else True)
        baseline=[z for z in saved if z['name']==c.name]
        need(len(phase)==len(data)==len(baseline)==3 and len(cmd)==12,'host case coverage')
        ram=bytearray(snapshots[255]);total=0;checked=0
        frames=groupby(bus_stats.data_file(d/'payload.csv'),lambda x:x['token'])
        for ix,(t,r) in enumerate(frames):
            need(ix<3 and t==255+ix,'invalid position')
            frame=list(r);stats=bus_stats.profile(frame)[2]
            s=data[ix];p=phase[ix]
            need(all(s[k]==baseline[ix][k]for k in baseline[ix]) and s['t']==p['t']==t and
                 p['end_tick']==stats['cycles']==s['total'] and frame[0]['cycle']==total and
                 p['arm']==s['update']<p['last_out']<p['end_tick'] and
                 s['idle']==p['pub'] and 0<p['reply']<p['end_tick'],'changed release or timing')
            if key=='wc16' and s['idle']:
                need(max(p['last_out'],p['reply'])<p['commit']==p['end_tick']-1,'premature commit')
            else:need(p['commit']==-1 and p['reply']<p['arm'],'unexpected drain')
            actual,delta=replay(frame,key,t,ram,snapshots,s,cmd[4*ix:4*ix+4])
            original=[translate(y)for y in frame]
            check=payload.checked_step(original,key,t,BASE,256 if t==257 and key=='wc16'else t,t==257,stats)
            need(check['cycles']==s['total'] and check['v_writes']==s['ack'],'physical payload witness')
            summary.append(dict(path=key,**p,disagreements=delta,k_guard_bytes=135168,
                 v_writes=check['v_writes'],enabled=check['enabled'],matched_results=s['final']))
            results.extend(actual)
            steps.append(dict(path=key,**{k:s[k]for k in baseline[ix]}))
            total+=s['total'];checked+=1
        need(checked==3 and ram==snapshots[258],'missing final images')
        for k in (1,8):
            neg=endpoint.Case(f'bad{k}',n=1,v=c.v)
            log=read(d/'negative'/(neg.key+'.log'))
            need(items(log,'PER_HEAD')==[dict(base=BASE,stride=67584,vt=33792,vs=66560)]
                 and items(log,'HEAD_PORT')==([dict(rs=1)]if registered else []),'wrong negative circuit')
            fail=endpoint.negative(d/'negative',key,neg,k)
            if k==1:fail['test']='base_plus_128'
            failures.append(fail)
    for name,a,why in [('no_translation',BASE,'access to K'),('into_ks',BASE+32768,'access to K'),
                       ('read_vs',BASE+66560,'read outside V'),('past_end',BASE+SPAN,'outside KV')]:
        try:logical(a,True)
        except RuntimeError as e:need(why in str(e),'incorrect address rejection')
        else:raise RuntimeError('address error missed '+name)
    need(len(results)==24 and len(summary)==6 and len(failures)==4,'head mapping coverage')
    for name,records in [('handoff',results),('steps',steps),('audit',summary),('faults',failures)]:
        report(out/(name+'.csv'),records,verify)
    print(csv_text(summary),flush=True)

def score(out,verify=True):
    rows=[]
    for file in ['alignment.csv','offsets.csv','handoff.csv','audit.csv','steps.csv','faults.csv']+[
            str(key)+'/payload.csv' for key in KEYS]:
        a=out/file
        b=SAVED/'heads'/file
        need(a.read_bytes()==b.read_bytes(),'physical behavior changed '+file)
        rows.append(dict(file=file,bytes=a.stat().st_size,sha256=digest(a)))
    report(out/'match.csv',rows,verify)
    print('PASS: same physical events including all stalls.',flush=True)

def run_one(out,key,resume,registered):
    binding='port' if registered else True
    payload.run_one(out,key,resume,heads=binding)
    d=out/key
    # The same compiled design must refuse range and last-response faults.
    # Use a fresh build only for these negative tests, with its own logs.
    neg=d/'negative';neg.mkdir(exist_ok=resume)
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='host_neg_')as td:
        w=payload.build(Path(td),neg,key,heads=binding)
        for k in (1,8):
            c=endpoint.Case(f'bad{k}',n=1,v=payload.PATHS[key])
            endpoint.execute(w,neg,key,c,k)

def run(out,jobs,resume,registered=False):
    place(out,False)
    report(out/'sources.csv',origins(),False)
    images(out)
    d=out/'mapper';d.mkdir(exist_ok=resume)
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='head_map_')as td:
        w=Path(td)
        try:
            compile_sim(w,[HERE/'head_window.sv',HERE/'tb_head_map.sv'],'tb_head_map')
            simulate(w,{})
        finally:
            for f in ('compile.log','elab.log','run.log'):
                if (w/f).is_file():shutil.copyfile(w/f,d/f)
    check_map(out)
    with ThreadPoolExecutor(jobs)as pool:
        pending=[pool.submit(run_one,out,key,resume,registered)for key in KEYS]
        for f in pending:f.result()
    check(out,False,registered=registered);check(out,True,True,registered)
    if registered and (SAVED/'heads/audit.csv').is_file():score(out,False);score(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','resume','check','score'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--host',action='store_true',help='recreate the host images using OpenTPU and numpy')
    p.add_argument('--port',action='store_true',help='include the two address registers inside the module')
    p.add_argument('--jobs',type=int,choices=(1,2),default=1)
    a=p.parse_args()
    kind='head_port'if a.port else 'heads'
    if a.action=='check':
        out=a.folder or SAVED/kind
        check(out,host=a.host,registered=a.port)
        if a.port:score(out)
    else:
        if a.action!='score':tools()
        out=a.folder if a.action in ('resume','score') else dest(kind)
        need(out and out.resolve().parent==(LAB/'runs').resolve() and
             re.fullmatch('stream_'+kind+r'_\d{8}_\d{6}_\d+',out.name),'use the original run directory')
        if a.action=='score':
            need(a.port,'only the registered run is cross-scored')
            check(out,registered=True);score(out,False);score(out)
        else:run(out,a.jobs,a.action=='resume',a.port)
