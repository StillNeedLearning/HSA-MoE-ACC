"""One or four QST rows through a 128-bit port, with optional upstream QSTB.
The marker address for scales is virtual. No live shared memory, no board.
Compare fixed column writes, a private combined window and contiguous B
with rolling or dual transpose storage, all at identical memory gates.
"""
from common import *
from session import Case,sources,tape,summarize
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor,as_completed
from analysis import load_int,pct
from qst import QUANT,parse_qst
import scan,whole,handoff,vectors,payload,head_start,argparse

# v, roll, extra input words, extra AR capacity
PATHS={k:head_start.PATHS[s] for k,s in (
        ('wc16','wc16'),('fifo','fifo'),('b4','base'),('b8','dual'),('bplus','mid8'))}
FLAWS=('tag','code','strobe','permission','last_b','slot','count','orphan_b','start_head')
def builds(brief):
    for key in (('wc16','fifo','b4') if brief else PATHS):
        for buffered in ((0,) if key=='fifo' else (1,0)):
            yield key,buffered

def cases(key,buffered,brief):
    v=PATHS[key][0]
    def make(tag,bundle=4,flaw=0,**kw):
        name=f'{key}_b{buffered}_{tag}_n{bundle}_x{flaw}'
        return tag,bundle,flaw,Case(name,v=v,**kw)
    if key in ('fifo','wc16','b4') and buffered==int(key!='fifo'):
        for i in range(1,10):yield make('invalid',flaw=i,n=1)
    if brief:
        for b in (4,1):yield make('brief',b,n=2,mode=5,p=20,seed=731001)
        return
    for b in (4,1):
        for tag,mode in (('normal',4),('slow',5)):
            yield make(tag,b,mode=mode,p=20,seed=731001)
        yield make('long',b,mode=5,rd=96,p=20,seed=731509)
        yield make('wrap',b,mode=5,p=35,seed=20261227,first=510,n=3)
        if key=='wc16':yield make('public',b,fence=1,mode=4,p=20,seed=731001)
        if key in ('b4','wc16','fifo'):yield make('period',b,first=255,n=3)
    if key in ('b4','wc16','fifo'):yield make('period',2,first=255,n=3)

def sub(out,key,buf):return out/(key+'_q'+str(buf))

def build(w,d,key,buf,host=False,pipe=None,dims=None):
    v,roll,ingress,extra=PATHS[key]
    src=w/'src';src.mkdir()
    tags=['WITH_QST','WITH_HANDOFF','WITH_CHAIN','ROW_AXI',f'ROW_MODE {v}',f'ROW_BUF {buf}']
    includes=['read_chain.svh']
    extra_files=[QUANT,HERE/'axi_rows.sv',HERE/'window_issue.sv']
    if dims is not None:
        need(key=='b8' and dims in (4,8,16) and pipe is None and not host,'packed groups require two tiles')
        tags.append('SUB_DIMS '+str(dims))
        extra_files.append(HERE/'small_transpose.sv')
    if pipe is not None:
        need(pipe in (0,1),'two-entry output slice flag')
        tags.append(f'PIPE_LINK {pipe}')
        includes+=['quant_watch.svh']
        extra_files+=[HERE/'quant_link.sv']
    if host:
        from dma_lesson import DMA
        need(v in (4,6),'host mapping uses the original layout')
        tags+=['ROW_HOST']
        includes+=['row_host.svh','row_link.svh']
        extra_files+=[DMA,HERE/'head_window.sv',HERE/'v_region.sv',HERE/'row_observer.sv']
    if v==2:
        tags+=['WITH_TILE','WITH_READER','CONTIGUOUS_GROUP',f'TILE_ROLL {roll}',
             'TILE_EARLY 1',f'TILE_LIMIT {2-roll}',f'TILE_SLACK {extra}',f'SMALL_QUEUE {ingress}']
        includes+=['read_tile.svh','reader_bind.svh']
        extra_files.extend([HERE/'tile_transpose.sv',HERE/'tiled_reader.sv'])
    else:
        tags+=['WITH_SCAN_FLUSH']
        extra_files.append(HERE/'flush_queue.sv')
        includes.append('scan.svh')
    for f in includes:shutil.copyfile(HERE/f,w/f)
    shutil.copyfile(HERE/'axi_row_bind.svh',w/'qfront.svh')
    header=''.join(chr(96)+'define '+name+'\n'for name in tags)
    top=src/'tb_stream.sv';wc=src/'vcombine.sv'
    wc.write_text(header+chr(96)+'define BANK_XOR\n'+read(HERE/wc.name),encoding='ascii')
    # Reuse the passive payload view for the three-step and brief tests.
    # The recorder is enabled only by the capture option, never by the DUT.
    probes=read(HERE/'payload.svh')
    need(probes.count('if(!rst)begin')==1,'unexpected probe template')
    probes=probes.replace('if(!rst)begin','if(!rst && do_record)begin')
    prefix="""integer do_record;
initial if(!$value$plusargs("capture=%d",do_record))$fatal(1,"capture mode");
localparam [31:0] END_BASE=32'h23450100;
wire e_ov=ov;
wire [127:0] e_out=od;
"""
    if host:
        prefix=prefix.replace("localparam [31:0] END_BASE=32'h23450100;","")
        probes=probes.replace('PER_HEAD_LAYOUT','ROW_HOST')
    body=read(HERE/top.name)
    need(body.count('endmodule')==1,'bad top')
    top.write_text(header+body.replace('endmodule',prefix+probes+'\nendmodule'),encoding='ascii')
    try:compile_sim(w,sources()[:-2]+extra_files+[wc,top],'tb_stream')
    finally:
        for f in ('compile.log','elab.log'):
            if (w/f).is_file():shutil.copyfile(w/f,d/f)

