"""Check a synthesizable end-to-end V interface against the independent fixture."""
from common import *
from session import Case,tape,summarize
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int
import mix,window_batch,chain,guard,vectors,argparse

ERRORS=('unaligned','wrong_base','denied','read_response','abort','last_write_response',
        'read_last','overflow','credit')
BASE=0x23450100
def plans(g,short=False):
    yield Case('fifo',v=4,n=1,group=g),0
    yield Case('pair',n=2,group=g),1
    if short:return
    yield Case('serial',n=1,group=g),0
    yield Case('wrap',n=3,group=g,mode=5,p=35,seed=20261227,first=510),1
    yield Case('forced',n=3,group=g,mode=5,p=20,seed=20261223,fence=1),1
    if g==16:yield Case('m1'),1
    else:yield Case('m5_s20261223',mode=5,p=20,group=8,seed=20261223),1

def parse(d,c,do_scan):
    log=read(d/(c.key+'.log'))
    need('sabotage=0' in log and f'scan={do_scan}' in log,'incorrect physical test')
    if do_scan:rows=window_batch.parse(d,c,4)
    else:
        rows=chain.parse_chain(d,c)
        if c.v==6:
            guard.inspect(d,c)
            need(not items(log,'SCAN') and len(items(log,'STACK'))==c.n,'serial release')
    arm=items(log,'ASSEMBLED')
    need(len(rows)==len(arm),'missing physical comparison')
    for a,r in zip(arm,rows):
        n=r['ack'] if c.v==6 else 0
        need(a==dict(t=r['t'],base=BASE,ar=512,received=8192,sent=8192,aw=n,b=n),
             'assembled counters')
    return rows

def refusal(d,c,k):
    log=read(d/(c.key+'.log'))
    m=re.search(r'(?m)^Fatal: EXPECTED_WINDOW_ERROR kind=(\d+) ar=(\d+) received=(\d+) replies=(\d+) dirty=(\d+) publish=0',log)
    need(m and len(re.findall('(?mi)^fatal:',log))==1 and 'ALL PASS' not in log and
         not items(log,'STEP') and f'sabotage={k}' in log,'failed injection '+str(k)+'\n'+log[-600:])
    inj,ar,received,replies,dirty=map(int,m.groups())
    need(inj==k and dirty==int(k not in (1,2,8)) and
         (ar==0 if k in (1,2,3,8,9) else ar>0) and (replies==512 if k==6 else replies==0),
         'failure not contained '+str(m.groups()))
    if k in (4,7):need(received==4,'should fail at fourth beat')
    return dict(test=ERRORS[k-1],ar=ar,received=received,replies=replies,dirty=dirty,published=0)

