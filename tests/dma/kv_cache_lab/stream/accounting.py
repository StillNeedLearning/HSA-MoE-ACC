"""Join only matched QST conditions. Preserve tails, clocks and migration charges."""
from common import *
from analysis import load_int,threshold,pct
from collections import defaultdict
import argparse

def read_sessions(name):
    rows=load_int(SAVED/name/'sessions.csv')
    result={(r['name'],r['v']):r for r in rows}
    need(len(result)==len(rows),name+' duplicate result')
    for d in rows:
        need(d['cycles']==d['update']+d['read']+d['drain'] and d['fastest']<=d['slowest'] and
             d['fastest']*d['n']<=d['cycles']<=d['slowest']*d['n'] and
             d['final_step']<=d['slowest'],'accounting '+name+' '+str(d))
    return result

def equivalent(a,b):
    for column in ('mode','first','n','seed','prob','q'):
        need(a[column]==b[column],'unpaired '+column+' '+a['name']+' '+b['name'])

def percent(x,y):return f"{pct(x,y):.5f}"

def real_conditions():
    q=read_sessions('qst')
    early=read_sessions('chain')
    scan=read_sessions('scan')
    mix=read_sessions('mix')
    full=read_sessions('whole')
    moves={(r['mode'],r['prob'],r['seed']):r for r in load_int(SAVED/'layout/migrations.csv')}
    for m in (0,1,4,5):
        key=f'm{m}' if m<4 else f'm{m}_s20261223'
        f=q[key,4]
        w=q[key,6]
        b=q[key,2]
        cf=early[key,4]
        cw=early[key,6]
        cb=early[key,2]
        cost=moves[m,f['prob'],f['seed']]
        plans=[('fifo',f),('wc',w),('old_b',b),('chain_fifo',cf),('chain_wc',cw),('chain_b',cb)]
        if m in (1,5):
            plans+=[('scan_independent',scan[f'long_m{m}_s0t0b0',6]),
                    ('scan_shared8',scan[f'long_m{m}_s1t4b3',6]),
                    ('combined',mix[key+'_combined',6])]
        for k in ('two','two_early','rolling'):
            r=full[f'{k}_m{m}',2]
            if r['n']==17:plans.append((k,r))
        for kind,r in plans:
            equivalent(f,r)
            n=r['n']
            need(r['q']==4 and r['writes']=={4:8704,6:1024,2:544}[r['v']],'missing tail')
            is_b=r['v']==2
            migration=cost['to_B'] if is_b else 0
            trips=cost['round_trip'] if is_b else 0
            yield dict(condition=key,plan=kind,layout='B' if is_b else 'original',n=n,cycles=r['cycles'],
                 avg=r['avg'],slowest=r['slowest'],final=r['final_step'],v_write_requests=r['writes'],
                 scale_requests=4*n,read_bytes=131072*n,v_valid_bytes=512*n,update=r['update'],
                 read_with_overlap=r['read'],residual=r['drain'],saved_vs_fifo=percent(f['cycles'],r['cycles']),
                 saved_vs_original_wc=percent(w['cycles'],r['cycles']),saved_vs_old_b=percent(b['cycles'],r['cycles']),
                 saved_vs_chain_fifo=percent(cf['cycles'],r['cycles']),saved_vs_chain_wc=percent(cw['cycles'],r['cycles']),
                 one_way=migration,round_trip=trips,after_move=r['cycles']+migration,
                 beat_chain_fifo_after=threshold(migration,cf['cycles']-r['cycles'],n) if is_b else 'na',
                 beat_chain_wc_after=threshold(migration,cw['cycles']-r['cycles'],n) if is_b else 'na',
                 round_trip_vs_chain_fifo=threshold(trips,cf['cycles']-r['cycles'],n) if is_b else 'na')

def combined():
    by=defaultdict(dict)
    for r in read_sessions('mix').values():
        by[r['condition']][r['strategy']]=r
    for key,g in by.items():
        if len(g)!=7:continue
        f,w,x=g['fifo'],g['wc'],g['combined']
        for k,r in g.items():
            equivalent(f,r)
            need((f['rd'],f['pace'],f['profile'])==(r['rd'],r['pace'],r['profile']),'mismatched delay')
            need(r['n']==2 and r['scale_aw']==8 and r['writes']==(1024 if r['v']==4 else 512),'coverage')
        yield dict(condition=key,delay=f['rd'],pace=f['pace'],profile=f['profile'],mode=f['mode'],
                   **{k:r['cycles'] for k,r in g.items()},saved_over_fifo=percent(f['cycles'],x['cycles']),
                   saved_over_fifo_max=percent(g['fifo_max']['cycles'],x['cycles']),
                   saved_over_wc=percent(w['cycles'],x['cycles']),
                   saved_over_wc_max=percent(g['wc_max']['cycles'],x['cycles']),
                   auto_vs_fixed_wc=percent(g['wc_max']['cycles'],g['wc_auto']['cycles']),
                   only_scan_delta=g['wc_auto']['cycles']-x['cycles'],
                   avg_early_bytes=x['avg_extra_bytes'],peak_step=x['slowest'])

