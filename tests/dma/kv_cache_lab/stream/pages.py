"""B12 half-aligned host mapping, one ordered ID, 128-bit DDR fixture.

Feed each accepted physical burst to the DDR model. Validate both page
legs before comparing the restored row with the host image and logical
payload checker. Include original-periodic and deliberately AR-limited
runs. The serialized address service is a stress case, not board timing.
"""
from common import *
from itertools import groupby
from concurrent.futures import ThreadPoolExecutor
import argparse,heads,payload,endpoint,bus_stats,mix,vectors,window_batch

def exercises(key,short=False):
    for spacing in ((0,)if short else (0,24)):
        for half in (1,0):
            yield f'a{128 if half else 256}_s{spacing}',payload.case(key),half,spacing,0
    for fault in (1,7,8):
        yield 'fault'+str(fault),endpoint.Case(f'bad{fault}',n=1,v=payload.PATHS[key]),1,0,fault

def opts(c,half,spacing,damage):
    controls=dict(**window_batch.opts(4),sabotage=0)
    if c.v==4:controls['scan']=0
    return dict(**c.options,**controls,damage=damage,half=half,spacing=spacing)

def launch_one(out,key,short,resume):
    d=out/key;d.mkdir(exist_ok=resume)
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='read_page_')as td:
        w=Path(td)
        mix.build(w,d,16,owner=True,window=True,assembled=True,route=3,interleaved=True,
              endpoint=payload.PATHS[key],linked=True,release=key=='wc16',pressure='pages')
        for label,c,half,spacing,damage in exercises(key,short):
            target=d/label;target.mkdir(exist_ok=resume)
            if resume and (target/(c.key+'.log')).exists():
                if damage:endpoint.negative(target,key,c,damage)
                else:log_pass(read(target/(c.key+'.log')),label)
                continue
            with tempfile.TemporaryDirectory(dir=w,prefix='job_')as tmp:
                j=Path(tmp)
                shutil.copytree(w/'xsim.dir/stream',j/'xsim.dir/stream')
                for f in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(f,j/f.name)
                vectors.make(j,c.first,c.n,c.q,False)
                try:raw=simulate(j,opts(c,half,spacing,damage))
                finally:
                    for name,new in [('run.log',c.key+'.log'),('payload.csv','payload.csv')]:
                        if (j/name).is_file():shutil.copyfile(j/name,target/new)
            if damage:endpoint.negative(target,key,c,damage)
            else:log_pass(raw,key+' '+label)
            print(key,label,items(raw,'SESSION')if not damage else 'refused',flush=True)

def run(out,workers,short,resume):
    with ThreadPoolExecutor(workers)as pool:
        tasks=[pool.submit(launch_one,out,key,short,resume)for key in heads.KEYS]
        for f in tasks:f.result()

def base_address(half):
    return 0x23450080 if half else heads.BASE

def issue_list(base):
    """Physical addresses calculated independently from the host layout."""
    need(0<=base<=2**32-heads.SPAN and not base%128,'invalid 128-byte host allocation')
    for h,a in enumerate(heads.addresses(base)):
        for dim in range(128):
            origin=a['vt']+dim*256
            first=min(256,4096-origin%4096)
            need(first in (128,256),'invalid row alignment')
            yield h,dim,origin,first//16,0
            if first<256:yield h,dim,origin+first,(256-first)//16,1

def restore(frame,base):
    # Check the physical interface before collapsing anything. Only the
    # logical payload oracle sees an aligned, canonicalized row sequence.
    _,_,stats=bus_stats.profile(frame)
    plan=list(issue_list(base))
    need(stats['max_reads']<=8,'too many physical reads')
    r=[x for x in frame if x['rvalid'] and x['rready']]
    need(len(r)==8192,'incomplete host data')
    lanes=0;seq=0;trace=[];clean=[];split=[];shift=heads.BASE-base
    for orig in frame:
        x=orig.copy()
        if x['awvalid']:
            x['awaddr']+=shift
            heads.logical(x['awaddr'])
        if x['arvalid']:
            need(seq<len(plan),'too many physical ARs')
            h,j,address,count,part=plan[seq]
            need((x['araddr'],x['arlen'])==(address,count-1),
                 f"unexpected physical AR #{seq} h={h} dim={j} want 0x{address:08X} {count} beats")
            if x['arready']:
                need(lanes+count<=8192 and orig['cycle']<r[lanes]['cycle'] and
                     all(v['rlast']==(n==count-1) for n,v in enumerate(r[lanes:lanes+count])),
                     'incorrect origin or end of a physical read')
                if count==8:
                    split.append(dict(t=x['token'],h=h,dimension=j,half=part,
                        address=f'0x{address:08X}',end=f'0x{address+127:08X}',ar=x['cycle'],
                        first_r=r[lanes]['cycle'],last_r=r[lanes+7]['cycle']))
                lanes+=count;seq+=1
            if part:x['arvalid']=0
            else:x['araddr']+=shift;x['arlen']=15
        if x['rvalid']:
            x['rlast']=int(len(trace)%16==15)
            if x['rready']:trace.append(x['cycle'])
        clean.append(x)
    need(seq==len(plan) and lanes==len(trace)==8192 and
         len(split)==(64 if base%256 else 0),'incomplete physical read coverage')
    return clean,stats,split

