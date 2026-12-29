"""Compare QST address mapping, write responses and full read/compute together."""
from common import *
from concurrent.futures import ThreadPoolExecutor,as_completed
from session import Case,tape,summarize
from analysis import load_int
import argparse,assembled,window_batch,mix,whole,readers,vectors

CONFIGS={'wc16':(6,16,1),'b4':(2,16,1),'fifo':(4,16,1),'wc8':(6,8,1),'b8':(2,16,0)}
ERRORS=('range','head','scale_mask','value_address','scale_reply','permission','read_reply','last_b')
def plans(key,short):
    v,g,roll=CONFIGS[key]
    def case(name,**kw):return Case(key+'_'+name,group=g,v=v,**kw)
    if short:
        yield case('demo',n=1),0
        return
    for k in range(1,9):yield case('bad'+str(k),n=1),k
    yield case('m1'),0
    yield case('m5',mode=5,p=20,seed=20261223),0
    yield case('wrap',mode=5,p=35,seed=20261227,n=3,first=510),0

def make(stage,d,key,release=False):
    v,g,roll=CONFIGS[key]
    if v==2:
        whole.build(stage/'consumer',d,key,roll,1,linear=True,extra=4,reader=True,endpoint=True)
        return stage/'consumer'
    mix.build(stage,d,g,owner=True,window=True,assembled=True,route=3,interleaved=True,endpoint=v,release=release)
    return stage

def negative(d,key,c,k):
    log=read(d/(c.key+'.log'))
    bad=re.search(r'(?m)^Fatal: EXPECTED_ENDPOINT_FAULT mode=(\d+) reason=(\d+) ar=(\d+) received=(\d+) b=(\d+) published=0',log)
    need(bad and len(re.findall(r'(?mi)^Fatal:',log))==1 and not items(log,'STEP') and
         not items(log,'ENDPOINT') and 'ALL PASS' not in log and 'damage='+str(k) in log,
         c.key+' failure was not detected as expected\n'+log[-850:])
    mode,reason,ar,n,b=map(int,bad.groups())
    expect_b={2:36,4:516,6:516}[mode]
    need((mode,reason)==(c.v,k) and (n==16 if k==7 else n>8000 if k==8 and mode==6 else n==ar==0)
          and (b==expect_b if k==8 else b==1 if k==5 else True),'incorrect rejection '+str(bad.groups()))
    return dict(endpoint=key,test=ERRORS[k-1],ar=ar,received=n,replies=b,published=0)

def parse(d,key,c,ingress=0,*,extra=4,physical_base=assembled.BASE):
    log=read(d/(c.key+'.log'))
    v,g,roll=CONFIGS[key]
    need('damage=0' in log,'unexpected injection')
    if v==2:
        if roll:rows=readers.parse(d,'linear4',c,16,ingress,linear_extra=extra)
        else:
            rows=whole.parse_whole(d,('linear',0,1),c,16,extra)
            marks=items(log,'READER')
            need(len(marks)==c.n and all(m['linear']==1 and m['extra']==extra and m['inputs']==m['outputs']==8192 and
                 m['requests']==512 and m['t']==r['t'] for m,r in zip(marks,rows)),'dual reader coverage')
    else:
        need(items(log,'REGISTERED_WINDOW')==[dict(version=3)] and
             items(log,'BANK_XOR')==[dict(group=g,rows=512,width=2*g)]*(4 if v==6 else 3),'wrong build')
        rows=assembled.parse(d,c,int(v==6))
    obs=items(log,'ENDPOINT')
    need(len(obs)==c.n,'missing endpoint')
    for r,x in zip(rows,obs):
        w=r['ack']+4
        need(x==dict(t=r['t'],mode=v,roll=roll,group=g,base=physical_base,starts=4,
             accepted=516 if v==4 else 36,pauses=r['qst_stall'],aw=w,w=w,b=w,ar=512,
             received=8192,sent=8192,visible=1,published=r['idle']),'physical endpoint counts '+str(x))
    return rows

def execute(w,d,key,c,damage,ingress=0):
    with tempfile.TemporaryDirectory(dir=w,prefix='job_') as tmp:
        j=Path(tmp)
        shutil.copytree(w/'xsim.dir/stream',j/'xsim.dir/stream')
        for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,j/f.name)
        vectors.make(j,c.first,c.n,c.q,False)
        if c.mode>=2:(j/'pause.hex').write_text(tape(c.p,c.seed,c.size),encoding='ascii',newline='\n')
        opts=dict(authorized=1,probe=0,jump=16) if c.v==2 else dict(**window_batch.opts(4),sabotage=0)
        if c.v==4:opts['scan']=0
        simulate(j,dict(**c.options,**opts,damage=damage))
        shutil.copyfile(j/'run.log',d/(c.key+'.log'))
    if damage:negative(d,key,c,damage)
    else:
        data=parse(d,key,c,ingress)
        print(key,c.name,'PASS, total',sum(r['total'] for r in data),flush=True)

