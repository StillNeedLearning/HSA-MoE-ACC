"""Measure OpenTPU's native two-channel gather and partial-beat fills in XSim.

This does not model LiteDRAM timing or a Zynq AXI port. The source is an
actual QST. Each step drains the native write port before a B scan. While
WC data are still private, check the forwarded 16-byte lane of every row.
Only compare storage paths within one configuration. Row is a traffic
control only (time-first V, no transpose or MXU).
"""
from common import *
from qst import QUANT
from session import CORE
from dataclasses import dataclass
from functools import lru_cache
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
import payload,argparse,hashlib,native_gather

NATIVE=QUANT.parents[1]/'mem/otpu_native_dram.sv'
METHODS=('column','wc16','grouped','row')
def compatibility(s):
    """Vivado 2024.2 requires declaration order and a single driver of always_ff.

    In the scratch copy, move three declarations. Only in the simulation
    checker that initializes rst_seen, use plain always at the same posedge.
    Keep the initial, edge, assignment types, comparisons and all assertions.
    """
    anchor='  logic [NH-1:0] wnz [NCH];\n'
    decl=('  logic b_out, b_any, b_pl, b_ov;\n','  logic [NCH-1:0] alv, a_ld;\n',
          '  logic [NH-1:0] h_ik [NCH], h_dk [NCH], h_iv [NCH];\n')
    need(all(s.count(v)==1 for v in (*decl,anchor)),'upstream declaration drift')
    t=s
    for q in decl:t=t.replace(q,'')
    t=t.replace(anchor,anchor+''.join(decl))
    need(sorted(t.splitlines())==sorted(s.splitlines()),'only the declaration order may change')
    monitor="  initial rst_seen = 1'b0;\n  always_ff @(posedge clk) begin\n    if (rst) rst_seen <= 1'b1;"
    need(t.count(monitor)==1,'upstream monitor drift')
    return t.replace(monitor,monitor.replace('always_ff','always'))

@dataclass(frozen=True)
class Setup:
    label:str
    width:int=1
    fill:int=1
    hashed:int=1
    depth:int=32
    @property
    def params(self):
        return dict(SWW=self.width,FILL=self.fill,HASH=self.hashed,WQD=self.depth)

@dataclass(frozen=True)
class Trial:
    method:str
    condition:str='fast'
    first:int=256
    n:int=17
    rd:int=8
    wr:int=8
    gate:int=0
    damage:int=0
    @property
    def mode(self):return METHODS.index(self.method)
    @property
    def name(self):return self.condition+'_'+self.method
    @property
    def options(self):return dict(mode=self.mode,first=self.first,steps=self.n,read=self.rd,
                                  write=self.wr,gate=self.gate,damage=self.damage)

def cases(short):
    if short:
        yield Setup('default'),[Trial(m,n=2) for m in METHODS]
        return
    base=[Trial(m) for m in METHODS]
    lag=[Trial(m,'late',rd=64,wr=24,gate=1) for m in METHODS[:3]]
    edge=[Trial(m,'wrap',first=510,n=3,rd=64,wr=24,gate=1) for m in METHODS[:3]]
    neg=[Trial('wc16','wrong',n=1,damage=1)]
    yield Setup('default'),base+lag+edge+neg
    yield Setup('wide',width=4),base+lag
    yield Setup('mask',fill=0),base[:3]+lag
    yield Setup('plain',hashed=0),[base[0],lag[0]]
    yield Setup('small',depth=4),lag

@lru_cache(30)
def image(kind,end):
    need(256<=end<=513,'invalid V history')
    pos,scales=payload.source()
    v=[None]*256
    for t in range(end-256,end):v[t%256]=t
    # Do not use the RTL's hashed address map for the reference image.
    if kind=='row':vs=b''.join(pos[t] for t in v)
    elif kind=='grouped':
        vs=b''.join(pos[t][j:j+16] for j in range(0,512,16) for t in v)
    else:vs=b''.join(bytes(col) for col in zip(*(pos[t] for t in v)))
    sc=b''.join(scales[4*t+h].to_bytes(4,'little') for h in range(4) for t in v)
    buf=vs+sc
    need(len(buf)==135168,'bad snapshot')
    return ''.join(buf[k:k+64][::-1].hex()+'\n' for k in range(0,len(buf),64))

