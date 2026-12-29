"""Physical, four-head QST, V/scale interlock and genuine DMA readback.
Two independent simulation-only observer ports: one bypass, one protected.
The clocks of these observers include time spent in the verification
fixture. They are not end-to-end Zynq read latencies.
"""
from common import *
from analysis import load_int
from itertools import groupby
from concurrent.futures import ThreadPoolExecutor,as_completed
import argparse,axi_batch as ax,bus_stats,heads

def trials(brief=False):
    yield 'wc16',1,[(0,0)] if brief else [(i,0)for i in range(4)]+[(0,i) for i in range(1,4)]
    if not brief:
        yield 'wc16',0,[(0,0)]
        yield 'fifo',0,[(0,0)]

def spec(k,z):
    return next(r for r in ax.cases(k,z,False) if r[:3]==('period',4,0))
def place(out,k,z,h,n):
    return out/f'peer{h}_bad{n}'

def execute(d,w,k,z,h,n,extra=None):
    tag,b,f,c=spec(k,z)
    out=place(d,k,z,h,n)
    sub=ax.sub(out,k,z);sub.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=w,prefix='job_')as td:
        j=Path(td)
        shutil.copytree(w/'xsim.dir/stream',j/'xsim.dir/stream')
        for p in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(p,j/p.name)
        (j/'before.hex').write_text(ax.initial_image(c),encoding='ascii',newline='\n')
        ax.vectors.make(j,c.first,c.n,c.q,False)
        try:raw=simulate(j,dict(**ax.opts(tag,b,f,c),observer=h,misuse=n,**(extra or {})))
        finally:
            for p,e in [('run.log','.log'),('after.hex','.hex'),('payload.csv','_bus.csv')]:
                if (j/p).exists()and(p!='payload.csv' or not n):shutil.copyfile(j/p,sub/(c.key+e))
    if n:
        need('EXPECTED_'in raw,'bad host refusal '+raw[-1200:])
    else:log_pass(raw,c.key)
    print(k,z,h,n,items(raw,'SESSION'),items(raw,'HOST_RELEASE'),flush=True)

def run(out,jobs=1,brief=False):
    for k,z,group in trials(brief):
        d=out/f'build_{k}_{z}';d.mkdir()
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='rowhost_')as td:
            w=Path(td)
            ax.build(w,d,k,z,True)
            with ThreadPoolExecutor(jobs) as pool:
                tasks=[pool.submit(execute,out,w,k,z,h,n)for h,n in group]
                try:
                    for ft in as_completed(tasks):ft.result()
                except BaseException:
                    for ft in tasks:ft.cancel()
                    raise

def decode_peer(raw,k,z,h,images,steps):
    held=items(raw,'OWN')
    status,=items(raw,'HOST_RELEASE')
    ext=items(raw,'EXTLD')
    total=sum(x['total'] for x in steps)
    need(status==dict(raw_retire=held[-1]['raw_end']+1,bind_cost=1,end_cost=3,
          retire_cost=1,charged=total+5) and len(held)==3 and len(ext)==4,'missing retirement')
    for i,r in enumerate(held):
        dirty=int(i==1 and k=='wc16')
        need(r==dict(t=255+i,raw_end=r['raw_end'],dirty=dirty,idle=1-dirty,safe=0,bypass=int(i!=0))
            and (i==0 or held[i-1]['raw_end']+steps[i]['total']<r['raw_end']),'unsafe host end')
    arm=held[1]['raw_end']-steps[1]['total']+steps[1]['update']
    identity=dict(path=k,qstb=z,head=h)
    a=heads.addresses(0)[h]
    readings=[];samples=[]
    for i,e in enumerate(ext):
        guarded,scale=divmod(i,2)
        start=a['vs' if scale else 'vt']
        snapshot=258 if guarded else 256 if k=='wc16' and not scale else 257
        word=int.from_bytes(images[snapshot][start:start+4],'little')
        need((e['guarded'],e['kind'],e['source'],e['tmem'])==(guarded,scale,heads.BASE+start,2048+8*scale)
             and e['raw_arm']==arm<e['raw_issue']<e['raw_accept']<e['raw_result'] and
             e['raw_issue']==(ext[i-1]['raw_result']+1 if scale else
                    status['raw_retire']+1 if guarded else arm+1)
             and (guarded or e['raw_result']<held[1]['raw_end'])
             and (e['low'],e['next'],e['lo16'],e['hi16'])==(word&255,(word>>8)&255,word&65535,word>>16),
             'incorrect real DMA load '+str(e)+' '+hex(word))
        samples.append(word)
        readings.append(dict(**identity,**e,byte_addr=f'0x{e["source"]:08X}',value=f'0x{word:08X}'))
    correct=int.from_bytes(images[257][a['vt']:a['vt']+4],'little')
    need(samples[1]==samples[3] and samples[2]&255==correct&255,'mismatched scale or slot zero')
    if k=='fifo':need(samples[0]==correct,'FIFO should already contain its new word')
    if h==0 and k=='wc16':
        need((samples[0]&65535,correct&255,samples[2]&65535)==(8+69*256,74,74+7*256),
             'expected stale-to-latest example')
    summary=dict(**identity,request_at_token=256,without_lock=samples[0]&255,
                 current=correct&255,after_release=samples[2]&255,after_next=(samples[2]>>8)&255,
                 stale=int((samples[0]&255)!=(correct&255)),scale_equal=1,
                 body=total,guard_cost=5,charged=status['charged'],results=sum(x['final']for x in steps))
    return readings,summary