def run(w,d,c,do_scan,k=0):
    with tempfile.TemporaryDirectory(dir=w,prefix='job_') as td:
        job=Path(td)
        shutil.copytree(w/'xsim.dir/stream',job/'xsim.dir/stream')
        for p in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(p,job/p.name)
        vectors.make(job,c.first,c.n,c.q,False)
        if c.mode>=2:(job/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        spec=window_batch.opts(4)
        spec.update(scan=do_scan,sabotage=k)
        simulate(job,dict(**c.options,**spec))
        shutil.copyfile(job/'run.log',d/(c.key+'.log'))
    if k:
        print('protected',refusal(d,c,k),flush=True)
    else:
        r=parse(d,c,do_scan)
        print(c.group,c.name,'PASS, physical address and data,',sum(t['total'] for t in r),'cycles',flush=True)

def reject_case(k):return Case('fault_'+str(k),n=1)
def check(out,verify,short=False,route=0,original_path=None,interleaved=False):
    events=[]
    stats=[]
    failures=[]
    original=load_int(SAVED/'window_batch/sessions.csv')
    cross=load_int(SAVED/'chain/steps.csv')
    for g in ((16,) if short else (16,8)):
        d=out/f'g{g}'
        expected=[dict(version=route)] if route else []
        cases=[c for c,_ in plans(g,short)]
        if g==16 and not short:cases.extend(reject_case(k) for k in range(1,10))
        for c in cases:
            f=d/(c.key+'.log')
            log=read(f)
            need(items(log,'REGISTERED_WINDOW')==expected,'physical route mismatch '+str(f))
            maps=[dict(group=g,rows=512,width=2*g)]*3 if interleaved else []
            need(items(log,'BANK_XOR')==maps,'wrong physical bank mapping '+str(f))
        if g==16 and not short:
            failures=[refusal(d,reject_case(k),k) for k in range(1,10)]
        for c,scan in plans(g,short):
            rows=parse(d,c,scan)
            s=summarize(c,rows)
            if c.n==17:
                control,=[x for x in original if x['name']==c.name and x['group']==g]
                need(all(str(control[k])==str(s[k]) for k in s),'integrated and independent run disagree')
            if c.n==1:
                control,=[r for r in cross if r['name']=='m1' and r['variant']==c.v and r['t']==256]
                if c.v==4:need(rows[0]['total']==control['total'],'FIFO timing mismatch')
                else:need(rows[0]['total']==11781 and rows[0]['read']==control['read'],'serial fence mismatch')
            s.update(scan=scan,base=BASE)
            stats.append(s)
            for r in rows:
                row={k:r[k] for k in ('name','t','variant','group','banks','q','mode','scales','final','aw','ack',
                                       'update','read','drain','total','forwarded','idle')}
                events.append(dict(**row,scan=scan,base=BASE))
    if not short:
        need(len(stats)==12 and len(events)==54,'case count')
        report(out/'faults.csv',failures,verify)
    report(out/'steps.csv',events,verify)
    report(out/'sessions.csv',stats,verify)
    if route and not short:
        base=original_path or SAVED/'assembled'
        need(base.resolve()!=out.resolve(),'need a distinct baseline')
        for f in ('sessions.csv','steps.csv','faults.csv'):
            need((base/f).read_bytes()==(out/f).read_bytes(),'registered path differs in '+f)
        print('PASS: registered and original interface results are identical')
    print(len(stats),'physical interface cases,',len(events),'steps,',len(failures),'negative tests')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    path=p.add_mutually_exclusive_group()
    path.add_argument('--registered',action='store_const',const=1,dest='route',help='test the registered selector and aligned address adder')
    path.add_argument('--short-gate',action='store_const',const=2,dest='route',help='add the shorter reservation guard')
    path.add_argument('--striped',action='store_true',help='short gate plus compact XOR bank layout')
    path.add_argument('--grouped-compare',action='store_true',help='compact XOR banks and parallel base comparison')
    p.set_defaults(route=0)
    p.add_argument('--original',type=Path,help='path to an independent unregistered run for comparison')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.striped:a.route=2
    if a.grouped_compare:a.route=3;a.striped=True
    name=('striped_compare' if a.grouped_compare else 'striped_window') if a.striped else ('assembled','registered','short_gate')[a.route]
    if a.action=='check':check(a.folder or SAVED/name,True,False,a.route,a.original,a.striped)
    else:
        tools()
        short=a.action=='demo'
        out=dest(name+'_demo' if short else name)
        for g in ((16,) if short else (16,8)):
            sub=out/f'g{g}'
            sub.mkdir()
            with tempfile.TemporaryDirectory(dir=get_cache(),prefix='full_win_') as td:
                w=Path(td)
                mix.build(w,sub,g,owner=True,window=True,assembled=True,route=a.route,interleaved=a.striped)
                cases=[(c,x,0) for c,x in plans(g,short)]
                if g==16 and not short:
                    cases[3:3]=[(reject_case(k),1,k) for k in range(1,10)]
                with ThreadPoolExecutor(a.jobs) as pool:
                    pending=[pool.submit(run,w,sub,*t) for t in cases]
                    try:
                        for fut in as_completed(pending):fut.result()
                    except Exception:
                        for fut in pending:fut.cancel()
                        raise
        check(out,False,short,a.route,a.original,a.striped)
        check(out,True,short,a.route,a.original,a.striped)