def check(out,verify=True,short=False,release=False,baseline=None):
    runs=[];faults=[];steps=[];groups={};paired=[]
    refs={r['condition']:r for r in load_int(SAVED/'readers/pairs.csv')}
    batches={(r['name'],r['group']):r for r in load_int(SAVED/'window_batch/pairs.csv')}
    for key in (('wc16','wc8') if release else CONFIGS):
        d=out/key
        for c,k in plans(key,short):
            log=read(d/(c.key+'.log'))
            need(items(log,'RELEASE')==([dict(route=4)] if release else []),'wrong release circuit')
            if k:
                faults.append(negative(d,key,c,k))
                continue
            r=parse(d,key,c)
            s=summarize(c,r)
            s.update(path=key,scale_aw=4*c.n,all_writes=s['writes']+4*c.n)
            runs.append(s)
            cond=c.name.split('_')[-1]
            groups.setdefault(cond,{})[key]=s
            for x in r:
                item={col:x[col] for col in ('name','t','variant','group','banks','mode','q','seed','prob','scales',
                      'update','read','drain','total','final','aw','ack','forwarded','idle','qst_stall')}
                steps.append(dict(**item,path=key,writes_inc_scales=x['ack']+4))
    for cond,g in groups.items():
        x=g['wc16' if release else 'fifo']
        for r in g.values():
            need(all(r[k]==x[k] for k in ('first','n','q','mode','prob','seed')),'unmatched endpoint')
        if cond in ('m1','m5'):
            tag='m1' if cond=='m1' else 'm5_s20261223'
            need((release or (x['cycles']==refs[tag]['fifo'] and g['b4']['cycles']==refs[tag]['linear4'])) and
                 all(g['wc'+str(n)]['cycles']==batches[tag,n]['batch'] for n in (16,8)),'independent run mismatch')
        paired.append(dict(condition=cond,n=x['n'],first=x['first'],**{k:r['cycles'] for k,r in g.items()},
                           **{k+'_max':r['slowest'] for k,r in g.items()}))
    if not short:
        need((len(steps),len(faults),len(runs))==((74,16,6) if release else (185,40,15)),'endpoint coverage')
        report(out/'faults.csv',faults,verify)
    for fn,rows in (('sessions',runs),('steps',steps),('pairs',paired)):report(out/(fn+'.csv'),rows,verify)
    if release and not short and verify:
        where=baseline or SAVED/'endpoint'
        for fn,key in (('sessions','path'),('steps','path'),('faults','endpoint')):
            a=load_int(where/(fn+'.csv'))
            b=load_int(out/(fn+'.csv'))
            need(b==[x for x in a if x[key] in ('wc16','wc8')],'short release mismatch '+fn)
        print('Release and original endpoint handshakes and results match.')
    print(csv_text(paired))

def run(out,short,jobs,resume,release=False,baseline=None):
    for key in (('wc16','wc8') if release else CONFIGS):
        d=out/key
        d.mkdir(exist_ok=resume)
        todo=[]
        for c,k in plans(key,short):
            if resume and (d/(c.key+'.log')).is_file():
                if k:negative(d,key,c,k)
                else:parse(d,key,c)
            else:todo.append((c,k))
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='endpoint_') as td:
            stage=make(Path(td),d,key,release)
            with ThreadPoolExecutor(jobs) as pool:
                tasks=[pool.submit(execute,stage,d,key,c,k) for c,k in todo]
                try:
                    for task in as_completed(tasks):task.result()
                except Exception:
                    for task in tasks:task.cancel()
                    raise
    check(out,False,short,release)
    check(out,True,short,release,baseline)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','check','resume'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=2)
    p.add_argument('--folder',type=Path)
    p.add_argument('--release',action='store_true',help='shorter release cone for the two combining endpoints')
    p.add_argument('--baseline',type=Path,help='alternative path to completed endpoint control results')
    a=p.parse_args()
    name='release' if a.release else 'endpoint'
    if a.action=='check':check(a.folder or SAVED/name,release=a.release,baseline=a.baseline)
    else:
        tools()
        if a.action=='demo':name='release_demo' if a.release else 'epdemo'
        out=a.folder if a.action=='resume' else dest(name)
        need(out and out.resolve().parent==(LAB/'runs').resolve() and out.name.startswith(
             'stream_'+name+'_'),'use original run')
        run(out,a.action=='demo',a.jobs,a.action=='resume',a.release,a.baseline)
