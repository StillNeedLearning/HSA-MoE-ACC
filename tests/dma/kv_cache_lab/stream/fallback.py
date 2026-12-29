"""Compare a real no-conversion FIFO fallback with both layout-advisor choices.

All 80 positions are charged. The first 16 positions of the adaptive branch
use WC with a fence after every position. Read the exact released 128 KiB
image at position 272 into each suffix. The straight FIFO control runs all
80 positions without a decision. The extra normal-write case shares its
entire pause schedule with the earlier slow-write example.
"""
from common import *
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from session import Case,summarize
from analysis import load_int
import layout_advisor as adv,handoff,argparse

GROUPS=('smooth','periodic','slow','normal')
def make(key,tag):
    # Use exactly the same timing stream for normal / slow. Only B latency differs.
    m,p,seed=adv.SERVICE['slow' if key=='normal' else key]
    if key=='normal':m=4
    first,n,v={'straight':(256,80,4),'observe':(256,16,6),'fifo':(272,64,4),
               'keep':(272,64,6),'move':(272,64,2)}[tag]
    return Case(key+'_'+tag,mode=m,p=p,seed=seed,n=n,first=first,v=v,fence=int(v==6))

def run_segment(work,out,c,phase,resume):
    if not resume or not (out/(c.key+'.hex')).exists():
        res=handoff.consume(work,out,c,phase)
    else:res=handoff.parse_branch(out,c,phase)
    ticks=sum(x['total'] for x in res)
    print(c.name,len(res),ticks,flush=True)
    return res

def trial(work,out,key,tag,clock,resume):
    c=make(key,tag)
    d=out/key/('start' if tag=='straight' else 'after')
    phase=0 if tag=='straight' else clock
    if c.v==2:phase+=handoff.migrate(work,d,c,0,phase)
    rows=run_segment(work,d,c,phase,resume)
    if c.v==2:handoff.migrate(work,d,c,1,phase+sum(x['total'] for x in rows))

def sources(base,out,key):
    if key=='normal':
        d=out/key/'start';c=make(key,'observe')
        rs=handoff.parse_branch(d,c,0)
    else:
        d=base/'sample'/key;c=adv.case(key,key,warm=True)
        rs=adv.observe(base/'sample',key)
    need(len(rs)==16 and all(x['ack']==512 and x['idle'] for x in rs),'a prefix is not public')
    return d/(c.key+'.hex'),rs

def run(out,reference,jobs,resume):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='fallback_') as td:
        w=Path(td)
        handoff.build(w,out)
        for key in GROUPS:
            d=out/key/'start'
            d.mkdir(parents=True,exist_ok=resume)
            initial=d/'original.hex'
            if not initial.exists():initial.write_text(handoff.image(256,False),encoding='ascii',newline='\n')
            handoff.verify_image(initial,256,False)
        run_segment(w,out/'normal/start',make('normal','observe'),0,resume)
        observed={}
        for key in GROUPS:
            path,r=sources(reference,out,key)
            observed[key]=[x['total'] for x in r]
            d=out/key/'after';d.mkdir(exist_ok=resume)
            if not (d/'original.hex').exists():shutil.copyfile(path,d/'original.hex')
            need(path.read_bytes()==(d/'original.hex').read_bytes(),'wrong prefix transferred')
        # Run the same RTL for all four prefixes before evaluating any new suffix.
        _,advice=adv.gate_run(out,observed)
        print('Observed',[(k,sum(v),advice[k+'_one_64']['move']) for k,v in observed.items()],flush=True)
        trials=[('normal','keep'),('normal','move')]
        trials.extend((key,tag) for key in GROUPS for tag in ('fifo','straight'))
        with ThreadPoolExecutor(jobs) as pool:
            adv.wait_all(pool,[pool.submit(trial,w,out,k,t,sum(observed[k])+1,resume) for k,t in trials])
    check(out,False,reference)
    check(out,True,reference)

