"""Out-of-context Vivado resource / timing measurements. No bitstreams."""
from common import *
from unit import CONFIGS
import argparse

def suites():
    window_files=['vcombine.sv','qst_guard.sv','lookahead.sv','flush_queue.sv','fifo4k.sv',
                  'v_transport.sv','window_issue.sv','scan_owner.sv','wc_window.sv']
    endpoint_files=window_files+['otpu_axi_rs.sv','tile_transpose.sv','tiled_reader.sv','v_endpoint.sv']
    quant_files=['otpu_pkg.sv','otpu_fp.sv','otpu_fpipe.sv','otpu_tech_ram.sv','otpu_tech_dsp.sv',
                 'otpu_axi_rs.sv','otpu_tmem.sv','otpu_quant.sv']
    return dict(wc=(['vcombine.sv'],[(f'g{g}b{b}','vcombine',f'GROUP={g} BANKS={b}') for g,b in CONFIGS]),
                striped=(['vcombine.sv'],[(f'striped{g}','vcombine',f'GROUP={g} BANKS=4') for g in (16,8,4)]),
                striped_layers=(['vcombine.sv'],[(f'striped_five{g}','vcombine',f'GROUP={g} BANKS=4') for g in (16,8,4)]),
                striped_split=(['vcombine.sv'],[(f'five_split{g}','vcombine',f'GROUP={g} BANKS=4') for g in (16,8,4)]),
                striped_paired=(['vcombine.sv'],[(f'five_pair{g}','vcombine',f'GROUP={g} BANKS=4') for g in (16,8,4)]),
                prefetch=(['lookahead.sv'],[('lookahead','lookahead','')]),
                budget=(['lookahead.sv'],[('budget','lookahead','BUDGET=1')]),
                filter=(['lookahead.sv'],[('filter','lookahead','BUDGET=2')]),
                qos=(['lookahead.sv'],[('shared_feedback','lookahead','BUDGET=3')]),
                rate=(['lookahead.sv'],[('rate','lookahead','BUDGET=4')]),
                rate_shared=(['lookahead.sv'],[('rate_shared','lookahead','BUDGET=4')]),
                refill=(['lookahead.sv'],[('refill','lookahead','BUDGET=5')]),
                refill_shared=(['lookahead.sv'],[('refill_shared','lookahead','BUDGET=5')]),
                layout=(['layout_tile.sv'],[('layout_tile','layout_tile','')]),
                advisor=(['layout_advisor.sv'],[('layout_advisor','layout_advisor','')]),
                response=(['response_advisor.sv'],[('response_advisor','response_advisor','')]),
                runtime=(endpoint_files+['response_advisor.sv','runtime_pair.sv'],
                         [('same_layout','runtime_pair','GROUP=16 WINDOW_ROUTE=4')]),
                early=(endpoint_files+['response_advisor.sv','runtime_pair.sv'],
                       [('one_step','runtime_pair','GROUP=16 WINDOW_ROUTE=4 SENSE=1')]),
                recheck=(endpoint_files+['step_choice.sv','runtime_pair.sv'],
                       [('step_choice','step_choice',''),('recheck','runtime_pair','GROUP=16 WINDOW_ROUTE=4')]),
                bound=(endpoint_files+['step_choice.sv','runtime_pair.sv'],
                       [('bound','runtime_pair','GROUP=16 WINDOW_ROUTE=5'),
                        ('fixed_wc','v_endpoint','MODE=6 GROUP=16 WINDOW_ROUTE=5')]),
                quiet=(endpoint_files+['step_choice.sv','runtime_pair.sv'],
                       [('quiet','runtime_pair','GROUP=16 WINDOW_ROUTE=5 SHORT_IDLE=1')]),
                strict=(endpoint_files+['step_choice.sv','runtime_pair.sv'],
                       [('strict','runtime_pair','GROUP=16 WINDOW_ROUTE=6 SHORT_IDLE=1')]),
                heads=(endpoint_files+['head_window.sv'],
                       [(f'host_v{v}','head_window',f'MODE={v} GROUP=16 WINDOW_ROUTE=4') for v in (4,6)]),
                head_port=(endpoint_files+['head_window.sv'],
                       [(f'port_v{v}','head_window',f'MODE={v} GROUP=16 WINDOW_ROUTE=4 REGISTER_ADDR=1') for v in (4,6)]),
                pages=(endpoint_files+['read_pages.sv','head_window.sv'],
                       [('split','read_pages','')]+[(f'pages_v{v}','head_window',
                           f'MODE={v} GROUP=16 WINDOW_ROUTE=4 REGISTER_ADDR=1 PAGES=1') for v in (4,6)]),
                recycle=(['native_reuse.sv'],[(f'reuse{n}','native_reuse',f'DEPTH={n}') for n in (8,32,64)]),
                compute=(['native_reuse.sv','native_forward.sv'],
                     [('align','native_forward','')]+[(f'demand{n}','native_reuse',f'DEPTH={n}') for n in (8,32)]),
                mx_data=(['otpu_tech_ram.sv','mx_data_ram.sv'],
                     [(f'data{n}','mx_data_ram',f'DEPTH={n}') for n in (16,32,64,1024)]),
                mx_capacity=(['otpu_tech_ram.sv','mx_data_ram.sv'],
                     [(f'data{n}','mx_data_ram',f'DEPTH={n}') for n in (128,256,512)]),
                quant_buffer=(quant_files,[(f'quant{q}','otpu_quant',
                    f'D=128 LANES=8 TLANES=8 GR=16 XD=32 SWW=4 PW=2 QSTB={q}') for q in (0,1)]),
                quant_link=(quant_files+['quant_link.sv'],
                    [(f'link{p}','quant_link',f'BUFFERED=1 PIPE={p}') for p in (0,1)]),
                axi_rows=(['otpu_axi_rs.sv','axi_rows.sv'],
                    [(f'axrow{v}','axi_rows',f'MODE={v}') for v in (4,6,2)]),
                qst_rows=(['qst_rows.sv'],[('qst_rows','qst_rows','')]),
                small_tiles=(['otpu_axi_rs.sv','axi_rows.sv','window_issue.sv','small_transpose.sv'],
                    [(f'store{g}','axi_rows',f'MODE=2 DIMS={g}')for g in (16,8,4)]+
                    [(f'read{g}','small_reader',f'DIMS={g} EXTRA_BURSTS=4')for g in (16,8,4)]),
                v_region=(['v_region.sv'],[(f'region{q}','v_region',f'SPLIT={q}') for q in (0,1)]),
                demand=(['native_reuse.sv'],
                     [(f'demand{n}','native_reuse',f'DEPTH={n}') for n in (64,128)]),
                chain=(['window_issue.sv'],[('window_issue','window_issue','')]),
                sequential=(['window_issue.sv'],[('sequential','window_issue','TILE=1 LINEAR=1')]),
                readers=(['tile_transpose.sv','window_issue.sv','tiled_reader.sv'],
                        [('dual','tiled_reader','ROLL=0 EARLY=1 LINEAR=0 EXTRA_BURSTS=0'),
                         ('reuse','tiled_reader','ROLL=1 EARLY=1 LINEAR=0 EXTRA_BURSTS=0'),
                         ('reuse4','tiled_reader','ROLL=1 EARLY=1 LINEAR=0 EXTRA_BURSTS=4'),
                         ('linear4','tiled_reader','ROLL=1 EARLY=1 LINEAR=1 EXTRA_BURSTS=4')]),
                whole_issue=(['window_issue.sv'],[('single_issue','window_issue','TILE=1'),
                            ('double_issue','window_issue','TILE=2')]),
                scan=(['flush_queue.sv'],[('flush_queue','flush_queue','')]),
                guard=(['qst_guard.sv'],[('qst_guard','qst_guard','')]),
                rate_stack=(['vcombine.sv','qst_guard.sv','lookahead.sv','flush_queue.sv','fifo4k.sv','v_transport.sv'],
                       [('recent16','v_transport','GROUP=16 ENABLE_SCAN=1 READ_POLICY=4'),
                        ('recent8','v_transport','GROUP=8 ENABLE_SCAN=1 READ_POLICY=4')]),
                owner=(['scan_owner.sv'],[('scan_owner','scan_owner','')]),
                striped_window=(window_files,[(f'packed{g}','wc_window',f'GROUP={g} REGISTER_ROUTE=2') for g in (16,8)]),
                striped_compare=(window_files,[(f'compare{g}','wc_window',f'GROUP={g} REGISTER_ROUTE=3') for g in (16,8)]),
                release=(endpoint_files,[(f'release{g}','v_endpoint',f'MODE=6 GROUP={g} WINDOW_ROUTE=4') for g in (16,8)]),
                feedback=(endpoint_files,[('window_feedback','v_endpoint','MODE=6 GROUP=16 WINDOW_ROUTE=4')]),
                light=(endpoint_files+['light_lookahead.sv'],[('window_light','v_endpoint','MODE=6 GROUP=16 WINDOW_ROUTE=4')]),
                ingress=(endpoint_files,[(f'entry{n}','v_endpoint',f'MODE=2 ROLL=1 INGRESS={n}') for n in (16,32,64)]),
                head_start=(endpoint_files,[(f'lead8_{n}','v_endpoint',f'MODE=2 ROLL=1 INGRESS={n} B_EXTRA=8')
                         for n in (0,32)]+[('dual8','v_endpoint','MODE=2 ROLL=0 B_EXTRA=8')]),
                endpoints=(endpoint_files,
                        [('ep_fifo','v_endpoint','MODE=4'),('ep_wc16','v_endpoint','MODE=6 GROUP=16'),
                         ('ep_wc8','v_endpoint','MODE=6 GROUP=8'),('ep_b4','v_endpoint','MODE=2 ROLL=1'),
                         ('ep_b8','v_endpoint','MODE=2 ROLL=0')]),
                short_window=(window_files,
                        [('short16','wc_window','GROUP=16 REGISTER_ROUTE=2'),
                         ('short8','wc_window','GROUP=8 REGISTER_ROUTE=2')]),
                routed_window=(window_files,
                        [('registered16','wc_window','GROUP=16 REGISTER_ROUTE=1'),
                         ('registered8','wc_window','GROUP=8 REGISTER_ROUTE=1')]),
                window=(window_files,
                        [('wc16','wc_window','GROUP=16'),('wc8','wc_window','GROUP=8'),
                         ('fifo_window','fifo_reader','')]),
                stack=(['vcombine.sv','qst_guard.sv','lookahead.sv','flush_queue.sv','fifo4k.sv','v_transport.sv'],
                       [('serial16','v_transport','GROUP=16 ENABLE_SCAN=0'),
                        ('batch16','v_transport','GROUP=16 ENABLE_SCAN=1'),
                        ('batch8','v_transport','GROUP=8 ENABLE_SCAN=1')]),
                tiles=(['tile_transpose.sv'],[('two','tile_transpose','ROLL=0 EARLY=0'),
                       ('two_early','tile_transpose','ROLL=0 EARLY=1'),('rolling','tile_transpose','ROLL=1 EARLY=1')]),
                layers=(['vcombine.sv'],[(f'five_g{g}b4','vcombine',f'GROUP={g} BANKS=4') for g in (4,8,16)]))

