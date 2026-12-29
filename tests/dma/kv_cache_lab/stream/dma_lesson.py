"""Replay upstream DMA, RAMs and TMEM against an ordered chunk test fixture."""
from common import *
from qst import QUANT
import argparse

DMA=QUANT.parents[1]/'dma/otpu_dma.sv'
def build(out):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='ldst_lesson_') as tmp:
        w=Path(tmp)
        sources=[LAB/'rtl'/f for f in ('otpu_pkg.sv','otpu_tech_ram.sv','otpu_tmem.sv')]
        need(DMA.is_file(),'upstream DMA is missing')
        try:
            compile_sim(w,[*sources,DMA,HERE/'qst_guard.sv',HERE/'tb_dma_lesson.sv'],'tb_dma_lesson',debug=True)
            shutil.copyfile(HERE/'dma_lesson.tcl',w/'dma_lesson.tcl')
            log_pass(simulate(w,{},batch='dma_lesson.tcl'),'DMA lesson')
        finally:
            for f in ('compile.log','elab.log','run.log','dma_lesson.vcd'):
                if (w/f).is_file():shutil.copyfile(w/f,out/f)

def wave_rows(path):
    from wavecheck import events
    from collections import defaultdict
    previous={}
    trace=defaultdict(list)
    for ns,current in events(path):
        if current.get('clk')==1 and previous.get('clk')==0 and previous.get('rst')==0 and previous.get('op'):
            x=previous
            trace[x['seqno'],x['op']].append(dict(**x,ns=ns,after_done=current['done'],after_err=current['err'],
                      after_held=current['held'],ack=(current['wg']==x['wg']+1)))
        previous=current
    return trace

def verify_command(trace,idx,op,length,failed=False):
    frames=trace[idx,op]
    done=[j for j,f in enumerate(frames) if f['after_done']]
    errors=[j for j,f in enumerate(frames) if f['after_err']]
    need(length>0 and len(frames)>=length and frames[0]['start']==frames[0]['rdy']==1 and
         sum(f['start'] for f in frames)==1 and all(
            f['age']==j and f['ns']==frames[0]['ns']+10*j for j,f in enumerate(frames)),
         'missing command or time gap '+str((idx,op)))
    if failed:need(not done and errors==list(range(length-1,len(frames))),'timeout differs from waveform')
    else:need(done==[length-1] and not errors,'completion differs from waveform')
    need(all(f['q_private']==1 and f['idle']==(1 if idx==4 else f['public_fence']) for f in frames),
         'private/public wiring')
    return frames