def check(out,verify=True,reference=None):
    ref=reference or SAVED/'advisor'
    totals=[];steps=[];pairs=[];prefixes=[];observed={}
    def add(c,r,clock):
        need(len(r)==c.n and all(x['idle'] and x['scales']==4 and x['final']==2048
                 and x['ack']==(32 if c.v==2 else 512) for x in r),'publication mismatch')
        totals.append(dict(phase=clock,**summarize(c,r)))
        for x in r:
            steps.append(dict(phase=clock,**{k:x[k] for k in
                ('name','t','q','variant','group','banks','mode','seed','prob',
                 'update','read','drain','total','aw','ack','idle','scales','final','forwarded')}))
        return totals[-1]['cycles']
    for key in GROUPS:
        path,r=sources(ref,out,key)
        observed[key]=[x['total'] for x in r]
        image=out/key/'after/original.hex'
        need(path.read_bytes()==image.read_bytes(),'history bytes changed')
        handoff.verify_image(image,272,False)
        handoff.verify_image(out/key/'start/original.hex',256,False)
        if key=='normal':add(make(key,'observe'),r,0)
    samples,choices=adv.gate_check(out,observed)
    prev=load_int(ref/'pairs.csv')
    for key in GROUPS:
        history=sum(observed[key]);clock=history+1
        orig=out/key/'start';alt=out/key/'after'
        full=make(key,'straight');fifo=make(key,'fifo')
        fs=handoff.parse_branch(orig,full,0)
        fr=handoff.parse_branch(alt,fifo,clock)
        static=add(full,fs,0);dynamic=add(fifo,fr,clock)
        # Compare the same-matrix path after one observation with the
        # original no-policy run. Deterministic gates should match per step.
        if key in ('smooth','periodic'):
            need([x['total'] for x in fs[16:]]==[x['total'] for x in fr],'FIFO timing mismatch')
        if key=='normal':
            d=alt;wc=make(key,'keep');b=make(key,'move')
        else:
            d=ref/'suffix'/key;wc=adv.case(key,key);b=adv.case(key,key,moved=True)
            need(read(d/'original.hex')==read(alt/'original.hex'),'prefix image changed')
        forward=handoff.verify_move(d,b,0,clock)
        keep=handoff.parse_branch(d,wc,clock)
        body=handoff.parse_branch(d,b,clock+forward)
        left=sum(x['total'] for x in keep)
        moved=sum(x['total'] for x in body)
        back=handoff.verify_move(d,b,1,clock+forward+moved)
        if key=='normal':
            add(wc,keep,clock);add(b,body,clock+forward)
        expected=read(d/'back.hex').lower()
        for image in (orig/(full.key+'.hex'),alt/(fifo.key+'.hex'),d/(wc.key+'.hex')):
            need(read(image).lower()==expected,'unequal final image '+str(image))
        sf,sk,sb=0,0,forward
        for i,(f,x,y) in enumerate(zip(fr,keep,body),1):
            need(f['t']==x['t']==y['t']==271+i and f['idle']==x['idle']==y['idle']==1,'suffix position')
            sf+=f['total'];sk+=x['total'];sb+=y['total']
            prefixes.append(dict(condition=key,n=i,t=f['t'],fifo=sf,keep=sk,move_one_way=sb,
                   gain_vs_best_original=min(sf,sk)-sb,full_fifo=sum(z['total'] for z in fs[:16+i])))
        need(sf==dynamic and sk==left and sb==forward+moved,'prefix sums')
        for restore in (0,1):
            dec=choices[key+('_back_64' if restore else '_one_64')]
            to_b=forward+moved+restore*back
            chosen=clock+(to_b if dec['move'] else left)
            if key!='normal':
                match,=[r for r in prev if r['condition']==key and r['restore']==restore]
                need((match['chosen_total'],match['keep'],match['b_with_cost'])==(chosen,left,to_b),
                     'decision parity')
            candidates={'fifo':dynamic,'keep':left,'B':to_b}
            best=min(candidates,key=candidates.get)
            pairs.append(dict(condition=key,restore=restore,measured=history,decision=1,
                one_way_copy=forward,return_if_needed=back,lead_in_fifo=sum(r['total'] for r in fs[:16]),
                remaining_fifo=dynamic,remaining_keep=left,remaining_B=to_b,
                chosen='B' if dec['move'] else 'keep',best_at_fork=best,full_chosen=chosen,
                straight_fifo=static,net_vs_straight_fifo=static-chosen,
                loss_at_fork=chosen-clock-candidates[best],first_ahead_both=next(
                    (x['n'] for x in prefixes[-64:] if x['gain_vs_best_original']>0),'none') if not restore else 'na'))
    need((len(steps),len(totals),len(prefixes),len(pairs))==(720,11,256,8),'FIFO control coverage')
    for fn,data in (('samples',samples),('sessions',totals),('steps',steps),('prefixes',prefixes),('pairs',pairs)):
        report(out/(fn+'.csv'),data,verify)
    print(csv_text(pairs),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run','resume'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    p.add_argument('--reference',type=Path,default=SAVED/'advisor')
    p.add_argument('--jobs',type=int,choices=(1,2,3,4),default=2)
    a=p.parse_args()
    if a.action=='check':check(a.folder or SAVED/'fallback',True,a.reference)
    else:
        tools()
        out=a.folder if a.action=='resume' else dest('fallback')
        need(out and out.resolve().parent==(LAB/'runs').resolve() and re.fullmatch(
            r'stream_fallback_\d{8}_\d{6}_\d+',out.name),'use original experiment')
        run(out,a.reference,a.jobs,a.action=='resume')
