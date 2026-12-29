"""B16 full 256-position commands: two buffers vs rolling reuse, no layout change."""
from common import *
from session import Case,tape,sources,summarize
from qst import QUANT,parse_qst
from chain import check_denied
from tiles import CONFIGS
from concurrent.futures import ThreadPoolExecutor,as_completed
import vectors,argparse

def plans(key,short=False):
    if short:
        yield Case(key+'_short',v=2,n=1),0
        return
    for m in (1,5,0,4):
        n=17 if m in (1,5) or key=='rolling' else 1
        seed=20261223 if m>=4 else 0
        yield Case(f'{key}_m{m}',v=2,n=n,mode=m,seed=seed,p=20 if seed else 0),0
    for jump in (4,8,16):
        for mode in (1,5):
            yield Case(f'{key}_j{jump}_m{mode}',v=2,n=1,mode=mode,
                       seed=20261223 if mode==5 else 0,p=20 if mode==5 else 0),jump
    for t in (253,510):
        yield Case(f'{key}_wrap{t}',v=2,first=t,n=min(5,513-t),mode=5,p=35,seed=20261227),8

def build(stage,out,key,roll,early,linear=False,extra=0,reader=False,handoff=False,endpoint=False,ingress=0,linked=False,pressure=False):
    stage.mkdir()
    folder=stage/'source'
    folder.mkdir()
    top=folder/'tb_stream.sv'
    config=('WITH_QST','WITH_CHAIN','WITH_TILE',f'TILE_ROLL {roll}',f'TILE_EARLY {early}',f'TILE_LIMIT {2-roll}')
    if linear:config+=('CONTIGUOUS_GROUP',)
    if handoff:config+=('WITH_HANDOFF',)
    if extra:config+=(f'TILE_SLACK {extra}',)
    if ingress:
        need(roll and reader and linear and extra in (4,8) and ingress in (8,16,32,64),'wrong small-queue setup')
        config+=(f'SMALL_QUEUE {ingress}',)
    if reader:
        config+=('WITH_READER',)
        shutil.copyfile(HERE/'reader_bind.svh',stage/'reader_bind.svh')
    top.write_text(''.join(chr(96)+'define '+m+'\n' for m in config)+read(HERE/'tb_stream.sv'),encoding='ascii')
    for f in ('read_chain.svh','read_tile.svh','qfront.svh'):shutil.copyfile(HERE/f,stage/f)
    files=[QUANT,HERE/'window_issue.sv',HERE/'tile_transpose.sv']
    if reader:files.append(HERE/'tiled_reader.sv')
    rtl=sources()[:-1]+files+[top]
    if linked:need(endpoint and reader,'linked reader setup')
    if endpoint:attach_endpoint(rtl,2,linked,pressure)
    try:compile_sim(stage,rtl,'tb_stream')
    finally:
        for f in ('compile.log','elab.log'):
            if (stage/f).is_file():shutil.copyfile(stage/f,out/(key+'_'+f))

def parse_whole(out,config,c,jump,extra=0,ingress=0,*,dims=16):
    key,roll,early=config
    rows=parse_qst(out,c,True,dims=dims)
    log=read(out/(c.key+'.log'))
    traces=items(log,'WHOLE')
    events=items(log,'CHAIN')
    need(len(traces)==len(events)==c.n and 'authorized=1' in log,'tile count')
    changes=0 if key=='linear' else 60
    for r,x,y in zip(rows,traces,events):
        need(x==dict(t=r['t'],roll=roll,early=early,jump=jump,changes=changes,gaps=changes*jump,reads=512)
             and y['t']==r['t'] and y['reads']==512 and 0<=y['ready']<=3 and
             0<y['early']<=512 and r['peakbuf']<=y['reserved']+1 and
             y['reserved']<=(2-roll)*16*dims+16*extra and r['peakbuf']<=(2-roll)*16*dims+ingress+1 and
             r['acc']==0 and r['aw']==512//dims,'tile statistics')
        r.update(hardware=key,jump=jump,changes=x['changes'],gap_cycles=x['gaps'],
                 early=y['early'],first_sum=y['first_sum'],reserved=y['reserved'],ready=y['ready'])
    return rows

def run(stage,out,config,c,jump,deny=False,extra=0):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as tmp:
        w=Path(tmp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,w/f.name)
        vectors.make(w,c.first,c.n,c.q,False)
        if c.mode>=2:(w/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        log=simulate(w,dict(**c.options,probe=0,authorized=int(not deny),jump=jump))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
    if deny:
        check_denied(log)
        return
    rows=parse_whole(out,config,c,jump,extra)
    print(c.key,c.n,'PASS, total',sum(r['total'] for r in rows),'first',rows[0]['first'],flush=True)

def check(out,verify,short=False):
    full=[]
    sums=[]
    for cfg in CONFIGS:
        key=cfg[0]
        check_denied(read(out/(key+'_deny_v2.log')))
        for c,jump in plans(key,short):
            rows=parse_whole(out,cfg,c,jump)
            s=summarize(c,rows)
            s.update(hardware=key,jump=jump,nonseq=c.n*60,gap_cycles=c.n*60*jump,
                     ready=sum(r['ready'] for r in rows),boundaries=c.n*3,
                     first_response=rows[0]['first'],peak=max(r['peakbuf'] for r in rows))
            full.extend(rows)
            sums.append(s)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print(len(sums),'conditions;',len(full),'steps;',sum(r['final'] for r in full),'TMEM checks')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('run','demo','check'),default='check')
    p.add_argument('--jobs',type=int,choices=range(1,5),default=1)
    p.add_argument('--folder',type=Path,default=SAVED/'whole')
    a=p.parse_args()
    if a.action=='check':
        check(a.folder,True)
    else:
        tools()
        short=a.action=='demo'
        out=dest('whole_demo' if short else 'whole')
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='whole_') as tmp:
            for cfg in reversed(CONFIGS):
                key=cfg[0]
                stage=Path(tmp)/key
                build(stage,out,*cfg)
                run(stage,out,cfg,Case(key+'_deny',v=2,n=1),0,True)
                with ThreadPoolExecutor(a.jobs) as pool:
                    tasks=[pool.submit(run,stage,out,cfg,c,j) for c,j in plans(key,short)]
                    try:
                        for job in as_completed(tasks):job.result()
                    except Exception:
                        for job in tasks:job.cancel()
                        raise
        check(out,False,short)
        check(out,True,short)