def transformed():
    return compatibility(read(NATIVE))

def provenance():
    return [dict(file=p.name,source=digest(p),adapted=hashlib.sha256(transformed().encode()).hexdigest()
                 if p==NATIVE else digest(p),moved_declarations=3 if p==NATIVE else 0,
                 changed_checker_keyword=int(p==NATIVE)) for p in (NATIVE,QUANT)]

def build(w,d,config,reuse=0,mx_depth=0,schedule=False,*,row_test=False):
    need(not row_test or (schedule and config.width==1),'multi-row uses SWW=1 with real MXU')
    need(not schedule or mx_depth,'command schedule needs a real MXU')
    src=w/'src';src.mkdir()
    dram=src/NATIVE.name
    dram.write_text(transformed(),encoding='utf-8',newline='\n')
    vc=src/'vcombine.sv'
    vc.write_text(''.join(chr(96)+'define '+k+'\n' for k in
       ('BANK_XOR','WITH_STACK','WITH_SCAN_FLUSH'))+read(HERE/'vcombine.sv'),encoding='ascii')
    files=[*[LAB/'rtl'/(k+'.sv') for k in CORE[:7]],QUANT,dram,vc]
    params=config.params
    if mx_depth:
        need(reuse and mx_depth in (16,32,64,128,256,512,1024),'MXU depth')
        params['MXD']=mx_depth
        files.extend(LAB/'rtl'/(k+'.sv') for k in CORE[7:9])
        files.append(HERE/'native_forward.sv')
        shutil.copyfile(HERE/'native_compute.svh',w/'native_compute.svh')
        if schedule:shutil.copyfile(HERE/'native_schedule.svh',w/'native_schedule.svh')
    if reuse:
        top=src/'tb_native.sv'
        define=chr(96)+'define NATIVE_COMPUTE\n' if mx_depth else ''
        if schedule:define+=chr(96)+'define ADVANCE_MM\n'
        if row_test:
            define+=chr(96)+'define ROW_BATCH\n'
            files.append(HERE/'qst_rows.sv')
            if config.depth in (4,8,16):
                define+=chr(96)+'define TRACE_SW\n'
                shutil.copyfile(HERE/'native_gather.svh',w/'native_gather.svh')
            for f in ('rows_bind.svh','rows_update.svh'):shutil.copyfile(HERE/f,w/f)
        top.write_text(define+chr(96)+'define WITH_REUSE\n'+read(HERE/'tb_native.sv'),encoding='ascii')
        shutil.copyfile(HERE/'native_reuse_bind.svh',w/'native_reuse_bind.svh')
        control=src/'native_reuse.sv'
        control.write_text(define+read(HERE/'native_reuse.sv'),encoding='ascii')
        files.extend([control,top])
        params['DEPTH']=reuse
    elif config.depth in (4,8,16):
        top=src/'tb_native.sv'
        top.write_text(chr(96)+'define TRACE_SW\n'+read(HERE/'tb_native.sv'),encoding='ascii')
        shutil.copyfile(HERE/'native_gather.svh',w/'native_gather.svh')
        files.append(top)
    else:files.append(HERE/'tb_native.sv')
    try:
        compile_sim(w,files,'tb_native',params)
    finally:
        for name in ('compile.log','elab.log'):
            if (w/name).exists():shutil.copyfile(w/name,d/name)

def execute(w,d,config,c,parser=None,join=None):
    with tempfile.TemporaryDirectory(dir=w,prefix='job_') as td:
        j=Path(td)
        shutil.copytree(w/'xsim.dir/stream',j/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,j/f.name)
        (j/'initial.hex').write_text(image(c.method,c.first),encoding='ascii',newline='\n')
        opts=c.options
        if join is not None:
            import vectors
            vectors.make(j,c.first,c.n,4,False)
            opts['join_reads']=int(join)
        try:
            simulate(j,opts)
        finally:
            for src,ext in (('run.log','.log'),('final.hex','.hex'),('transactions.csv','_traffic.csv')):
                if (j/src).exists():shutil.copyfile(j/src,d/(c.name+ext))
    rows=(parser or parse)(d,config,c)
    print(config.label,c.name,'clocks',sum(x['total'] for x in rows),'steps',len(rows),flush=True)

