"""Drive QST, AXI model and MXU from v_endpoint. Export handoff checkpoints."""
from common import *
from session import Case
from analysis import load_int
import argparse,mix,endpoint,assembled

def cases(short):
    if short:
        yield Case('pair',n=2)
    else:
        yield Case('through',n=20,first=253)
        for n,t in ((5,253),(3,510)):
            yield Case('wrap'+str(t),n=n,first=t,p=35,seed=20261227,mode=5)

def observe(out,c,compare_old=True):
    log=read(out/(c.key+'.log'))
    need(items(log,'DIRECT_LINK')==[dict(qst=1,bus=1,mxu=1)],'direct connections missing')
    rows=endpoint.parse(out,'wc16',c)
    raw=items(log,'LINK')
    need(len(raw)==c.n,'missing LINK')
    data=read(LAB/'data/incoming.hex').splitlines()
    def code(t):return int(data[32*t][-2:],16) if t>=0 else 0
    mask=0
    events=[]
    for i,(x,r) in enumerate(zip(raw,rows)):
        t=c.first+i
        slot=t%256
        mask|=1<<(slot%16)
        fence=int(slot%16==15 or i==c.n-1)
        base=assembled.BASE
        address=base+16*(slot//16)
        scale=base+131072+16*(slot//4)
        need((x['t'],r['t'],x['slot'],x['mask'],x['old'],x['new'],x['addr'])==
             (t,t,slot,mask,code(t-256),code(t),address),'side-by-side byte mismatch '+str(x))
        need((x['scale_aw'],x['scale_keep'])==(scale,15<<(4*(slot%4))),'scale check')
        need(x['public']==fence==r['idle'] and x['v_aw']==r['ack']==512*fence and
             0<x['head0']<x['head3']<x['visible_at_arm']==r['update']<x['first_ar']<=x['byte_in']
             <x['byte_out']<x['last_out']<x['checked_at']==r['total'] and
             x['first_out']<=x['byte_out'] and x['byte_in']<x['last_in']<x['last_out'],'order '+str(x))
        if fence:
            need((x['first_aw'],x['last_aw'])==(address,address+511*256) and
                 x['first_ar']<x['last_b']<x['commit'] and x['last_out']<x['commit'] and
                 x['commit']+1==x['checked_at'],'V handoff '+str(x))
            mask=0
        else:need(all(x[k]==-1 for k in ('commit','first_aw','last_aw','last_b')),'early physical write')
        events.append(dict(name=c.name,**x))
    need(mask==0,'dirty tail')
    if not compare_old:return rows,events
    if c.name=='through':
        ref=load_int(SAVED/'striped_compare/steps.csv')
        ref=[z for z in ref if z['name']=='m1' and z['group']==16]
        compare=rows[3:]
    elif c.name=='pair':
        ref=[z for z in load_int(SAVED/'striped_compare/steps.csv') if z['name']=='pair' and z['group']==16]
        compare=rows
    else:
        ref=[z for z in load_int(SAVED/'window_batch/steps.csv') if z['name']==c.name and z['group']==16]
        compare=rows
    need(len(compare)==len(ref) and all(r[k]==z[k] for r,z in zip(compare,ref)
             for k in ('t','total','update','drain','read','ack','final','idle')),'direct control mismatch')
    return rows,events

def check(out,verify=True,short=False):
    events=[];steps=[]
    for c in cases(short):
        r,e=observe(out,c)
        events.extend(e);steps.extend(r)
    focus=[dict(run=x['name'],t=x['t'],slot=x['slot'],mask=f"0x{x['mask']:04X}",
                old_ddr=x['old'],to_mxu=x['new'],head0=x['head0'],head3=x['head3'],
                arm=x['visible_at_arm'],arrival=x['byte_in'],sent=x['byte_out'],v_writes=x['v_aw'],
                last_b=x['last_b'],last_out=x['last_out'],commit=x['commit'],end=x['checked_at'],
                published=x['public'],v_word=f"0x{x['addr']:08X}",scale_word=f"0x{x['scale_aw']:08X}",
                scale_mask=f"0x{x['scale_keep']:04X}") for x in events
                 if short or x['name']=='through' and x['t'] in (255,256,257,270,271,272)]
    if not short:
        need(len(events)==28 and len(focus)==6,'lesson coverage')
        for t in (256,257):
            same=[x for x in events if x['t']==t]
            need(len(same)==2 and same[0]['new']==same[1]['new'] and
                 [x['public'] for x in same]==[0,int(t==257)],'early handoff')
    for key,values in (('focus',focus),('trace',events),('steps',steps)):report(out/(key+'.csv'),values,verify)
    print(csv_text(focus),flush=True)

def run(out,short):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='direct_') as td:
        stage=Path(td)
        mix.build(stage,out,16,owner=True,window=True,assembled=True,route=3,interleaved=True,endpoint=6,linked=True)
        for c in cases(short):
            endpoint.execute(stage,out,'wc16',c,0)
            observe(out,c)
    check(out,False,short)
    check(out,True,short)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','demo','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'checkpoints')
    a=p.parse_args()
    if a.action=='check':check(a.folder)
    else:
        tools()
        short=a.action=='demo'
        run(dest('link_demo' if short else 'checkpoints'),short)