def check(path,name):
    log=read(path/'vivado.log')
    m=re.search(r'ROUTED (\S+) '+name+r' WNS=([-0-9.]+) WHS=([-0-9.]+)',log)
    need(m and not re.search('(?m)^ERROR:',log),'missing routed design '+name)
    util=read(path/(name+'_util.rpt'))
    route=read(path/(name+'_route.rpt'))
    timing=read(path/(name+'_timing.rpt'))
    need(re.search(r'nets with routing errors\.*\s*:\s*0\s*:',route),'routing errors')
    need('Design State : Routed' in util and '10.000' in timing,'design/clock')
    def get(key):
        v=re.search(r'\|\s*'+key+r'\s*\|\s*([.0-9]+)',util)
        need(v,'utilization '+key)
        return v.group(1)
    return dict(design=name,part=m[1],lut=get('(?:Slice|CLB) LUTs'),ff=get('(?:Slice|CLB) Registers'),
                bram=get('Block RAM Tile'),dsp=get('DSPs'),wns=m[2],whs=m[3])

def run_part(path,suite,files,configs):
    # Vivado may briefly keep a handle to .Xil/wt after the process exits.
    # Only ignore cleanup of the scratch copy. Parsing all saved reports
    # and the routed design log below is still mandatory.
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='wc_area_',ignore_cleanup_errors=True) as td:
        work=Path(td)
        for f in files+['route.tcl','stream.xdc']:
            src=LAB/'results/depth/k1/fifo4k.sv' if f=='fifo4k.sv' else HERE/f
            if f in ('otpu_axi_rs.sv','otpu_tech_ram.sv'):src=LAB/'rtl'/f
            if suite in ('quant_buffer','quant_link') and f.startswith('otpu_'):
                from qst import QUANT
                src=QUANT if f==QUANT.name else LAB/'rtl'/f
            shutil.copyfile(src,work/f)
        if 'v_transport.sv' in files:
            flags=chr(96)+'define WITH_SCAN_FLUSH\n'+chr(96)+'define WITH_STACK\n'
            (work/'vcombine.sv').write_text(flags+read(HERE/'vcombine.sv'),encoding='ascii')
        if suite in ('qos','rate_shared','refill_shared'):
            (work/'lookahead.sv').write_text(chr(96)+'define SHARING_HINT\n'+read(HERE/'lookahead.sv'),encoding='ascii')
        if suite in ('compute','demand'):
            (work/'native_reuse.sv').write_text(chr(96)+'define NATIVE_COMPUTE\n'+read(HERE/'native_reuse.sv'),encoding='ascii')
        if suite in ('layers','striped_layers','striped_split','striped_paired'):
            (work/'vcombine.sv').write_text(chr(96)+'define MULTI_CONTEXT\n'+read(HERE/'vcombine.sv'),encoding='ascii')
        if suite in ('striped_split','striped_paired'):
            (work/'vcombine.sv').write_text(chr(96)+'define SEGMENT_FIVE\n'+read(work/'vcombine.sv'),encoding='ascii')
        if suite=='striped_paired':
            (work/'vcombine.sv').write_text(chr(96)+'define PAIR_TAIL\n'+read(work/'vcombine.sv'),encoding='ascii')
        if suite in ('feedback','light'):
            for f in ('window_issue.sv','wc_window.sv','v_endpoint.sv','lookahead.sv','v_transport.sv'):
                flags=WINDOW_FLAGS+(chr(96)+'define LIGHT_WINDOW\n' if suite=='light' else '')
                (work/f).write_text(flags+read(work/f),encoding='ascii')
        packed=suite.startswith('striped') or suite in ('endpoints','release','feedback','light','ingress',
                  'head_start','runtime','early','recheck','bound','quiet','strict','heads','head_port','pages')
        if suite in ('recheck','bound','quiet','strict'):
            (work/'runtime_pair.sv').write_text(chr(96)+'define STEP_RECHECK\n'+read(HERE/'runtime_pair.sv'),encoding='ascii')
        if packed:
            (work/'vcombine.sv').write_text(chr(96)+'define BANK_XOR\n'+read(work/'vcombine.sv'),encoding='ascii')
        cfg='set sources {'+' '.join(files)+'}\nset configs {\n'
        if packed:cfg='# BANK_XOR enabled, four banks\n'+cfg
        if suite in ('recheck','bound','quiet','strict'):cfg='# STEP_RECHECK enabled\n'+cfg
        if suite in ('feedback','light'):cfg='# WINDOW_POLICY and SHARING_HINT enabled\n'+cfg
        if suite=='light':cfg='# LIGHT_WINDOW enabled\n'+cfg
        if suite in ('compute','demand'):cfg='# NATIVE_COMPUTE enabled, MXU grants gate reads\n'+cfg
        if suite in ('striped_split','striped_paired'):cfg='# SEGMENT_FIVE enabled\n'+cfg
        if suite=='striped_paired':cfg='# PAIR_TAIL enabled\n'+cfg
        for name,top,params in configs:
            cfg+=' {'+name+' '+top+' {'+params+'}}\n'
        (work/'settings.tcl').write_text(cfg+'}\n',encoding='ascii')
        # Keep Vivado scratch files separate from concurrent XSim workers.
        temp=work/'tmp'
        temp.mkdir()
        saved={k:os.getenv(k) for k in ('TMP','TEMP')}
        for k in saved:os.environ[k]=str(temp)
        try:
            invoke(work,'vivado','-mode batch -notrace -source route.tcl',work/'area.log',5400)
            log=read(work/'vivado.log')
            need(not re.search('(?m)^ERROR:',log) and log.count('ROUTED ')>=len(configs),log[-1800:])
        finally:
            for k,v in saved.items():
                if v is None:os.environ.pop(k,None)
                else:os.environ[k]=v
            for rpt in list(work.glob('*.rpt'))+[work/'vivado.log',work/'settings.tcl']:
                if rpt.exists(): shutil.copyfile(rpt,path/rpt.name)
            if (work/'area.log').is_file() and sys.exc_info()[0]:
                shutil.copyfile(work/'area.log',path/'diagnostic.log')

