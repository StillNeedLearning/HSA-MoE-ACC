"""Replay a real V layout handoff through files, preserving the pause timeline.

The mover and the two consumers run as separate XSim snapshots. Exchange the
actual 8192 words, including the slot evicted by the first update. No CPU
copy time is charged: the files connect simulations, not the proposed RTL.
"""
from common import *
from session import Case,tape,summarize
from concurrent.futures import ThreadPoolExecutor,as_completed
from dataclasses import dataclass,replace
from functools import lru_cache
from analysis import load_int,pct
import argparse,assembled,mix,readers,whole,window_batch,vectors

def cases(short):
    if not short:yield Case('periodic',n=144,first=256)
    for s in ((20261223,) if short else (20261223,20261226)):
        yield Case('slow_'+str(s),n=2 if short else 80,first=256,mode=5,p=20,seed=s)

def branches(c):
    yield replace(c,name=c.name+'_move',v=2)
    yield replace(c,name=c.name+'_every',fence=1)
    yield replace(c,name=c.name+'_group')

@lru_cache(None)
def image(nxt,grouped):
    need(256<=nxt<=513,'history extent')
    rows=read(LAB/'data/incoming.hex').splitlines()
    # Build the last 256 physical slots independently from the mover.
    slots=[None]*256
    for t in range(nxt-256,nxt):
        slots[t%256]=b''.join(bytes.fromhex(x)[::-1] for x in rows[32*t:32*t+32])
    need(all(len(x)==512 for x in slots),'input vector length')
    if grouped:payload=b''.join(x[d:d+16] for d in range(0,512,16) for x in slots)
    else:payload=b''.join(bytes(col) for col in zip(*slots))
    need(len(payload)==131072,'snapshot size')
    return '\n'.join(payload[i:i+16][::-1].hex() for i in range(0,len(payload),16))+'\n'

def verify_image(f,nxt,grouped):
    need(read(f).lower()==image(nxt,grouped),'wrong snapshot '+str(f))

def build(work,out):
    for key in ('mover','consumer','packed'):
        (out/key).mkdir(exist_ok=True)
    m=work/'move'
    m.mkdir()
    src=m/'src'
    src.mkdir()
    flags=''.join(chr(96)+'define '+k+'\n' for k in ('CONTIGUOUS_GROUP','WITH_HANDOFF'))
    top=src/'tb_layout.sv'
    top.write_text(flags+read(HERE/top.name),encoding='ascii')
    compile_sim(m,[LAB/'rtl/otpu_axi_rs.sv',HERE/'layout_tile.sv',top],'tb_layout')
    for f in ('compile.log','elab.log'):shutil.copyfile(m/f,out/'mover'/f)
    whole.build(work/'linear',out/'consumer','linear4',1,1,linear=True,extra=4,reader=True,handoff=True)
    comb=work/'combined'
    comb.mkdir()
    mix.build(comb,out/'packed',16,owner=True,window=True,assembled=True,route=2,interleaved=True,handoff=True)

def install(stage,job,before):
    shutil.copytree(stage/'xsim.dir/stream',job/'xsim.dir/stream')
    shutil.copyfile(LAB/'data/incoming.hex',job/'incoming.hex')
    shutil.copyfile(before,job/'before.hex')

def verify_move(d,c,back,prior):
    key='back' if back else 'forward'
    nxt=c.first+(c.n if back else 0)
    log=read(d/(key+'.log'))
    log_pass(log,key)
    r,=items(log,'MOVE')
    need(items(log,'CONTIGUOUS')==[dict(tiles=32,bytes=131072)] and
         items(log,'REMAP')==[dict(next=nxt,phase=prior,reverse=back,source=8192,target=8192)] and
         (r['mode'],r['delay'],r['reverse'],r['errors'],r['published'],r['bursts'])==
         (c.mode,c.delay,back,0,1-back,512) and r['total']==r['read']+r['write']+1,'remap counters')
    verify_image(d/(key+'.hex'),nxt,not back)
    return r['total']

