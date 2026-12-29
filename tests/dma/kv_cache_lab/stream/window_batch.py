"""Combine window-authorized read issue, forwarding and final-scan writeback."""
from common import *
from dataclasses import replace
from session import Case,tape,summarize
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int,pct
from qst import QUANT
import mix,chain,guard,scan,vectors,argparse

def plans(group,short):
    if short:
        yield Case('short',group=group,n=2),4
        return
    base=[c for c in chain.cases() if c.v==6]
    for c in base:
        if group==16 or c.mode==1 or c.name.startswith('m5_'):
            yield replace(c,group=group),4
    if group==16:
        for mode in (0,1,5):
            for turn in (0,4,8,12):
                yield Case(f'one_m{mode}_t{turn}',n=1,mode=mode,p=20 if mode==5 else 0,
                           seed=20261223 if mode==5 else 0),turn

def opts(turn,deny=False):
    return dict(authorized=int(not deny),guardcase=0,probe=0,scan=1,shared=1,
                turn=turn,batch=3,inject=0)

def parse(out,c,turn):
    log=read(out/(c.key+'.log'))
    for k,v in opts(turn).items():
        need(re.search(r'-testplusarg "?'+k+'='+str(v)+r'(?:\s|"|$)',log),'option '+k)
    guard.inspect(out,c)
    body=chain.parse_chain(out,c)
    sequence=scan.parse_scan(out,c,1,turn,3)
    path=items(log,'STACK')
    owner=items(log,'OWNER')
    need(len(owner)==len(path)==len(sequence)==len(body)==c.n,'window pipeline')
    for a,r,s,x in zip(body,sequence,path,owner):
        t=r['t']
        need((a['total'],a['t'],a['aw'])==(r['total'],t,r['ack']),'scan/cross-command mismatch')
        event=int(r['ack']==512)
        need(x==dict(t=t,starts=event,commits=event,publish=event) and
             s==dict(t=t,inputs=8192,outputs=8192,writes=r['aw'],replies=r['ack']),'incomplete window')
        r.update(early=a['early'],ready=a['ready'],first_sum=a['first_sum'],reserved=a['reserved'],
                 commits=event)
    return sequence

def run(stage,out,c,turn,deny=False):
    with tempfile.TemporaryDirectory(dir=stage,prefix='job_') as tmp:
        w=Path(tmp)
        shutil.copytree(stage/'xsim.dir/stream',w/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,w/f.name)
        vectors.make(w,c.first,c.n,c.q,False)
        if c.mode>=2:(w/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        log=simulate(w,dict(**c.options,**opts(turn,deny)))
        shutil.copyfile(w/'run.log',out/(c.key+'.log'))
    if deny:
        chain.check_denied(log)
        return
    rows=parse(out,c,turn)
    print(c.group,c.name,'PASS',sum(r['total'] for r in rows),'cycles',max(r['total'] for r in rows),'worst',flush=True)

def check(out,verify,short=False):
    full=[]
    sums=[]
    comparisons=[]
    ref={(r['name'],r['v']):r for r in load_int(SAVED/'chain/sessions.csv')}
    for g in (16,8):
        sub=out/f'g{g}'
        chain.check_denied(read(sub/'denied_v6.log'))
        for c,t in plans(g,short):
            data=parse(sub,c,t)
            full.extend(data)
            r=summarize(c,data)
            r.update(turn=t,changes=sum(d['changes'] for d in data),replies=sum(d['ack'] for d in data),
                     ready=sum(d['ready'] for d in data),commits=sum(d['commits'] for d in data))
            need(r['replies']==r['commits']*512 and r['commits']>0,'lost fence')
            sums.append(r)
            if c.n==1 or short:continue
            f,b,w=[ref[c.name,v] for v in (4,2,6)]
            for base in (f,b,w):
                for key in ('n','first','mode','q','prob','seed'):
                    need(r[key]==base[key],'incomparable plan')
            comparisons.append(dict(name=c.name,n=c.n,group=g,turn=t,fifo=f['cycles'],half_b=b['cycles'],
                 serial=w['cycles'],batch=r['cycles'],slow_fifo=f['slowest'],slow_b=b['slowest'],
                 slow_serial=w['slowest'],slow_batch=r['slowest'],writes=r['writes'],commits=r['commits'],
                 saved_over_fifo=f"{pct(f['cycles'],r['cycles']):.4f}",
                 saved_over_b=f"{pct(b['cycles'],r['cycles']):.4f}",
                 saved_over_serial=f"{pct(w['cycles'],r['cycles']):.4f}"))
    if not short:
        need(len(full)==122 and len(comparisons)==8,'window coverage')
        report(out/'pairs.csv',comparisons,verify)
    report(out/'steps.csv',full,verify)
    report(out/'sessions.csv',sums,verify)
    print(len(sums),'window tests;',len(full),'steps;',sum(r['final'] for r in full),'TMEM checks')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check','demo'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'window_batch')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':check(a.folder,True)
    else:
        tools()
        short=a.action=='demo'
        out=dest('window_demo' if short else 'window_batch')
        for group in (16,8):
            sub=out/f'g{group}'
            sub.mkdir()
            with tempfile.TemporaryDirectory(dir=get_cache(),prefix='windows_') as td:
                stage=Path(td)
                mix.build(stage,sub,group,owner=True,window=True)
                run(stage,sub,Case('denied',n=1,group=group),4,True)
                with ThreadPoolExecutor(a.jobs) as pool:
                    tasks=[pool.submit(run,stage,sub,c,t) for c,t in plans(group,short)]
                    try:
                        for job in as_completed(tasks):job.result()
                    except Exception:
                        for job in tasks:job.cancel()
                        raise
        check(out,False,short)
        check(out,True,short)