def opts(tag,b,flaw,c):
    return dict(**c.options,probe=0,authorized=1,jump=16,bundle=b,flaw=flaw,
           phase=0,scan=int(c.v==6),inject=0,shared=1,turn=4,batch=3,
           capture=int(b==4 and tag in ('period','brief','wrap')))

def stamp(c):return f'pause_{c.p}_{c.seed}_{c.n}.hex'

def prepare(out,brief,write=False,regenerate=False):
    records={}
    for key,z in builds(brief):
        for tag,b,f,c in cases(key,z,brief):
            if c.mode<2:continue
            file=out/stamp(c)
            if file in records:continue
            if write or regenerate:
                raw=tape(c.p,c.seed,c.size)
                if write and not file.exists():file.write_text(raw,encoding='ascii',newline='\n')
                need(read(file)==raw,'gates changed')
            need(file.stat().st_size==3*c.size,'wrong pressure length')
            records[file]=dict(name=file.name,p=c.p,seed=c.seed,n=c.n,ticks=c.size,sha256=digest(file))
    report(out/'stimulus.csv',list(records.values()),not write)

def negative(raw,key,n):
    need(re.findall(r'(?m)^Fatal: (.*)$',raw)==[f'EXPECTED_AXI_ROW_FAULT reason={n} released=0'] and
         'ALL PASS' not in raw and all(not items(raw,k) for k in
           ('STEP','QTRACE','AXROW','CHAIN','EXPORTED','SESSION')),'missing refusal '+raw[-1200:])
    return dict(path=key,flaw=FLAWS[n-1],released=0)

def initial_image(c):
    # If the input history has 255 positions, slot 255 is still empty.
    text=''.join(f'{v:032x}\n' for v in payload.snapshot(c.first,c.v==2))
    if c.first>=256:need(text==handoff.image(c.first,c.v==2),'initial image mismatch')
    return text

def execute(w,d,key,tag,b,f,c,*,image_text=None):
    with tempfile.TemporaryDirectory(dir=w,prefix='work_')as td:
        j=Path(td)
        shutil.copytree(w/'xsim.dir/stream',j/'xsim.dir/stream')
        for p in (LAB/'data/incoming.hex',HERE/'qst.hex'):shutil.copyfile(p,j/p.name)
        (j/'before.hex').write_text(initial_image(c) if image_text is None else image_text,encoding='ascii',newline='\n')
        if c.mode>=2:shutil.copyfile(d.parent/stamp(c),j/'pause.hex')
        vectors.make(j,c.first,c.n,c.q,False)
        options=opts(tag,b,f,c)
        try:raw=simulate(j,options)
        finally:
            for name,suf in [('run.log','.log'),('after.hex','.hex'),('payload.csv','_bus.csv')]:
                if name=='payload.csv' and not options['capture']:continue
                if (j/name).is_file():shutil.copyfile(j/name,d/(c.key+suf))
    if f:negative(raw,key,f)
    else:log_pass(raw,c.key)
    print(c.key,items(raw,'SESSION') if not f else 'refused',flush=True)

