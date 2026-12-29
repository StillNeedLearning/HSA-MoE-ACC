"""Offline integrity, raw-log, arithmetic and accounting checks. No new builds."""
from common import LAB,HERE,SAVED,need,read,digest
from contextlib import redirect_stdout
from pathlib import Path
import sys,io,csv,argparse,subprocess,math

MANIFEST=SAVED/'evidence.sha256'
def paths_for_audit():
    from provenance import originals
    import heads,region
    records=[p for p in SAVED.rglob('*') if p.is_file() and p!=MANIFEST]
    sources=[p for p in HERE.iterdir() if p.is_file() and p.suffix in
             ('.py','.tcl','.sv','.svh','.hex','.xdc')]
    sources+=list((LAB/'rtl').glob('*.sv'))+list((LAB/'data').glob('*.hex'))
    sources+=[LAB/k for k in ('results/depth/k1/fifo4k.sv','run.py','depth.py','wavecheck.py','reference.py',
               'check_stream.cmd','open_combine_waves.cmd','run_combine_demo.cmd','run_native_demo.cmd')]
    sources.extend(originals())
    sources.extend(heads.UP/'opentpu'/name for name in heads.HOST+region.HOST)
    sources.extend([LAB/'sim/bench.sv',LAB/'rtl/LICENSE'])
    return sorted({p.relative_to(LAB.parents[2]).as_posix() for p in records+sources})

def inventory():
    return ''.join(digest(LAB.parents[2]/x)+'  '+x+'\n' for x in paths_for_audit())

def verify_manifest():
    files=read(MANIFEST).splitlines()
    seen=set()
    for row in files:
        expected,name=row.split('  ',1)
        p=LAB.parents[2]/name
        need(not Path(name).is_absolute() and '..' not in Path(name).parts and name not in seen,'bad manifest entry')
        need(p.is_file() and digest(p)==expected,'missing or modified: '+name)
        seen.add(name)
    need(len(seen)>100,'incomplete evidence list')
    # Check required anchors even when an editor has added unrelated files.
    for f in (SAVED/'rtl_sources.csv',SAVED/'coverage.csv',SAVED/'wave/combine.vcd',
              HERE/'check_stream.py',HERE/'v_endpoint.sv',HERE/'response_advisor.sv',
              HERE/'native_reuse.sv',HERE/'native_forward.sv',HERE/'native_compute.svh',
              HERE/'runtime_pair.sv',HERE/'early.py',SAVED/'early/changes.csv',SAVED/'runtime/short.csv',
              HERE/'read_pages.sv',HERE/'step_choice.sv',HERE/'page_memory.svh',
              SAVED/'native_depth/queues.csv',SAVED/'pages/splits.csv',SAVED/'pages/faults.csv',
              SAVED/'page_unit/coverage.csv',SAVED/'step_unit/cases.csv',SAVED/'recheck/pairs.csv',
              SAVED/'bound/match.csv',SAVED/'quiet/match.csv',SAVED/'strict/match.csv',
              SAVED/'area_strict/area.csv',SAVED/'area_pages/area.csv',LAB/'rtl/otpu_mxu.sv',
              HERE/'axi_rows.sv',HERE/'qst_rows.sv',HERE/'axi_batch.py',HERE/'row_batch.py',
              SAVED/'row_batch/methods.csv',SAVED/'row_batch/replay.csv',SAVED/'axi_batch/captures.csv',
              SAVED/'axi_batch/methods.csv',SAVED/'axi_batch/replay.csv',SAVED/'area_axi_rows/area.csv',
              SAVED/'area_qst_rows/area.csv',SAVED/'area_quant_buffer/area.csv',HERE/'v_region.sv',
              SAVED/'area_v_region/area.csv',SAVED/'region/probes.csv',SAVED/'region/observed.csv',
              HERE/'row_observer.sv',HERE/'row_link.svh',HERE/'quant_link.sv',SAVED/'area_quant_link/area.csv',
              SAVED/'row_host/loads.csv',SAVED/'row_host/peers.csv',SAVED/'row_host/replay.csv',
              SAVED/'quant_flow/path.csv',SAVED/'quant_flow/pairs.csv',SAVED/'quant_flow/replay.csv',
              HERE/'small_transpose.sv',HERE/'small_groups.py',HERE/'read_limit.py',
              SAVED/'area_small_tiles/area.csv',SAVED/'read_limit/ranges.csv',SAVED/'read_limit/bounds.csv',
              SAVED/'small_groups/pairs.csv',SAVED/'small_groups/captures.csv',SAVED/'small_groups/replay.csv'):
        need(f.relative_to(LAB.parents[2]).as_posix() in seen,'manifest missing '+f.name)
    print('PASS: hashes of',len(seen),'source, input and result files.',flush=True)

