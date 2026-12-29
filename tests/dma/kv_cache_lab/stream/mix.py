"""Factorial check: QST, actual local completion, lookahead and shared-port draining."""
from common import *
from session import Case,tape,sources,summarize
from qst import QUANT,parse_qst
from scan import parse_scan
from guard import inspect
from concurrent.futures import ThreadPoolExecutor,as_completed
from dataclasses import replace
import vectors,argparse

STRATEGIES={'fifo':(4,0,0),'fifo_max':(4,4,0),'fifo_auto':(4,5,0),'wc':(6,0,0),
            'wc_max':(6,4,0),'wc_auto':(6,5,0),'combined':(6,5,1)}
def plans(short):
    if short:
        yield Case('demo',n=2),0,0,4,('fifo','wc','combined')
        return
    # Full sessions for normal and delayed writes. Same conditions as QST.
    yield Case('m1'),0,0,4,('fifo_auto','wc_auto','combined')
    for s in range(20261223,20261226):
        yield Case(f'm5_s{s}',mode=5,seed=s,p=20),0,0,4,('combined',)
    # All strategies use the same consumer, credit, R delay, QST and tail.
    for rd,pace,profile,mode in ((4,0,0,0),(64,0,0,0),(96,4,0,0),(96,1,0,0),(96,0,1,0),(120,0,0,4)):
        yield Case(f'rd{rd}p{pace}l{profile}m{mode}',n=2,rd=rd,mode=mode,p=20 if mode==4 else 0,
                   seed=20261226 if mode==4 else 0),pace,profile,4,tuple(STRATEGIES)
    for t in (254,510):
        yield Case(f'wrap{t}',first=t,n=min(4,513-t),mode=5,seed=20261227,p=35),0,0,4,('wc','combined')
    # Single-token endings are intentionally difficult for combining.
    for cost in (0,4,8):
        yield Case(f'end{cost}',n=1),0,0,cost,('fifo','wc','combined')
    yield Case('slow_end',n=1,mode=5,p=20,seed=20261223),0,0,4,('fifo','wc','combined')

def trials(short):
    for c,pace,prof,cost,strategies in plans(short):
        for name in strategies:
            v,policy,drain=STRATEGIES[name]
            case=replace(c,name=c.name+'_'+name,v=v)
            opts=dict(guardcase=0,probe=0,policy=policy,pace=pace,latprof=prof,
                      shared=1,turn=cost,batch=3,scan=drain,inject=0)
            yield c.name,name,case,opts

def build(stage,out,group=16,owner=False,window=False,rate=False,assembled=False,route=0,interleaved=False,handoff=False,refill=False,endpoint=0,linked=False,release=False,feedback=False,pressure=False,light=False):
    prefix=stage/'source'
    prefix.mkdir()
    macro=''.join(chr(96)+'define '+key+'\n' for key in
                  ('WITH_QST','WITH_GUARD','WITH_LOOKAHEAD','FILTER_SLOW','WITH_SCAN_FLUSH','WITH_STACK'))
    if owner:macro+=chr(96)+'define WITH_OWNER\n'
    need(not light or feedback,'light control requires the same fabric as feedback')
    if light:macro+=chr(96)+'define LIGHT_WINDOW\n'
    if feedback:
        need(window and linked and release,'full-window feedback must drive a protected endpoint')
        macro+=chr(96)+'define WINDOW_POLICY\n'
        shutil.copyfile(HERE/'window_peer.svh',stage/'window_peer.svh')
    if release:
        need(endpoint==6 and route==3,'short release is checked against the route-3 mirror')
        macro+=chr(96)+'define SHORT_RELEASE\n'
    if handoff:macro+=chr(96)+'define WITH_HANDOFF\n'
    if refill:
        need(not window and not rate,'choose one read policy')
        macro+=chr(96)+'define REFILL\n'
    if interleaved:
        need(assembled and route in (2,3),'striped window regression uses the short gate')
        macro+=chr(96)+'define BANK_XOR\n'
    if route:
        need(assembled and route in (1,2,3),'unsupported physical route')
        macro+=chr(96)+'define REGISTERED_WINDOW\n'
        if route==2:macro+=chr(96)+'define SHORT_GATE\n'
        if route==3:macro+=chr(96)+'define GROUPED_COMPARE\n'
    if rate:
        need(not window,'choose a single issuer')
        macro+=chr(96)+'define RATE_MEMORY\n'
    if window:
        need(owner,'window experiment requires the handoff monitor')
        macro=macro.replace('WITH_LOOKAHEAD','WITH_CHAIN')
        shutil.copyfile(HERE/'read_chain.svh',stage/'read_chain.svh')
    for basename in ('tb_stream.sv','vcombine.sv'):
        (prefix/basename).write_text(macro+read(HERE/basename),encoding='ascii')
    for f in ('qfront.svh','guard_bind.svh','scan.svh','read_policy.svh','stack_bind.svh'):shutil.copyfile(HERE/f,stage/f)
    files=sources()[:-2]+[QUANT,prefix/'vcombine.sv',HERE/'qst_guard.sv',HERE/'lookahead.sv',
                          HERE/'flush_queue.sv',HERE/'v_transport.sv',prefix/'tb_stream.sv']
    if owner:files.insert(-1,HERE/'scan_owner.sv')
    if window:files.insert(-1,HERE/'window_issue.sv')
    if assembled:
        need(window and owner,'assembled path uses window scheduling')
        files.insert(-1,HERE/'wc_window.sv')
        (stage/'stack_bind.svh').write_text(read(HERE/'stack_bind.svh')+'\n'+read(HERE/'assembled.svh'),encoding='ascii')
    if endpoint:attach_endpoint(files,endpoint,linked,pressure)
    if feedback:
        if light:files.insert(-1,HERE/'light_lookahead.sv')
        flags=WINDOW_FLAGS+(chr(96)+'define LIGHT_WINDOW\n' if light else '')
        for i,f in enumerate(files):
            if f.name in ('window_issue.sv','wc_window.sv','v_endpoint.sv','lookahead.sv','v_transport.sv'):
                (prefix/f.name).write_text(flags+read(f),encoding='ascii')
                files[i]=prefix/f.name
    try:
        compile_sim(stage,files,'tb_stream',dict(GROUP=group))
    finally:
        for f in ('compile.log','elab.log'):
            if (stage/f).is_file():shutil.copyfile(stage/f,out/f)