def check_capture(rows,key,base,first=255,count=3):
    """External capture: use the same complete, already-committed L4 input."""
    need(key in heads.KEYS and first>=0 and count>0 and first+count<=513,'invalid reference range')
    last=None;committed=first;ans=[]
    for j,(t,seq) in enumerate(groupby(rows,lambda z:z['token'])):
        step=list(seq)
        need(j<count and t==first+j and (last is None or last+1==step[0]['cycle']),'position or clock gap')
        last=step[-1]['cycle']
        raw,stats,legs=restore(step,base)
        q=payload.checked_step([heads.translate(x) for x in raw],key,t,heads.BASE,committed,j==count-1,stats)
        if not q['pending_slots']:committed=t+1
        ans.append(dict(t=t,path=key,cycles=stats['cycles'],physical_reads=512+len(legs)//2,
            split_rows=len(legs)//2,max_pending=stats['max_reads'],bytes_in=stats['read_bytes'],
            written=stats['write_enabled_bytes'],v_writes=q['v_writes'],first_ddr=q['old_or_direct'],
            first_core=q['to_mxu'],unpublished=q['pending_slots']))
    need(len(ans)==count and committed==first+count,'incomplete or unpublished final step')
    return ans

def inspect(d,key,half,spacing,snapshots):
    c=payload.case(key)
    base=base_address(half)
    raw=read(d/(c.key+'.log'))
    log_pass(raw,key+' '+d.name)
    for k,v in opts(c,half,spacing,0).items():need(f'-testplusarg {k}={v} ' in raw,'unexpected option '+k)
    for tag,val in [('PAGE_SETUP',dict(half=half,spacing=spacing)),('HEAD_PORT',dict(rs=1)),
           ('DIRECT_LINK',dict(qst=1,bus=1,mxu=1)),('PER_HEAD',dict(base=base,stride=67584,vt=33792,vs=66560))]:
        need(items(raw,tag)==[val],'missing page connection '+tag)
    steps=endpoint.parse(d,key,c,physical_base=base)
    heads_time=items(raw,'HEADS');cmd=items(raw,'HCMD')
    pages=items(raw,'PAGE_AUDIT');taps=items(raw,'PAYLOAD')
    need(len(cmd)==12 and len(heads_time)==len(pages)==len(taps)==len(steps)==3,'missing setup')
    image=bytearray(snapshots[255])
    passed=[];detail=[];legs=[];tm=0
    prior=255
    for j,(t,r)in enumerate(groupby(bus_stats.data_file(d/'payload.csv'),lambda x:x['token'])):
        frame=list(r)
        need(j<3 and t==255+j and frame[0]['cycle']==tm,'invalid phase')
        expanded,stat,pieces=restore(frame,base)
        s=steps[j];h=heads_time[j]
        need(s['t']==t==h['t'] and s['total']==stat['cycles']==h['end_tick'] and
             h['arm']==s['update']<h['last_out']<s['total'] and h['pub']==s['idle'] and
             0<h['reply']<s['total'] and pages[j]==dict(t=t,rows=512,split=32*half,
                requests=512+32*half,replies=512+32*half),'command or burst count')
        if key=='wc16' and s['idle']:
            need(max(h['last_out'],h['reply'])<h['commit']==s['total']-1,'early release')
        else:need(h['commit']==-1 and h['reply']<h['arm'],'unexpected release')
        tm+=s['total']
        need(taps[j]==dict(t=t,ticks=s['total'],end_tick=tm),'clock mismatch')
        witness,changed=heads.replay(expanded,key,t,image,snapshots,s,cmd[4*j:4*j+4])
        verified=payload.checked_step([heads.translate(x)for x in expanded],key,t,heads.BASE,prior,j==2,stat)
        need(verified['v_writes']==s['ack'] and (not verified['pending_slots'])==bool(s['idle']),
             'wrong writes or exposure')
        if s['idle']:prior=t+1
        label=dict(alignment=128 if half else 256,spacing=spacing,path=key)
        passed.append(dict(**label,base=f'0x{base:08X}',t=t,cycles=s['total'],ar=pages[j]['requests'],
            splits=pages[j]['split'],max_ars=stat['max_reads'],bytes_in=stat['read_bytes'],
            valid_write_bytes=stat['write_enabled_bytes'],unpublished=verified['pending_slots'],
            first_ddr=witness[0]['ddr'],first_core=witness[0]['core'],differences=changed,
            protected=135168,matched=s['final']))
        detail.append(dict(name=d.name+'_'+key,**label,**{z:s[z]for z in ('t','variant','q','group','banks',
               'mode','rd','delay','total','read','update','drain','scales','final','ack','idle','forwarded')}))
        legs.extend(dict(**label,**v)for v in pieces)
    need(len(passed)==3 and image==snapshots[258] and items(raw,'SESSION')==[dict(cycles=tm,tokens=3)],
         'final host image/phase')
    if spacing==0 and not half:
        need((d/'payload.csv').read_bytes()==(SAVED/'head_port'/key/'payload.csv').read_bytes(),
             '256-byte aligned pass-through should preserve every handshake')
    return passed,detail,legs