def run(path,suite,separate=False):
    files,configs=suites()[suite]
    if not separate:return run_part(path,suite,files,configs)
    # Each part gets a new Vivado process and an isolated temp directory.
    # Preserve both the per-design logs and their concatenation for check().
    history=[]
    for spec in configs:
        sub=path/'builds'/spec[0]
        sub.mkdir(parents=True)
        run_part(sub,suite,files,[spec])
        print(check(sub,spec[0]),flush=True)
        for rpt in sub.glob('*.rpt'):shutil.copyfile(rpt,path/rpt.name)
        history.append((sub/'vivado.log').read_bytes())
    (path/'vivado.log').write_bytes(b'\n'.join(history))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check'),default='check',nargs='?')
    p.add_argument('--suite',choices=suites(),default='wc')
    p.add_argument('--folder',type=Path)
    p.add_argument('--separate',action='store_true',help='launch a clean Vivado process per configuration')
    a=p.parse_args()
    path=a.folder or SAVED/('area_'+a.suite)
    if a.action=='run':
        tools()
        path=dest('area_'+a.suite)
        run(path,a.suite,a.separate)
    rows=[check(path,name) for name,top,params in suites()[a.suite][1]]
    report(path/'area.csv',rows,a.action=='check')
    print(csv_text(rows))
if __name__=='__main__': main()