def parse_mix(out,condition,name,c,opts):
    log=read(out/(c.key+'.log'))
    if c.v==6:inspect(out,c)
    if opts['scan']:rows=parse_scan(out,c,1,opts['turn'],3)
    else:
        rows=parse_qst(out,c)
        need(not items(log,'SCAN'),'unexpected concurrent writeback')
        for r in rows:r.update(shared=1,turn=opts['turn'],batch=0,changes=0,simultaneous=0,peak_queue=0)
    look=items(log,'LOOK')
    need(len(look)==c.n,'policy statistics missing')
    stack=items(log,'STACK')
    need(len(stack)==(c.n if c.v==6 else 0),'missing integrated path')
    for e,r in zip(stack,rows):
        need(e==dict(t=r['t'],inputs=8192,outputs=8192,writes=r['aw'],replies=r['ack']),'integrated count')
    for k,v in opts.items():need(re.search(r'-testplusarg "?'+k+'='+str(v)+r'(?:\s|"|$)',log),c.key+' '+k)
    for p,r in zip(look,rows):
        need((p['t'],p['policy'],p['pace'],p['profile'],p['cycles'])==
             (r['t'],opts['policy'],opts['pace'],opts['latprof'],r['read']) and
             p['maxlead']<=4 and p['extra']<=64 and p['reserve']<=128 and
             (opts['policy'] or p['posted']==p['area']==0),'incorrect read policy')
        r.update(condition=condition,strategy=name,posted=p['posted'],maxlead=p['maxlead'],area=p['area'])
    return rows

def run(stage,out,condition,name,c,opts):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as tmp:
        w=Path(tmp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,w/f.name)
        vectors.make(w,c.first,c.n,c.q,False)
        if c.mode>=2:(w/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        simulate(w,dict(**c.options,**opts))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
    rows=parse_mix(out,condition,name,c,opts)
    print(c.key,c.n,'PASS, total',sum(x['total'] for x in rows),flush=True)

def check(out,verify,short=False):
    full=[]
    sums=[]
    for condition,name,c,opts in trials(short):
        rows=parse_mix(out,condition,name,c,opts)
        full.extend(rows)
        s=summarize(c,rows)
        s.update(condition=condition,strategy=name,rd=c.rd,pace=opts['pace'],profile=opts['latprof'],
                 turn=opts['turn'],scan=opts['scan'],scale_aw=sum(x['scales'] for x in rows),
                 changes=sum(r['changes'] for r in rows),posted=sum(r['posted'] for r in rows),
                 avg_extra_bytes=f"{16*sum(r['area'] for r in rows)/s['read']:.3f}")
        sums.append(s)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print('Integrated tests:',len(sums),'sessions;',len(full),'steps;',sum(x['final'] for x in full),'TMEM checks')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','check'),default='check',nargs='?')
    p.add_argument('--jobs',type=int,choices=range(1,5),default=1)
    p.add_argument('--folder',type=Path,default=SAVED/'mix')
    a=p.parse_args()
    if a.action=='check':
        check(a.folder,True)
    else:
        tools()
        short=a.action=='demo'
        out=dest('mixdemo' if short else 'mix')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='mix_') as tmp:
            w=Path(tmp)
            build(w,out)
            with ThreadPoolExecutor(a.jobs) as pool:
                tasks=[pool.submit(run,w,out,*trial) for trial in trials(short)]
                try:
                    for job in as_completed(tasks): job.result()
                except Exception:
                    for job in tasks: job.cancel()
                    raise
        check(out,False,short)
        check(out,True,short)