def capture_tests(path,base):
    """Corrupt complete valid intervals, including any stalls before acceptance."""
    loaded=payload.load(path,radix=10)
    rows=[x for x in loaded if x['token']==255]
    good=check_capture(rows,'wc16',base,255,1)[0]
    need(good['split_rows']==32 and not good['unpublished'],'incomplete probe import')
    second=next(i for i,x in enumerate(rows)if x['arvalid'] and x['arready'] and
            x['arlen']==7 and x['araddr']%4096==0)
    data=[i for i,x in enumerate(rows)if x['rvalid'] and x['rready']]
    prev=sum(x['arlen']+1 for x in rows[:second]if x['arvalid'] and x['arready'])
    output=[i for i,x in enumerate(rows) if x['outvalid'] and x['outready']]
    def tamper(j,ch,key,value):
        bad=rows.copy()
        while True:
            bad[j]=dict(rows[j],**{key:value})
            if not j or not (rows[j-1][ch+'valid'] and not rows[j-1][ch+'ready']):break
            j-=1
        return bad
    failures=[]
    for label,j,ch,field,val,legal,reason in [
        ('wrong_second_address',second,'ar','araddr',rows[second]['araddr']+256,1,'unexpected physical AR'),
        ('early_last',data[prev-2],'r','rlast',1,0,'last R'),
        ('missing_first_last',data[prev-1],'r','rlast',0,0,'last R'),
        ('missing_second_last',data[prev+7],'r','rlast',0,0,'last R'),
        ('wrong_second_data',data[prev],'r','rdata',rows[data[prev]]['rdata']^1,1,' R '),
        ('wrong_core_word',output[prev],'out','outdata',rows[output[prev]]['outdata']^1,1,' OUT ')]:
        bad=tamper(j,ch,field,val)
        if legal:bus_stats.profile(bad)
        try:check_capture(bad,'wc16',base,255,1)
        except RuntimeError as e:
            need(reason in str(e),'unexpected rejection '+label+' '+str(e))
            failures.append(dict(case=label,cycle=rows[j]['cycle'],handshake_ok=legal,detected=1,detail=str(e)))
        else:raise RuntimeError('missed '+label)
    return failures