def migrate(w,d,c,back,prior):
    key='back' if back else 'forward'
    nxt=c.first+(c.n if back else 0)
    src=d/((c.key+'.hex') if back else 'original.hex')
    verify_image(src,nxt,bool(back))
    with tempfile.TemporaryDirectory(dir=w,prefix='bridge_') as td:
        j=Path(td)
        install(w/'move',j,src)
        # Offset the replay by all counted cycles of the previous stages.
        timeline=tape(c.p or 20,c.seed or 20261223,prior+65536 if c.mode>=4 else 65536)
        (j/'pause.hex').write_text(timeline[-65536*3:],encoding='ascii',newline='\n')
        simulate(j,dict(mode=c.mode,delay=c.delay,next=nxt,back=back,phase=prior))
        shutil.copyfile(j/'run.log',d/(key+'.log'))
        log_pass(read(j/'run.log'),key)
        shutil.copyfile(j/'after.hex',d/(key+'.hex'))
    return verify_move(d,c,back,prior)

@dataclass(frozen=True)
class Continuation(Case):
    phase:int=0
    @property
    def size(self):
        # A short suffix can start hundreds of thousands of clocks into
        # a session. Include the prefix before indexing the random tape.
        n=super().size
        return min(1048576,self.phase+n) if self.mode>=4 else n

def scheduled(c,phase):
    need(phase>=0 and (c.mode<4 or phase<1048576),'start outside the available trace')
    return Continuation(**{k:getattr(c,k) for k in Case.__dataclass_fields__},phase=phase)

def parse_branch(d,c,phase):
    c=scheduled(c,phase)
    path=d/(c.key+'.log')
    log=read(path)
    grouped=c.v==2
    if grouped:
        values=readers.parse(d,'linear4',c,16)
        need(all(r['changes']==0 and r['gap_cycles']==0 for r in values),'B jumps')
    else:
        need(items(log,'REGISTERED_WINDOW')==[dict(version=2)] and
             items(log,'BANK_XOR')==[dict(group=16,rows=512,width=32)]*3,'wrong combined RTL')
        need(c.v in (4,6),'unknown original layout')
        values=assembled.parse(d,c,int(c.v==6))
    elapsed=sum(r['total'] for r in values)
    need(items(log,'IMPORTED')==[dict(words=8192,first=c.first,phase=phase,b=int(grouped))] and
         items(log,'EXPORTED')==[dict(words=8192,next=c.first+c.n,phase=phase+elapsed,b=int(grouped))],
         'timeline mismatch')
    if c.mode>=4:need(phase+elapsed<=c.size,'random sequence overflow')
    for i,r in enumerate(values):
        due=c.v!=6 or c.fence==1 or (r['t']+1)%16==0 or i==c.n-1
        need(r['idle']==int(due) and r['ack']==r['aw']==(32 if grouped else 512 if due else 0) and
             r['scales']==4 and r['acc']==0 and r['final']==2048,'missing commit')
    verify_image(d/(c.key+'.hex'),c.first+c.n,grouped)
    return values

def negative(d):
    log=read(d/'wrong_snapshot.log')
    need('Fatal: SNAPSHOT_MISMATCH word=0' in log and len(re.findall(r'(?mi)^Fatal:',log))==1 and
         not any(items(log,x) for x in ('IMPORTED','QTRACE','STEP','EXPORTED')) and 'ALL PASS' not in log,
         'bad image was not rejected')