def parse(d,config,c,reuse=False):
    raw=read(d/(c.name+'.log'))
    need(items(raw,'NCONFIG')==[dict(mode=c.mode,first=c.first,n=c.n,rd=c.rd,wr=c.wr,gate=c.gate,
          width=config.width,hash=config.hashed,fill=config.fill,depth=config.depth)],'native parameters '+c.name)
    rows=items(raw,'NSTEP')
    if c.damage:
        reason={1:'forward mismatch t=256 row=0',2:'EXPECTED_REVOKE_AFTER_ALL_512',
                3:'EXPECTED_BAD_MASK_37',4:'EXPECTED_UNAUTHORIZED'}[c.damage]
        need(not rows and 'ALL PASS' not in raw and
             re.search('(?im)^Fatal: '+reason+r'\b',raw),'unexpected failure, expected '+reason)
        return []
    log_pass(raw,c.name)
    need(read(d/(c.name+'.hex')).lower()==image(c.method,c.first+c.n),'final 132 KiB image '+c.name)
    need(len(rows)==c.n,'native steps')
    pos,_=payload.source()
    pending=[]
    sb=4*config.width
    trace={}
    if config.depth in (4,8,16) and not reuse:
        trace,_=native_gather.replay(d,c,config.depth,config.width)
    for t,x in enumerate(rows,c.first):
        slot=t%256
        wc=c.method=='wc16'
        if wc:pending.append(t)
        mask=sum(1<<(j%16) for j in pending)
        stale=sum(any(pos[l][j]!=pos[l-256][j] for l in pending) for j in range(512))
        last=wc and (slot%16==15 or t==c.first+c.n-1)
        sw=(512*len({(l%16)//sb for l in pending}) if last else 0) if wc else (
            512 if c.method=='column' else 512//sb)
        addresses=[131072+1024*h+4*slot for h in range(4)]
        if c.method=='column' or last:addresses.extend(j*256+slot for j in range(512))
        if c.method=='grouped':addresses.extend(j*4096+16*slot for j in range(32))
        if c.method=='row':addresses.extend(512*slot+64*j for j in range(8))
        need(len({a//64 for a in addresses})==len(addresses),'distinct native beats')
        counts=Counter(a//64%2 ^ ((a//128).bit_count()%2 if config.hashed else 0) for a in addresses)
        full=c.method=='row' or reuse
        if reuse:
            need(wc,'only WC supports reading and merging')
            sw=0
        v=len(addresses)-4
        if trace:
            recorded=trace[t]
            need(recorded['distinct']==v and recorded['inputs']==sw and
                 recorded['writes']==v+recorded['extra'],'SW gather replay mismatch')
            v=recorded['writes']
            counts={i:recorded['c'+str(i)]for i in (0,1)}
        expected=dict(t=t,reqs=sw+4,codes=sw,scales=4,r_v=v*config.fill*(not full),r_s=4*config.fill,
                      w_v=v,w_s=4,partial=(4+v*(not full))*(1-config.fill),c0=counts[0],c1=counts[1],
                      scan=2048,mask=mask,forwarded=512*wc,stale=stale,flush=int(last),
                      released=int(not wc or last))
        for k,value in expected.items():need(value==x[k],str((config,c,t,k,value,x[k])))
        need(x['total']==x['update']+x['read']+x['drain'] and x['read']>=1024+c.rd and
             x['update']>0 and (x['drain']>0)==last and x['stalls']>=0,'step times')
        if last:pending.clear()
    need(not pending,'unpaid tail')
    return rows

def check(out,verify=True,short=False):
    totals=[];steps=[];pair=[];saved={};replay=[];splits=[]
    report(out/'source.csv',provenance(),verify)
    for config,trials in cases(short):
        d=out/config.label
        for fn in ('compile.log','elab.log'):
            s=read(d/fn)
            need('ERROR:' not in s and ('analyzing module tb_native' in s if fn=='compile.log'
                else 'Built simulation snapshot' in s),'native compile or elaboration')
        for c in trials:
            rows=parse(d,config,c)
            if c.damage:continue
            if config.depth==4:
                rec,dups=native_gather.replay(d,c,config.depth)
                replay.extend(rec.values());splits.extend(dups)
            a=dict(setup=config.label,condition=c.condition,method=c.method,width=config.width,
                   fill=config.fill,hashed=config.hashed,depth=config.depth,first=c.first,n=c.n,rd=c.rd,wr=c.wr,gate=c.gate)
            steps.extend(dict(**a,**r) for r in rows)
            sums={k:sum(r[k] for r in rows) for k in rows[0] if k not in ('t','mask','released')}
            r=dict(**a,**sums,worst=max(y['total'] for y in rows),
                   updates=sums['update']+sums['drain'],v_command_bytes=64*(sums['r_v']+sums['w_v']),
                   useful_v=c.n*512)
            totals.append(r)
            saved.setdefault((config.label,c.condition),{})[c.method]=r
    for (label,condition),group in saved.items():
        if len(group)<3:continue
        a,b,g=(group[m] for m in METHODS[:3])
        need(all((x['first'],x['n'],x['rd'],x['wr'],x['gate'])==
          (a['first'],a['n'],a['rd'],a['wr'],a['gate']) for x in group.values()),'native pairing')
        pair.append(dict(setup=label,condition=condition,n=a['n'],
            **{m+k:group[m]['total' if not k else k[1:]] for k in ('','_updates','_read','_w_v','_r_v')
               for m in METHODS[:3]},wc_saved=f"{100*(a['total']-b['total'])/a['total']:.3f}",
            b_saved=f"{100*(a['total']-g['total'])/a['total']:.3f}"))
    need((len(totals),len(steps),len(pair))==((4,8,1) if short else (28,434,8)),'native coverage')
    if not short:
        for condition in ('fast','late'):
            orig=saved['default',condition]['column']
            plain=saved['plain',condition]['column']
            need(abs(orig['c0']-orig['c1'])<=4*orig['n'] and max(plain['c0'],plain['c1'])>=orig['w_v'],
                 'channel interleave check')
        need(sum(x['stalls'] for x in totals)>0,'missing SW stalls')
        need((out/'default/fast_column.hex').read_bytes()==(out/'default/fast_wc16.hex').read_bytes(),
             'original vs WC final bytes')
        need(len(replay)==51 and splits and all(x['other_count']==4 and x['gap']>=5 for x in splits),
             'missing small-queue fragmentation witness')
        report(out/'gather.csv',replay,verify)
        report(out/'splits.csv',splits,verify)
    for fn,rows in (('sessions',totals),('steps',steps),('pairs',pair)):
        report(out/(fn+'.csv'),rows,verify)
    print(csv_text(pair),flush=True)

def run(out,jobs,resume,short):
    for config,trials in cases(short):
        d=out/config.label;d.mkdir(exist_ok=resume)
        todo=[]
        for c in trials:
            if resume and (d/(c.name+'.log')).exists() and (
               (d/(c.name+'.hex')).exists() or c.damage):parse(d,config,c)
            else:todo.append(c)
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='native_') as td:
            root=Path(td)
            build(root,d,config)
            with ThreadPoolExecutor(jobs) as pool:
                pending=[pool.submit(execute,root,d,config,c)for c in todo]
                try:
                    for f in as_completed(pending):f.result()
                except Exception:
                    for f in pending:f.cancel()
                    raise
    check(out,False,short);check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','demo','run','resume'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'native')
    else:
        tools()
        short=a.action=='demo'
        out=a.folder if a.action=='resume' else dest('native_demo' if short else 'native')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and
            re.fullmatch(('stream_native_demo_' if short else 'stream_native_')+r'\d{8}_\d{6}_\d+',out.name),
            'use the original native run folder')
        run(out,a.jobs,a.action=='resume',short)