def launch(out,workers,brief,resume):
    prepare(out,brief,True)
    for key,z in builds(brief):
        d=sub(out,key,z);d.mkdir(exist_ok=resume)
        todo=[]
        for g,b,f,c in cases(key,z,brief):
            if resume and (d/(c.key+('.log' if f else '.hex'))).exists():
                raw=read(d/(c.key+'.log'))
                if f:negative(raw,key,f)
                else:log_pass(raw,c.key)
            else:todo.append((g,b,f,c))
        if not todo:continue
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='axbatch_')as td:
            w=Path(td)
            build(w,d,key,z)
            with ThreadPoolExecutor(workers)as pool:
                jobs=[pool.submit(execute,w,d,key,*spec)for spec in todo]
                try:
                    for f in as_completed(jobs):f.result()
                except BaseException:
                    for f in jobs:f.cancel()
                    raise

def inspect(out,key,z,tag,b,f,c,*,translate=None,dims=16,packed=None):
    d=sub(out,key,z)
    raw=read(d/(c.key+'.log'))
    options=opts(tag,b,f,c)
    v,roll,ingress,extra=PATHS[key]
    need(items(raw,'AXI_ROWS')==[dict(mode=v,rows=b,buffered=z,flaw=f)] and
         all(f'-testplusarg {k}={n} 'in raw for k,n in options.items()) and
         items(raw,'IMPORTED')==[dict(words=8192,first=c.first,phase=0,b=int(v==2))],'input or batch settings')
    if f:return negative(raw,key,f)
    if v==2:
        rows=whole.parse_whole(d,('linear',roll,1),c,16,extra,ingress,dims=dims)
        need(items(raw,'HEADROOM')==[dict(t=r['t'],extra=extra,capacity=16*dims*(2-roll))for r in rows],
             'wrong B capacity')
        reader=items(raw,'READER')
        need(len(reader)==len(rows) and all(x['t']==r['t'] and x['linear']==1 and
             x['requests']==512 and x['inputs']==x['outputs']==8192 and x['extra']==extra
             for x,r in zip(reader,rows)),'B read coverage')
    elif v==6:rows=scan.parse_scan(d,c,1,4,3)
    else:rows=parse_qst(d,c)
    clocks=sum(r['total']for r in rows)
    need(items(raw,'EXPORTED')==[dict(words=8192,next=c.first+c.n,phase=clocks,b=int(v==2))] and
         (c.mode<4 or clocks<c.size),'session phase')
    if packed is None:handoff.verify_image(d/(c.key+'.hex'),c.first+c.n,v==2)
    else:
        need(v==2 and dims in (4,8,16) and read(d/(c.key+'.hex')).lower()==packed(c.first+c.n,dims),
             'bad packed final image')
    marks=items(raw,'AXROW')
    chain=items(raw,'CHAIN')
    need(len(marks)==4*c.n and len(chain)==c.n,'incomplete updates')
    heads=[];steps=[];bus=[];meta=dict(condition=tag,path=key,rows=b,qstb=z)
    for i,(x,readinfo) in enumerate(zip(rows,chain)):
        tick=x['t']
        need(readinfo['t']==tick and readinfo['reads']==512 and 0<readinfo['early']<=512 and
             x['q']==4 and x['final']==2048 and x['aw']==x['ack'] and x['scales']==4,'read window')
        block=marks[4*i:4*i+4]
        for h,y in enumerate(block):
            need(y['h']==h and y['t']==tick and y['tag']==0x22000+4*h and
                 0<=y['launch']<y['scale']<y['scale_b']<=y['last_b']<y['end_tick']<=x['update'] and
                 y['scale']<y['code']<y['tail']<y['end_tick'] and
                 y['tail']-y['code']>=(127 if v==4 else 7),'QST row timing '+str(y))
            if h%b:
                prev=block[h-1]
                need(all(y[k]==prev[k]for k in ('launch','last_b','end_tick')) and
                     prev['tail']<y['scale'] and prev['scale_b']<y['scale_b'],'row order')
            else:
                need(y['launch']==(block[h-1]['end_tick'] if h else 0),'command count')
            heads.append(dict(name=c.name,**meta,**y,scale_byte=131072+1024*h+4*(tick%256)))
        need(block[-1]['end_tick']==x['update'] and block[0]['end_tick']==x['head0'],'last QST')
        steps.append(dict(**meta,**{k:x[k] for k in ('name','variant','group','banks','q','mode','prob','seed',
            'fence','t','rd','delay','total','update','read','drain','scales','aw','ack','idle','peakbuf',
            'peakbus','stall','starve','final','forwarded','stale','local_beats','qst_stall')},
            commands=4//b,ar=512,wait_tail=sum(y['end_tick']-y['tail'] for y in block[b-1::b])))
    controls=items(raw,'PAYLOAD')
    if options['capture']:
        import bus_stats
        which='b4' if v==2 else key
        observed=bus_stats.data_file(d/(c.key+'_bus.csv'))
        if translate is not None:observed=map(translate,observed)
        entries=payload.audit(observed,which,payload.BASE,c.first,c.n,dims=dims)
        total=0
        need(len(entries)==len(controls)==c.n,'capture count')
        for y,x,u in zip(entries,steps,controls):
            total+=x['total']
            need(y['cycles']==x['total'] and x['ack']==y['v_writes'] and x['idle']==int(not y['pending_slots'])
                and u==dict(t=x['t'],ticks=x['total'],end_tick=total),'capture mismatch')
            bus.append(dict(name=c.name,**meta,**y))
    else:need(not controls,'unexpected probe')
    run=summarize(c,rows)
    run.update(**meta,rd=c.rd,commands=c.n*4//b,scales=4*c.n,words=c.n*2048,
         wait_tail=sum(x['wait_tail']for x in steps),freezes=sum(x['qst_stall']for x in steps),
         max_inflight=max(x['peakbus']for x in steps),fence=c.fence)
    return run,steps,heads,bus

def measure_pairs(records):
    for (tag,k,z,b),r in records.items():
        if b==1:continue
        old=records[tag,k,z,1]
        base=records[tag,k,0,1]
        group=records[tag,k,0,b]
        need(all(o[key]==r[key] for o in (old,base,group)for key in
            ('q','v','mode','seed','prob','n','first','rd','fence','writes','scales','words')),'pair mismatch')
        yield dict(condition=tag,path=k,n=r['n'],qstb=z,bundle=b,single=old['cycles'],multi=r['cycles'],
             reduced_commands=old['commands']-r['commands'],saved=old['cycles']-r['cycles'],
             pct=f"{pct(old['cycles'],r['cycles']):.5f}",single_update=old['update'],multi_update=r['update'],
             single_max=old['slowest'],multi_max=r['slowest'],old_single=base['cycles'],old_group=group['cycles'],
             saved_vs_old=base['cycles']-r['cycles'],overall=f"{pct(base['cycles'],r['cycles']):.5f}",
             buffer_only=group['cycles']-r['cycles'])

def compare(records,brief):
    for tag in (('brief',)if brief else ('normal','slow','long','wrap')):
        # Same permission to batch on all paths. QSTB only applies to
        # contiguous writes (not 256-stride column instructions).
        for b in (1,4):
            for z in (0,1):
                keys=tuple(k for k,q in builds(brief)if q==0)
                table={k:records[tag,k,0 if k=='fifo' else z,b]for k in keys}
                f=table['fifo'];w=table['wc16']
                need(all(x[k]==w[k]for x in table.values()for k in
                     ('mode','q','n','first','seed','prob','rd','commands','words','scales')),'nonpaired paths')
                info=dict(condition=tag,rows=b,qstb=z,n=w['n'],seed=w['seed'],rd=w['rd'],
                     **{k:r['cycles']for k,r in table.items()},**{k+'_peak':r['slowest']for k,r in table.items()},
                     saved_fifo=f"{pct(f['cycles'],w['cycles']):.5f}",
                     saved_b4=f"{pct(table['b4']['cycles'],w['cycles']):.5f}")
                if not brief:
                    info.update(dual_vs_rolling=table['b4']['cycles']-table['b8']['cycles'],
                                plus_vs_dual=table['b8']['cycles']-table['bplus']['cycles'])
                yield info

def check(out,verify=True,brief=False,regenerate=False):
    prepare(out,brief,regenerate=regenerate)
    sessions={};steps=[];heads=[];images={};faults=[];captures=[];focus=[]
    for k,z in builds(brief):
        d=sub(out,k,z)
        comp,elab=read(d/'compile.log'),read(d/'elab.log')
        need('ERROR:' not in comp+elab and 'Built simulation snapshot' in elab and
              all('analyzing module '+x in comp for x in ('axi_rows','otpu_quant','otpu_mxu','tb_stream')),
              'missing AXI multi-row build '+d.name)
        for tag,b,f,c in cases(k,z,brief):
            value=inspect(out,k,z,tag,b,f,c)
            if f:
                faults.append(value)
                continue
            sess,x,h,p=value
            index=tag,k,z,b
            need(index not in sessions,'duplicate command width')
            sessions[index]=sess;steps.extend(x);heads.extend(h);captures.extend(p)
            key=c.first+c.n,c.v==2
            digest_now=digest(d/(c.key+'.hex'))
            need(images.setdefault(key,digest_now)==digest_now,'final payload differs')
            if tag in ('normal','brief') and k in ('wc16','fifo','b4'):focus+=h[:4]
            if not brief and tag in ('normal','slow','long','public'):
                need(sess['n']==17 and sess['scales']==68 and sess['writes']==(
                     8704 if c.v==4 or tag=='public' else 544 if c.v==2 else 1024),
                     'wrong amount of work or missing tail')
    pairs=list(measure_pairs(sessions))
    methods=list(compare(sessions,brief))
    n=len(steps)
    need((len(sessions),n,len(heads),len(faults),len(pairs),len(methods),len(captures),len(focus))==
         ((10,20,80,27,5,4,10,40)if brief else(91,1085,4340,27,48,16,42,40)),'AXI command coverage')
    need(sum(x['final'] for x in steps)==n*2048 and all(r['max_inflight']<=8 for r in sessions.values()),
         'incomplete output or read credit violation')
    for name,rows in [('sessions',list(sessions.values())),('steps',steps),('heads',heads),('faults',faults),
              ('pairs',pairs),('methods',methods),('captures',captures),
              ('focus',sorted(focus,key=lambda r:(r['path'],r['rows'],r['qstb'],r['h'])))]:
        report(out/(name+'.csv'),rows,verify)
    print(csv_text(methods),flush=True)

def score(out,verify=True):
    # Single-head control uses tag translation and a new completion adapter.
    # Match every data-path count and clock to prior unbatched experiments.
    data=load_int(out/'steps.csv')
    refs={name:load_int(SAVED/name/'steps.csv')for name in ('stability','head_start','payload')}
    rows=[]
    for tag in ('normal','slow','long','period'):
        for k,(v,_,_,_)in PATHS.items():
            if tag=='period' and k not in ('fifo','wc16','b4'):continue
            if k=='bplus' and tag in ('normal','slow'):continue
            if tag=='period':
                source='payload';old=[r for r in refs[source] if r['name']=='bus_'+k]
            elif tag=='long':
                source='head_start'
                path={'b4':'base','b8':'dual','bplus':'mid8'}.get(k,k)
                old=[r for r in refs[source] if r['path']==path and r['condition']==tag]
            else:
                source='stability'
                old=[r for r in refs[source] if r['path']==k and r['condition']==tag and r['seed']==731001]
            new=[x for x in data if x['path']==k and x['qstb']==0 and x['rows']==1 and x['condition']==tag]
            common=[a for a in old[0] if a in new[0] and a not in ('name','condition','path')]
            need(len(old)==len(new)==(3 if tag=='period'else 17) and all(
                 x[t]==y[t] for x,y in zip(old,new)for t in common),'single-command control '+tag+' '+k)
            rows.append(dict(condition=tag,path=k,source=source,steps=len(old),fields=len(common),
                             cycles=sum(y['total'] for y in new)))
    need(len(rows)==16 and sum(r['steps'] for r in rows)==230,'reference replay')
    report(out/'replay.csv',rows,verify)
    print('AXI one-head controls matched. Steps:',sum(r['steps']for r in rows),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('check','demo','run','resume','score'))
    p.add_argument('--folder',type=Path)
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.action=='check':
        d=a.folder or SAVED/'axi_batch'
        brief=d.name.startswith('stream_axi_batch_demo_')
        check(d,brief=brief,regenerate=True)
        if not brief:score(d)
    else:
        if a.action!='score':tools()
        d=a.folder if a.action in ('resume','score') else dest('axi_batch_demo' if a.action=='demo' else 'axi_batch')
        need(d and d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
            r'stream_axi_batch_(?:demo_)?\d{8}_\d{6}_\d+',d.name),'use original run folder')
        brief=d.name.startswith('stream_axi_batch_demo_')
        if a.action!='score':launch(d,a.jobs,brief,a.action=='resume')
        check(d,False,brief,True);check(d,True,brief)
        if not brief:score(d,False);score(d)