def consume(w,d,c,phase,bad=False):
    c=scheduled(c,phase)
    grouped=c.v==2
    stage=w/('linear' if grouped else 'combined')
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as td:
        j=Path(td)
        install(stage,j,d/('forward.hex' if grouped else 'original.hex'))
        if bad:
            f=j/'before.hex'
            s=read(f)
            f.write_text(s[:31]+format(int(s[31],16)^1,'x')+s[32:],encoding='ascii',newline='\n')
        shutil.copyfile(HERE/'qst.hex',j/'qst.hex')
        vectors.make(j,c.first,c.n,c.q,False)
        if c.mode>=4:(j/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        opts=dict(probe=0,authorized=1,jump=16) if grouped else dict(**window_batch.opts(4),sabotage=0)
        if c.v==4:opts['scan']=0
        simulate(j,dict(**c.options,**opts,phase=phase),seconds=10800)
        if bad:
            shutil.copyfile(j/'run.log',d/'wrong_snapshot.log')
            negative(d)
            return
        shutil.copyfile(j/'run.log',d/(c.key+'.log'))
        log_pass(read(j/'run.log'),c.name)
        shutil.copyfile(j/'after.hex',d/(c.key+'.hex'))
    return parse_branch(d,c,phase)

def branch(w,d,c,resume):
    phase=0
    if c.v==2:
        phase=migrate(w,d,c,0,0)
        if c.name.startswith('slow_20261223'):
            consume(w,d,replace(c,n=2),phase,bad=True)
    if resume and (d/(c.key+'.hex')).exists():
        rows=parse_branch(d,c,phase)
    else:rows=consume(w,d,c,phase)
    cycles=sum(x['total'] for x in rows)
    back=migrate(w,d,c,1,phase+cycles) if c.v==2 else 0
    print(c.key,'forward',phase,'body',cycles,'back',back,flush=True)

def check(out,verify=True,short=False):
    stats=[];events=[];comparisons=[];prefixes=[]
    for base in cases(short):
        d=out/base.name
        moved,every,group=branches(base)
        verify_image(d/'original.hex',base.first,False)
        if base.seed==20261223:negative(d)
        front=verify_move(d,moved,0,0)
        data=[]
        for c in (moved,every,group):
            r=parse_branch(d,c,front if c.v==2 else 0)
            data.append(r)
            stats.append(summarize(c,r))
            for x in r:
                events.append({k:x[k] for k in ('name','t','q','variant','group','banks','mode','seed','fence',
                    'update','read','drain','total','aw','ack','idle','scales','final','forwarded')})
        b,w,g=[s['cycles'] for s in stats[-3:]]
        back=verify_move(d,moved,1,front+b)
        for c in (every,group):
            need(read(d/(c.key+'.hex')).lower()==read(d/'back.hex').lower(),'return differs from original format')
        sb=sw=sg=0
        crossings=[]
        for i,(xb,xw,xg) in enumerate(zip(*data),1):
            need(xb['t']==xw['t']==xg['t']==base.first+i-1,'token mismatch')
            sb+=xb['total'];sw+=xw['total'];sg+=xg['total']
            if sw>front+sb:crossings.append(i)
            prefixes.append(dict(condition=base.name,n=i,t=xb['t'],wc_every=sw,b_with_move=front+sb,
                b_ahead=sw-front-sb,wc_group=sg if xg['idle'] else 'pending'))
        need((sb,sw,sg)==(b,w,g),'incomplete prefix sums')
        if not short and base.seed in (0,20261223):
            old=load_int(SAVED/'cadence/pairs.csv')
            first,=[r for r in old if r['condition']==('m1' if base.mode==1 else 'm5_s20261223') and r['interval']==1]
            need(first['wc']==sum(x['total'] for x in data[1][:17]) and first['move_to_b']==front,'17-step replay')
            projected=first['steps_to_beat_wc']
        else:projected='na'
        comparisons.append(dict(condition=base.name,n=base.n,first=base.first,seed=base.seed,move=front,
             b_body=b,back=back,b_with_move=front+b,b_roundtrip=front+b+back,wc_every=w,wc_group=g,
             projected_crossing=projected,first_win=crossings[0] if crossings else 'none',
             sustained_win=(1+max([0]+[k for k in range(1,base.n+1) if k not in crossings])
                            if base.n in crossings else 'none'),
             gain_after_move=w-front-b,gain_after_return=w-front-b-back,
             wc_group_advantage=front+b-g,move_pct_vs_every=f'{pct(w,front+b):.5f}'))
    need(len(events)==(6 if short else 912) and len(prefixes)*3==len(events),'long-run coverage')
    for key,rows in (('steps',events),('sessions',stats),('pairs',comparisons),('prefixes',prefixes)):
        report(out/(key+'.csv'),rows,verify)
    print(csv_text(comparisons),flush=True)

def run(out,jobs,short,resume):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='handoff_') as td:
        w=Path(td)
        build(w,out)
        with ThreadPoolExecutor(jobs) as pool:
            tasks=[]
            for base in cases(short):
                d=out/base.name
                d.mkdir(exist_ok=resume)
                (d/'original.hex').write_text(image(base.first,False),encoding='ascii',newline='\n')
                tasks.extend(pool.submit(branch,w,d,c,resume) for c in branches(base))
            try:
                for t in as_completed(tasks):t.result()
            except Exception:
                for t in tasks:t.cancel()
                raise
    check(out,False,short)
    check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','demo','resume'),nargs='?',default='check')
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3,4,5),default=3)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'handoff')
    else:
        tools()
        out=a.folder if a.action=='resume' else dest('bridge_demo' if a.action=='demo' else 'handoff')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and out.name.startswith(
             'stream_bridge_demo_' if a.action=='demo' else 'stream_handoff_'),'use the original runs folder')
        run(out,a.jobs,a.action=='demo',a.action=='resume')