def gaps():
    data=read_sessions('whole')
    track=load_int(SAVED/'whole/steps.csv')
    refs=[load_int(SAVED/key/'steps.csv') for key in ('qst','chain')]
    for m in (1,5):
        refkey='m1' if m==1 else 'm5_s20261223'
        b,cb=[[x for x in rows if x['name']==refkey and x['variant']==2 and x['t']==256][0] for rows in refs]
        for variant in ('two','two_early','rolling'):
            zero,=[x for x in track if x['name']==f'{variant}_m{m}' and x['t']==256]
            for j in (0,4,8,16):
                r=zero if not j else data[f'{variant}_j{j}_m{m}',2]
                total=r['total'] if not j else r['cycles']
                need(r['update']==b['update'] and b['update']==cb['update'],'first QST changed')
                yield dict(mode=m,plan=variant,penalty=j,changes=60,inserted=j*60,old_b=b['total'],
                  chain_b=cb['total'],whole=total,extra_vs_gap0=total-zero['total'],
                  saved_vs_old=percent(b['total'],total),saved_vs_chain=percent(cb['total'],total))

def scan_cost():
    refs=read_sessions('qst')
    singles=read_sessions('mix')
    raw=load_int(SAVED/'qst/steps.csv')
    for r in read_sessions('scan').values():
        if r['name']=='wrap':continue
        mode=r['mode']
        key='m1' if mode==1 else 'm5_s20261223'
        # Use a measured dedicated one-step WC fence. A long session's
        # first step has not drained and cannot serve as that baseline.
        if r['n']==1:
            base,=[x for x in raw if x['name']==key and x['variant']==4 and x['t']==256]
            local,=[x for x in raw if x['name']==key and x['variant']==6 and x['t']==256]
            nonflush=local['total'];f=base['total']
            single='end4' if mode==1 else 'slow_end'
            equivalent(singles[single+'_wc',6],r)
            w=singles[single+'_wc',6]['cycles']
            need(singles[single+'_fifo',4]['cycles']==f,'one-step FIFO mismatch')
        else:
            w=refs[key,6]['cycles']
            f=refs[key,4]['cycles']
            nonflush=w-refs[key,6]['drain']
        yield dict(mode=mode,n=r['n'],shared=r['shared'],turn=r['turn'],batch=r['batch'],
             changes=r['changes'],simultaneous=r['simultaneous'],peak=r['peak_queue'],
             fifo=f,serial_wc=w,overlap=r['cycles'],residual=r['drain'],
             extra_vs_no_drain=r['cycles']-nonflush,saved_vs_fifo=percent(f,r['cycles']),
             saved_vs_serial=percent(w,r['cycles']),slowest=r['slowest'])

def coverage():
    for suite in ('demo','calibration','paired','policy','corners','qst','guard','scan',
                  'prefetch','budget','filter','peer','qos','mix','capacity','protect','chain','whole',
                  'window_batch','sequential','headroom','rate','rate_shared','readers','rate_mix',
                  'cadence','assembled','registered','short_gate','striped_window','striped_compare','handoff',
                  'refill','refill_shared','refill_mix','endpoint','release','checkpoints','feedback','ingress','pressure',
                  'balance','stability','payload','advisor','light','fallback','head_start','scale_probe','response',
                  'native_compute','runtime','early','heads','head_port','native_prefetch',
                  'native_depth','recheck','bound','quiet','strict','pages','row_batch','axi_batch','row_host','quant_flow',
                  'small_groups'):
        data=load_int(SAVED/suite/'steps.csv')
        need(all(d['final']==512*d['q'] and d['total']==d['read']+d['drain']+d['update'] for d in data),'counts')
        trials={(d['name'],d['variant'],d['group'],d['banks']) for d in data}
        # One session may use different owners after its first or sixteenth step.
        if suite in ('runtime','early','recheck','bound','quiet','strict'):trials={d['name']for d in data}
        yield dict(suite=suite,sessions=len(trials),steps=len(data),tm_words=sum(r['final'] for r in data),
                   qst=int('scales' in data[0]))

def check(verify=True):
    for key,rows,n in (('qst_comparison',real_conditions(),38),('joint',combined(),6),('jumps',gaps(),24),
                       ('scan_cost',scan_cost(),18),('coverage',coverage(),67)):
        records=list(rows)
        need(len(records)==n,key+' size '+str(len(records)))
        report(SAVED/(key+'.csv'),records,verify)
    print('PASS: matched QST runs, shared-bus and address-gap charges, coverage')
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write',action='store_true')
    check(not parser.parse_args().write)