def check(out,verify=True,short=False):
    images=heads.images(SAVED/'head_port')
    summary=[];detail=[];legs=[];faults=[];pairs=[]
    for key in heads.KEYS:
        root=out/key
        need(all('Compiling module work.'+name in read(root/'elab.log') for name in
                 ('read_pages','head_map128','head_window','otpu_quant','otpu_mxu')) and
             'Built simulation snapshot' in read(root/'elab.log') and
             'analyzing module read_pages' in read(root/'compile.log'),'missing host bridge or datapath')
        for label,c,half,spacing,damage in exercises(key,short):
            d=root/label
            if damage:
                raw=read(d/(c.key+'.log'))
                need(items(raw,'PAGE_SETUP')==[dict(half=1,spacing=0)] and
                     items(raw,'HEAD_PORT')==[dict(rs=1)] and
                     items(raw,'PER_HEAD')==[dict(base=base_address(1),stride=67584,vt=33792,vs=66560)],
                     'negative test used another mapping')
                fail=endpoint.negative(d,key,c,damage)
                if damage==1:fail['test']='base_plus_64'
                faults.append(fail)
                continue
            shown,stats,split=inspect(d,key,half,spacing,images)
            summary+=shown;detail+=stats;legs+=split
            if half and (spacing==24 or short):
                rows=payload.load(d/'payload.csv',radix=10)
                probe=check_capture(rows,key,base_address(half))
                for observed,expected in zip(probe,shown):
                    need(all(observed[k]==expected[k] for k in
                         ('t','path','cycles','bytes_in','first_ddr','first_core','unpublished')) and
                         observed['physical_reads']==expected['ar'] and observed['written']==expected['valid_write_bytes'],
                         'ILA replay failed')
        for spacing in ((0,) if short else (0,24)):
            a,b=([x for x in summary if x['path']==key and x['spacing']==spacing and
                  x['alignment']==align]for align in (256,128))
            need(len(a)==len(b)==3 and all(i['ar']==512 and j['ar']==544 and
                 all(i[k]==j[k]for k in ('t','bytes_in','valid_write_bytes','unpublished','first_ddr',
                     'first_core','differences','matched')) for i,j in zip(a,b)),'aligned/un-aligned comparison')
            orig,new=(sum(x['cycles']for x in trace)for trace in (a,b))
            pairs.append(dict(path=key,spacing=spacing,positions=3,ar_256=1536,ar_128=1632,clocks_256=orig,
                clocks_128=new,extra=new-orig,penalty_pct=f'{100*(new-orig)/orig:.4f}',
                read_bytes=sum(x['bytes_in'] for x in b),enabled_bytes=sum(x['valid_write_bytes'] for x in b)))
    probes=capture_tests(out/'wc16'/('a128_s0' if short else 'a128_s24')/'payload.csv',base_address(1))
    expected=12 if short else 24
    need(len(summary)==len(detail)==expected and len(faults)==len(probes)==6 and
         sum(x['matched']for x in summary)==expected*2048 and len(legs)==32*expected,'page coverage')
    for name,records in (('audit',summary),('steps',detail),('splits',legs),('pairs',pairs),
                         ('faults',faults),('capture_faults',probes)):
        report(out/(name+'.csv'),records,verify)
    print(csv_text(pairs),flush=True)

if __name__=='__main__':
    import ila
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('run','check','score','demo','resume','inspect'))
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2),default=1)
    p.add_argument('--file',type=Path)
    p.add_argument('--key',choices=heads.KEYS,default='wc16')
    p.add_argument('--base',type=lambda n:int(n,0),default=base_address(1),help='byte address of the first K region')
    p.add_argument('--first',type=int,default=255)
    p.add_argument('--count',type=int,default=3)
    p.add_argument('--radix',type=int,choices=(2,10,16))
    p.add_argument('--map',type=Path)
    p.add_argument('--continuous',action='store_true')
    a=p.parse_args()
    if a.action=='inspect':
        file=a.file or SAVED/'pages'/a.key/'a128_s24/payload.csv'
        if not a.file:print('Replaying XSim data only. No board measurement.')
        rows=payload.load(file,ila.mapping(a.map),a.continuous,a.radix if a.file else 10)
        print(csv_text(check_capture(rows,a.key,a.base,a.first,a.count)))
    elif a.action=='check':
        d=a.folder or SAVED/'pages'
        check(d,short=d.name.startswith('stream_pages_demo_'))
    else:
        if a.action!='score':tools()
        d=a.folder if a.action in ('resume','score') else dest('pages_demo' if a.action=='demo' else 'pages')
        need(d and d.resolve().parent==(LAB/'runs').resolve() and
             re.fullmatch(r'stream_pages_(demo_)?\d{8}_\d{6}_\d+',d.name),'use the original run directory')
        short=d.name.startswith('stream_pages_demo_')
        if a.action!='score':run(d,a.jobs,short,a.action=='resume')
        check(d,False,short);check(d,True,short)