def negative(raw,n):
    events=items(raw,'EXTLD')
    need(len(events)==2 and all(e['guarded']==0 for e in events) and
         not any(items(raw,tag) for tag in ('HOST_RELEASE','SESSION','EXPORTED')) and
         'ALL PASS' not in raw and len(items(raw,'STEP'))==(1 if n<3 else 2),'bad rejection')
    reason=f'EXPECTED_HOST_BLOCK mode={n} public=0 dirty=1' if n<3 else 'EXPECTED_SCAN_B_FAILURE preserved=1 ack=512'
    need(re.findall(r'(?m)^Fatal: (.*)$',raw)==[reason],'wrong refusal '+raw[-680:])
    if n==3:need(items(raw,'DENIED')==[dict(ack=512,failed=1,dirty=1,safe=0,public=0)],'last B')
    return dict(error=('early_release','lost_ownership','last_B')[n-1],protected_lds=0,dirty=1,retired=0)

def check(out,verify=True,brief=False):
    images=heads.images(SAVED/'heads')
    summary=[];loads=[];handoff=[];faults=[];steps=[];bus=[];focus=[]
    for key,z,tr in trials(brief):
        logs=out/f'build_{key}_{z}'
        comp=read(logs/'compile.log');elab=read(logs/'elab.log')
        need(not 'ERROR:' in comp+elab and 'Built simulation snapshot' in elab and
             all('analyzing module '+x in comp for x in ('otpu_dma','otpu_tmem','otpu_quant',
                'axi_rows','v_region','head_map','otpu_mxu','row_observer')),'row-host build')
        args=spec(key,z);c=args[-1]
        for h,n in tr:
            d=place(out,key,z,h,n);sub=ax.sub(d,key,z)
            raw=read(sub/(c.key+'.log'))
            need(items(raw,'ROW_HOST')==[dict(base=heads.BASE,stride=67584,vt=33792,vs=66560,head=h,fault=n)]
                and f'-testplusarg observer={h} ' in raw and f'-testplusarg misuse={n} ' in raw,'wrong host')
            if n:
                faults.append(negative(raw,n));continue
            a,x,m,b=ax.inspect(d,key,z,*args,translate=heads.translate)
            need(a['commands']==3 and a['scales']==12 and a['writes']==(1024 if key=='wc16'else 1536),
                'missing QST or tail')
            rows,record=decode_peer(raw,key,z,h,images,x)
            loads.extend(rows);summary.append(record)
            ram=bytearray(images[255]);count=0
            for i,(t,frame) in enumerate(groupby(bus_stats.data_file(sub/(c.key+'_bus.csv')),lambda y:y['token'])):
                cmds=[dict(t=t,h=u['h'],at=u['launch'],stride=1 if key=='wc16' else 256) for u in m[4*i:4*i+4]]
                hand,delta=heads.replay(list(frame),key,t,ram,images,x[i],cmds,bundle=4)
                need(delta==(505 if t==256 and key=='wc16' else 0),'unexpected count of stale bytes')
                handoff.extend(dict(qstb=z,observer=h,**s)for s in hand)
                if h==0:focus.extend(dict(qstb=z,**s)for s in hand if s['head']==0)
                count+=1
            need(count==3 and ram==images[258],'incomplete physical image')
            for data,src in ((steps,x),(bus,b)):
                for s in src:data.append(dict(**{k:v for k,v in s.items() if k!='name'},
                      name=s['name']+'_observer'+str(h),observer=h))
    need((len(summary),len(loads),len(handoff),len(steps),len(faults),len(focus))==
         ((1,4,12,3,0,3) if brief else (6,24,72,18,3,9)),'host coverage')
    for stem,rows in [('peers',summary),('loads',loads),('steps',steps),('captures',bus),('handoff',handoff),
               ('faults',faults),('focus',focus)]:
        if rows:report(out/(stem+'.csv'),rows,verify)
    print(csv_text(summary),flush=True)

def score(out,verify=True):
    old=load_int(SAVED/'axi_batch/steps.csv')
    new=load_int(out/'steps.csv')
    evidence=[]
    for k,z,tr in trials():
        for h,n in tr:
            if n:continue
            left=[x for x in old if x['condition']=='period'and x['rows']==4 and x['path']==k and x['qstb']==z]
            right=[x for x in new if x['path']==k and x['qstb']==z and x['observer']==h]
            need(len(left)==len(right)==3 and all(all(a[col]==b[col]for col in a if col!='name')
                  for a,b in zip(left,right)),'physical mapping changed fixture')
            evidence.append(dict(path=k,qstb=z,head=h,steps=3,fields=len(left[0])-1,
                 cycles=sum(x['total'] for x in left),extra=5))
    report(out/'replay.csv',evidence,verify)
    print('PASS: observer and mapping preserve the 18 body timings and counters')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=('run','demo','check','score'),nargs='?',default='check')
    ap.add_argument('--jobs',type=int,choices=(1,2),default=1)
    ap.add_argument('--folder',type=Path)
    a=ap.parse_args()
    if a.action in ('run','demo'):
        tools();brief=a.action=='demo'
        d=dest('row_host_demo' if brief else 'row_host')
        run(d,a.jobs,brief)
    else:
        d=a.folder or SAVED/'row_host'
        brief=d.name.startswith('stream_row_host_demo')
    if a.action!='check':
        need(d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
            r'stream_row_host_(?:demo_)?\d{8}_\d{6}_\d+',d.name),'expected original output folder')
        check(d,False,brief)
        if not brief:score(d,False)
    check(d,True,brief)
    if not brief:score(d)