def check(out,verify=True):
    trace=wave_rows(out/'dma_lesson.vcd')
    raw=read(out/'run.log');log_pass(raw,'LD/ST and WAITW')
    moves=items(raw,'DMA_LESSON')
    polls=items(raw,'WAIT_LESSON')
    samples=items(raw,'D_EVENT')
    need([x['id'] for x in moves]==list(range(231)) and [x['id'] for x in polls]==list(range(301,310))
         and len(trace)==471,'DMA coverage')
    def selected(ident,op):return [s for s in samples if s['id']==ident and s['op']==op]
    def aligned(start,size):
        return list(range(start//32*32,start+size,32)) if size else []
    def count_bits(f,key):return sum(bin(r[key]).count('1') for r in f)
    def requests(f):return [r for r in f if r['req'] and r['grant']]
    def stalls(f):return sum(r['req'] and not r['grant'] for r in f)
    def mask(addr,start,n):
        return sum(1<<j for j in range(32) if start<=addr+j<start+n)
    highlights=[];journey=[]
    for idx,r in enumerate(moves):
        src,dst,n=r['source'],r['target'],r['size']
        if idx<5:
            need((src,dst,n)==(1023,2047,3),'boundary example')
            highlights.append(dict(case=idx,read_ticks=r['ld'],write_ticks=r['st'],
                       posted_tick=r['last_wr'],last_ack_tick=r['last_ack'],acked_when_done=r['at_done'],
                       guard_tail=r['external'],safe=r['safe']))
        if idx>=7:
            off,j=divmod(idx-7,7)
            need((src,dst,n)==(992+off,2016+(off+7*j)%32,(1,3,8,31,32,33,65)[j]),'offset sweep')
        ld=verify_command(trace,idx,1,r['ld'])
        st=verify_command(trace,idx,2,r['st'])
        reads=requests(ld);writes=requests(st)
        need([x['addr'] for x in reads]==aligned(src,n) and [x['addr'] for x in writes]==aligned(dst,n)
             and len(writes)==r['stores']==sum(f['ack'] for f in st) and
             len(reads)==r['loads']==sum(f['rv'] for f in ld),'aligned transfer counts')
        need(count_bits(ld,'wen')==count_bits(st,'ren')==n and stalls(ld)==r['ld_blocks'] and
             stalls(st)==r['st_blocks'] and not count_bits(st,'wen') and not count_bits(ld,'ren'),
             'TMEM occupancy or stalls')
        need(all(not x['we'] for x in reads) and
             all(x['we'] and x['wmask']==mask(x['addr'],dst,n) for x in writes),'word mask')
        need(r['safe']==int(idx!=4) and r['at_done']==st[r['st']-1]['wg'] and
             r['safe']==st[r['st']-1]['public_fence'] and r['safe']==(r['at_done']==r['stores']),
             'fence evidence')
        if n:
            need(writes[-1]['age']==r['last_wr'] and [f['age'] for f in st if f['ack']]==
                 [x['age']+r['delay'] for x in writes] and r['last_wr']+r['delay']==r['last_ack'],'B latency')
        if idx<5:
            for op,seq in ((1,ld),(2,st)):
                labels={1:'read_chunk',2:'returned',3:'to_TMEM',4:'write_chunk',5:'ack',6:'from_TMEM'}
                for s in selected(idx,op):
                    f=seq[s['at']];k=s['kind']
                    if k in (1,4):
                        need(f['req'] and f['grant'] and f['addr']==s['addr'] and
                             (k==1 or f['wmask']==s['mask']),'bus sample')
                    if k in (3,6):
                        lane=s['mask']
                        need((f['wen' if k==3 else 'ren']>>lane)&1 and
                             (k==6 or f['lane'+str(lane)]==s['data']),'TMEM sample')
                    if k==5:need(f['ack'],'unmatched acknowledgement')
                    if k==2:need(f['rv'] and s['data']==(10 if s['addr']==992 else 20),'return example')
                if idx==0:
                    for s in selected(idx,op):
                        k=s['kind']
                        f=seq[s['at']]
                        journey.append(dict(command=('LD' if op==1 else 'ST'),ns=f['ns'],tick=s['at'],
                            event=labels[k],word=s['addr'],byte='' if k in (3,6) else 4*s['addr'],
                            lane=s['mask'] if k in (3,6) else '',
                            mask=f"0x{s['mask']:08X}" if k in (4,5) else '',
                            first_data=s['data'] if k in (2,3) else ''))
                    end=r['ld' if op==1 else 'st']-1
                    journey.append(dict(command='LD' if op==1 else 'ST',ns=seq[end]['ns'],tick=end,
                            event='done',word='',byte='',lane='',mask='',first_data=''))
    need(len(journey)==16 and moves[5]['size']==0 and moves[6]['stores']==34 and
          [r['ld'] for r in moves[:5]]==[10,12,12,12,12] and
          [r['st'] for r in moves[:5]]==[18,18,34,48,11],'three-word example')
    for r in polls:
        idx=r['id'];failed=idx in (306,308)
        fr=verify_command(trace,idx,3,r['elapsed'],failed)
        observations=selected(idx,3)
        req=requests(fr)
        answers=[s for s in observations if s['kind']==2]
        delivered=[s for s in observations if s['kind']==3]
        need(r['failed']==int(failed) and len(req)==len(answers)==r['polls'] and
             all(x['addr']==992 and not x['we'] for x in req),'polling count')
        need(len(delivered)==count_bits(fr,'wen')==sum(x['after_held'] for x in fr)==
             r['written']==r['held']==1-int(failed),'WAITW completion evidence')
        if delivered:need(delivered[0]['addr']==100 and delivered[0]['data']==r['after'],'full raw word')
        for j,(a,z) in enumerate(zip(req,answers),1):
            d=z['data']
            need(z['at']==a['age']+r['latency'] and fr[z['at']]['rv'] and
                 d==(r['after'] if j>=r['trigger'] else r['before']),'read reply')
            value=d&r['mask'];ref=r['reference']
            comparison=(value==ref if r['cmp']==0 else value!=ref if r['cmp']==1 else
                        ((value-ref)&0xffffffff)<(1<<31))
            need(comparison==(j==len(req) and not failed),'WAITW reference')
        need(answers[-1]['at']==r['last_reply'],'WAITW last response')
    need([r['elapsed'] for r in polls[:3]]==[11,31,45] and
         all(r['deadline']<r['last_reply'] and r['polls']==1 for r in polls[6:8]),'deadline examples')
    for k,values in [('journey',journey),('fence',highlights),('moves',moves),('waitw',polls),('events',samples)]:
        report(out/(k+'.csv'),values,verify)
    print('PASS: upstream DMA and TMEM. 230 safe LD/ST pairs, 1 deliberately wrong private fence, 9 WAITW cases.')
    print(csv_text(highlights),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run'),default='check',nargs='?')
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    if a.action=='run':
        tools()
        out=dest('dma_lesson')
        build(out)
        check(out,False)
    else:out=a.folder or SAVED/'dma_lesson'
    check(out)