def group(title,action):
    captured=io.StringIO()
    try:
        with redirect_stdout(captured):action()
    except Exception:
        print(captured.getvalue()[-1600:])
        raise
    print('PASS:',title,flush=True)

def old():
    for args in (('run.py','check'),('depth.py',)):
        x=subprocess.run([sys.executable,'-B',*args],cwd=LAB,stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT,text=True,errors='replace')
        need(x.returncode==0,'old baseline mismatch: '+x.stdout[-1800:])

def check_area():
    import measure
    from common import report
    for suite,(_,configs) in measure.suites().items():
        d=SAVED/('area_'+suite)
        rows=[measure.check(d,n) for n,_,_ in configs]
        need(all(r['part']=='xc7a35tcpg236-1' and math.isfinite(float(r['wns'])) and
                 math.isfinite(float(r['whs'])) for r in rows),'invalid timing metadata')
        report(d/'area.csv',rows,True)
        if (d/'builds').is_dir():
            for r in rows:
                job=d/'builds'/r['design']
                need(measure.check(job,r['design'])==r,'separate process log mismatch')
                for src in job.glob('*.rpt'):
                    need(src.read_bytes()==(d/src.name).read_bytes(),'report changed after collection')

def check_all(quick):
    import vectors,unit,layers,session,qst,guard,layout,scan,prefetch,budget,transients,mix,tiles,chain,whole
    import analysis,selector,rounding,accounting,peer,capacity,qos,protect
    import window_batch,sequential,headroom,rate,readers,rate_mix
    import cadence,assembled,striped,handoff,port,refill,endpoint,checkpoints,feedback,ingress,pressure,ila
    import balance,stability,payload,layout_advisor,dma_lesson,light,fallback,head_start,scale_probe
    import native,recycle,response,watch_unit,provenance,native_compute,native_queues,runtime,early,heads
    import native_prefetch,native_depth,step_unit,recheck,bound,page_unit,pages,row_batch,axi_batch,region
    import row_host,quant_flow,read_limit,small_groups
    from common import report
    from wave import check as check_wave
    group('checked-out RTL and the exact XSim adaptations',provenance.check)
    group('original regression and FIFO depth comparison',old)
    group('upstream LD, ST, WAITW and real TMEM transfer waveforms',lambda:dma_lesson.check(SAVED/'dma_lesson'))
    group('native OpenTPU SW port, per-channel writes, V and scale images',lambda:native.check(SAVED/'native'))
    group('native write queues, gather expiry and masks',lambda:native_queues.check(SAVED/'native_queues'))
    group('64-byte reuse with in-order channel retirement and private forwarding',
          lambda:(recycle.check(SAVED/'recycle'),recycle.score(SAVED/'recycle')))
    group('native QST, ordered MXU reads, causal stale-byte failure and final TMEM',
          lambda:native_compute.check(SAVED/'native_compute'))
    group('native MXU issue versus release, FIFO occupancy and reference replay',
          lambda:(native_prefetch.check(SAVED/'native_prefetch'),native_prefetch.score(SAVED/'native_prefetch')))
    group('native MXU latency, read queue and simultaneous write reservation sweeps',
          lambda:native_depth.check(SAVED/'native_depth'))
    group('native grouped quantization, scale translation, tail flush and control replay',
          lambda:(row_batch.check(SAVED/'row_batch'),row_batch.score(SAVED/'row_batch')))
    group('128-bit grouped quantization, QSTB, readout and single-row replay',
          lambda:(axi_batch.check(SAVED/'axi_batch',regenerate=not quick),axi_batch.score(SAVED/'axi_batch')))
    group('upstream footprint aliases and extra physical V interlock',lambda:region.check(SAVED/'region'))
    group('host layout, external DMA and stale-word counterexample',
          lambda:(row_host.check(SAVED/'row_host'),row_host.score(SAVED/'row_host')))
    group('two-entry quantizer output slice, TMEM stalls and late negative responses',
          lambda:(quant_flow.check(SAVED/'quant_flow'),quant_flow.score(SAVED/'quant_flow')))
    group('legacy numerical reference',vectors.check)
    group('all WC configurations and failure injection',lambda:report(SAVED/'unit/sweep.csv',
          [unit.check(SAVED/'unit',g,b,513) for g,b in unit.CONFIGS],True))
    group('five independent layer slots and final fence',lambda:report(SAVED/'layers/layers.csv',
          [layers.check(SAVED/'layers',g) for g in (4,8,16)],True))
    for key in session.SUITES:group(key,lambda:session.check(SAVED/key,key,True))
    group('real QST with four heads and shared-idle failure',lambda:qst.check(SAVED/'qst',True))
    group('completion guard and refusal cases',lambda:guard.check(SAVED/'guard',True,False,True))
    group('VCD, AXI trace and negative checks',lambda:check_wave(SAVED/'wave'))
    group('hierarchical probe CSVs, radix and corrupt traces',lambda:ila.verify(SAVED/'probes'))
    group('ordered drain during the final read',lambda:scan.check(SAVED/'scan',True))
    group('lookahead',lambda:prefetch.check(SAVED/'prefetch',True,False))
    group('full-burst budget',lambda:budget.check(SAVED/'budget',SAVED/'prefetch',True))
    group('transient stalls',lambda:transients.check(SAVED/'filter',True,True))
    group('second reader and shared address credits',lambda:peer.check(SAVED/'peer',True))
    group('registered shared-port feedback and blind comparators',lambda:qos.check(SAVED/'qos',True,True))
    group('peak rate history on a private port',lambda:rate.check(SAVED/'rate',True,False))
    group('peak rate history on a shared port',lambda:rate.check(SAVED/'rate_shared',True,True))
    for key in ('refill','refill_shared','refill_mix'):
        group('early burst refill: '+key,lambda:refill.check(SAVED/key,key,True))
    group('joint write combining, read policy and guard',lambda:mix.check(SAVED/'mix',True))
    group('fixed and adaptive read policies with both drain modes',lambda:rate_mix.check(SAVED/'rate_mix',True))
    group('eight-position integrated configuration',lambda:capacity.check(SAVED/'capacity',True))
    group('early fence request, aborted tails and integrated replays',lambda:protect.check(SAVED/'protect',True))
    group('layout migration and failed publication',lambda:layout.check(SAVED/'layout',True))
    group('paired results and thresholds',lambda:analysis.derive(SAVED,True))
    group('held-out selector',lambda:selector.check(SAVED))
    group('overlap at MM boundaries',lambda:chain.check(SAVED/'chain',True))
    group('tile reuse and backpressure',lambda:report(SAVED/'tiles/tiles.csv',list(tiles.check(SAVED/'tiles')),True))
    group('B16 with whole commands',lambda:whole.check(SAVED/'whole',True))
    group('window-authorized prefetch and batch drain',lambda:window_batch.check(SAVED/'window_batch',True))
    group('contiguous 4 KiB groups, numerical order and migration',lambda:sequential.check(SAVED/'sequential',True,True))
    group('extra address headroom with unchanged transpose storage',lambda:headroom.check(SAVED/'headroom',True,True))
    group('combined rolling and dual tiled readers',lambda:readers.check(SAVED/'readers',True,True))
    group('required publication interval, wraps and movement charges',lambda:cadence.check(SAVED/'cadence',True))
    group('write bank conflicts, full sweeps and five interleaved slots',lambda:striped.check(SAVED/'striped'))
    group('separate storage for the fifth layer slot',lambda:layers.check_split(SAVED/'split_layers',True))
    group('two disjoint ports per fifth-layer RAM',lambda:layers.check_split(SAVED/'paired_layers',True,True))
    group('direct physical port, rebinding and cancellation at commit',lambda:port.check(SAVED/'port'))
    for title,route,banks in (('assembled',0,False),('registered',1,False),('short_gate',2,False),
                              ('striped_window',2,True),('striped_compare',3,True)):
        group('V window, physical addresses, data and failures: '+title,
              lambda:assembled.check(SAVED/title,True,route=route,interleaved=banks))
    group('continuous V snapshots and charged layout conversion',lambda:handoff.check(SAVED/'handoff'))
    group('five matched physical endpoints and injected faults',lambda:endpoint.check(SAVED/'endpoint',True))
    group('short release circuit versus both original endpoints',lambda:endpoint.check(SAVED/'release',release=True))
    group('direct AXI, QST and MXU with handoff checkpoints',lambda:checkpoints.check(SAVED/'checkpoints'))
    group('window-wide prefetch, shared read credits and scan writes',lambda:feedback.check(SAVED/'feedback'))
    group('small extra input queues versus rolling and dual buffers',lambda:ingress.check(SAVED/'ingress'))
    group('matched six-channel pause distributions and AXI samples',lambda:pressure.check(SAVED/'pressure'))
    group('zero to four extra bursts versus adaptive prefetch',lambda:balance.check(SAVED/'balance'))
    group('two-level feedback, held-out clients and the fixed controls',lambda:light.check(SAVED/'light'))
    group('independent random seeds and complete shared stimulus',
          lambda:stability.check(SAVED/'stability',regenerate=not quick))
    group('conditional V read floors with fixed timing origins',lambda:read_limit.check(SAVED/'read_limit'))
    group('narrow paired storage, all physical fragments and 16-dimension replay',
          lambda:(small_groups.check(SAVED/'small_groups',regenerate=not quick),small_groups.score(SAVED/'small_groups')))
    group('read, write and core payloads at the physical interface',lambda:payload.check(SAVED/'payload'))
    group('matched four-head runtime placement, surrounding K guards, masks and responses',
          lambda:heads.check(SAVED/'heads'))
    group('host packing with re-used physical address registers, cycle-for-cycle comparison',
          lambda:(heads.check(SAVED/'head_port',registered=True),heads.score(SAVED/'head_port')))
    group('128-byte allocation, physical end markers, stalled channel and fault injection',
          lambda:page_unit.check(SAVED/'page_unit'))
    group('4-KiB page split, physical reads, ordered host payloads and charged AR holds',
          lambda:pages.check(SAVED/'pages'))
    group('layout advice with measured histories and charged continuations',
          lambda:layout_advisor.check(SAVED/'advisor'))
    group('no-copy FIFO comparison and full costs including observation',lambda:fallback.check(SAVED/'fallback'))
    group('write acknowledgement probes and retrospective three-way cost comparison',
          lambda:(scale_probe.check(SAVED/'scale_probe'),scale_probe.score(SAVED/'scale_probe')))
    group('in-line response observer, unseen delays, forced-publication controls',
          lambda:(response.check(SAVED/'response',regenerate=not quick),response.score(SAVED/'response')))
    group('registered ownership choice, live QST change, vetoes and matched controls',
          lambda:(runtime.check(SAVED/'runtime',regenerate=not quick),runtime.score(SAVED/'runtime')))
    group('one-step choice, shifted response delay and matching static controls',
          lambda:(early.check(SAVED/'early',regenerate=not quick),early.score(SAVED/'early')))
    group('permission, split handshake and timing boundary cases for the observer',
          lambda:watch_unit.check(SAVED/'watch_unit'))
    group('per-head scale detection, missed samples, permission and timing boundaries',
          lambda:step_unit.check(SAVED/'step_unit'))
    group('bidirectional owner changes and replay of first-step and static controls',
          lambda:recheck.check(SAVED/'recheck',regenerate=not quick))
    for key in ('bound','quiet','strict'):
        group('registered base, ownership, public release and failed transactions: '+key,
              lambda:(bound.check(SAVED/key,regenerate=not quick),bound.score(SAVED/key)))
    group('read lead versus transpose capacity and clustered stalls',lambda:head_start.check(SAVED/'head_start'))
    group('FP32 reference '+('at ten boundaries' if quick else 'at all 513 positions'),
          lambda:rounding.check(SAVED/'rounding',True,not quick))
    group('post-route reports on the substitute part',check_area)
    group('combined results, paired baselines, migration costs and coverage',accounting.check)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--quick',action='store_true',help='Recompute ten FP32 boundary positions. All CSV and log checks remain active.')
    p.add_argument('--record',action='store_true',help='Create the initial manifest only after a full validation.')
    a=p.parse_args()
    if a.record:
        need(not MANIFEST.exists() and not a.quick,'refusing to replace a manifest or record a partial check')
    else:verify_manifest()
    check_all(a.quick)
    if a.record:
        MANIFEST.write_text(inventory(),encoding='utf-8',newline='\n')
        verify_manifest()
    print('ALL STREAM CHECKS PASSED (offline evidence, no board).')
