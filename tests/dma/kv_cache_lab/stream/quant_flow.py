"""Can the upstream two-entry register slice isolate the quantizer?
Same host V addresses, same physical lock, same simultaneous DMA observers.
Pause injection is on the TMEM grant, besides the existing bus pauses.
"""
from common import *
from analysis import load_int
from concurrent.futures import ThreadPoolExecutor,as_completed
from contextlib import redirect_stdout
import io,argparse,row_host as rh,axi_batch as ax

def folder(out,p,h):
    return out/f'cut{p}_hold{h}'

def run(out,workers):
    for p in (1,0):
        logs=out/f'build{p}';logs.mkdir()
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='cut_test_')as td:
            w=Path(td)
            ax.build(w,logs,'wc16',1,True,p)
            for h in (0,1):
                shutil.copytree(logs,folder(out,p,h)/'build_wc16_1')
            with ThreadPoolExecutor(workers)as pool:
                tasks=[pool.submit(rh.execute,folder(out,p,h),w,'wc16',1,0,n,dict(t_hold=h))
                    for h,n in ([(0,0),(1,0)]+([(1,i)for i in (1,2,3)]if p else []))]
                try:
                    for f in as_completed(tasks):f.result()
                except BaseException:
                    for f in tasks:f.cancel()
                    raise

def check(out,verify=True):
    tests=[];stage=[];steps=[];problems=[];data={}
    c=rh.spec('wc16',1)[-1]
    for p in (0,1):
        src=out/f'build{p}'
        need('analyzing module quant_link' in read(src/'compile.log') and
             'otpu_rs' in read(src/'elab.log'),'no register slice build')
        for h in (0,1):
            root=folder(out,p,h)
            for f in ('compile.log','elab.log'):
                need(digest(root/'build_wc16_1'/f)==digest(src/f),'mixed simulation builds')
            with redirect_stdout(io.StringIO()):rh.check(root,verify,True)
            result,=load_int(root/'peers.csv')
            ident=dict(cut=p,hold=h)
            sub=ax.sub(rh.place(root,'wc16',1,0,0),'wc16',1)
            log=read(sub/(c.key+'.log'))
            need(f'-testplusarg t_hold={h} 'in log,'missing pause option')
            events=items(log,'CUT')
            heads=items(log,'AXROW')
            counters=load_int(root/'steps.csv')
            need(len(events)==len(counters)==3 and len(heads)==12,'missing reports')
            for i,(v,s)in enumerate(zip(events,counters)):
                need(v['t']==s['t']==255+i and (v['head'],v['cut'],v['pause'])==(0,p,h) and
                     v['input_words']==v['output_words']==36 and v['high']==2*p and
                     v['entered']+p==heads[4*i]['scale'] and v['ended']+v['tail']==heads[4*i+3]['tail']
                     and v['entered']<v['ended']<s['update'] and
                     v['sink_wait']==s['qst_stall'] and (v['tmem_stop']>0)==bool(h)
                     and (v['tail']>0)==bool(p),'quantizer flow '+str(v))
                stage.append(v)
                steps.append(dict(**ident,**{k:x for k,x in s.items() if k!='name'},name=root.name))
            data[p,h]=counters
            tests.append(dict(**ident,update=sum(y['update']for y in counters),
                  read=sum(y['read']for y in counters),drain=sum(y['drain']for y in counters),
                  body=result['body'],with_guard=result['charged'],
                  **{k:sum(v[k]for v in events)for k in ('input_words','output_words','source_wait',
                    'sink_wait','tmem_stop','tail')},peak=max(v['high'] for v in events),
                  stale=result['without_lock'],published=result['after_release']))
            if p and h:
                for n in (1,2,3):
                    neg=ax.sub(rh.place(root,'wc16',1,0,n),'wc16',1)
                    raw=read(neg/(c.key+'.log'))
                    need(all(x['cut']==x['pause']==1 and x['input_words']==x['output_words']==36
                         for x in items(raw,'CUT')) and len(items(raw,'CUT'))==(2 if n<3 else 3),
                         'missing negative progress')
                    problems.append(rh.negative(raw,n))
    for records in data.values():
        for x,y in zip(records,data[0,0]):
            for k in ('t','commands','scales','aw','ack','ar','local_beats','final',
                      'stale','forwarded','idle','read','drain'):
                need(x[k]==y[k],'unmatched transfer '+k)
    need(len(stage)==12 and len(problems)==3,'coverage')
    for key,rows in [('pairs',tests),('steps',steps),('path',stage),('faults',problems)]:
        report(out/(key+'.csv'),rows,verify)
    print(csv_text(tests),flush=True)

def score(out,verify=True):
    old=SAVED/'row_host'
    current=folder(out,0,0)
    matches=[]
    for table in ('peers','loads','steps','captures','handoff','focus'):
        sample=load_int(current/(table+'.csv'))
        ref=load_int(old/(table+'.csv'))
        rows=[x for x in ref if x['path']=='wc16' and x['qstb']==1 and
              (x.get('observer',0)==0 if table not in ('loads','peers')else x['head']==0)]
        need(sample==rows,'direct timing differs '+table)
        matches.append(dict(table=table,rows=len(rows),fields=len(rows[0])))
    c=rh.spec('wc16',1)[-1]
    def trace(d):return ax.sub(rh.place(d,'wc16',1,0,0),'wc16',1)/(c.key+'_bus.csv')
    need(digest(trace(current))==digest(trace(old)),'actual bus changed')
    report(out/'replay.csv',matches,verify)
    print('PASS: identical uncut four-head reference including all bus cycles.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=('run','check','score'),default='check',nargs='?')
    ap.add_argument('--jobs',type=int,choices=(1,2),default=1)
    ap.add_argument('--folder',type=Path)
    a=ap.parse_args()
    d=a.folder or SAVED/'quant_flow'
    if a.action=='run':
        tools();d=dest('quant_flow');run(d,a.jobs)
    if a.action!='check':
        need(d.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
            r'stream_quant_flow_\d{8}_\d{6}_\d+',d.name),'use a fresh quant_flow output folder')
        check(d,False);score(d,False)
    check(d);score(d)
