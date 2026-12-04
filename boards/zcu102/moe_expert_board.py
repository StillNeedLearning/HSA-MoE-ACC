"""Step 8.4c: synthetic FP4 SwiGLU, four DDR slots, original ISA reference.

PC --prepare / --stage DIR / --client DIR / --collect DIR; board sudo --serve DIR.
No Vivado invocation, no model download, no credentials, no upstream mutations.
"""
import argparse
import array
import copy
from dataclasses import asdict
from datetime import datetime, timezone
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import socket
import statistics
import struct
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
BASE = Path('D:/workspace/moe_lab/output/zcu102-moe-expert-board')
ACCEPTED = Path('D:/workspace/moe_lab/output/zcu102-memory-optimization/board-20261127T015416089599Z')
BIT_SHA = 'f44570164ff55e0d4e7748fab68cae4ddd5f68b8306211581f4b90730e897a22'
POOL, STRIDE, SLOTS = 0x02000000, 1712128, 4
MB, SOURCE, INPUT, PROG, OUT = 0x01000000, 0x01001000, 0x01002000, 0x02800000, 0x03000000
H, F, PORT = 2048, 512, 18586
ARM, COMMIT, END = 0x40244f04, 0x40244f05, 0x4f06
SEQ = (0, 1, 2, 3, 0, 4, 0, 1, 1)
NAMES = ('boards/zcu102/linux_transport.c', 'boards/zcu102/moe_expert_board.py', 'docs/zcu102-moe-expert-board.md')
SSH, BOARD, PC = 'ubuntu@192.168.2.99', '192.168.2.99', '192.168.2.10'


def need(ok, message):
    if not ok: raise RuntimeError(message)


def stamp(): return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def digest(b): return hashlib.sha256(b).hexdigest()
def save(p, obj): Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def helper(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def command(args, cwd=None):
    p = subprocess.run(list(map(str, args)), cwd=cwd, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=600)
    need(p.returncode == 0, f'{args[0]} exit={p.returncode}\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}')
    return p.stdout+p.stderr


def ssh(cmd): return command(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', SSH, cmd])
def scp(src, dst): return command(['scp', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', src, dst])


def layout():
    regions = [(MB, MB+256, 'mailbox'), (SOURCE, SOURCE+64, 'request'),
               (INPUT, INPUT+H*4, 'input'), (POOL, POOL+SLOTS*STRIDE, 'pool'),
               (PROG, PROG+4096*32, 'program'), (OUT-64, OUT+H*4+64, 'output+guards')]
    for i, (a, b, name) in enumerate(regions):
        need(0 <= a < b <= 1 << 30 and a % 64 == 0, 'Invalid region '+name)
        for c, d, other in regions[i+1:]: need(b <= c or d <= a, 'Overlap '+name+'/'+other)
    return [{'start':a, 'end_exclusive':b, 'name':n} for a,b,n in regions]


def schedule():
    cache = {}; ages = {}; rows = []
    for i, expert in enumerate(SEQ):
        hit = expert in cache; evicted = None
        if not hit:
            if len(cache) == SLOTS:
                evicted = min(cache, key=lambda x: ages[x]); slot = cache.pop(evicted)
            else: slot = min(set(range(SLOTS))-set(cache.values()))
            cache[expert] = slot
        slot = cache[expert]; ages[expert] = i
        rows.append({'request':i+1, 'expert':expert, 'slot':slot, 'hit':hit, 'evicted':evicted,
                     'generation':i+1, 'flag':MB+128, 'layer':0, 'interval':1000})
    need(sum(r['hit'] for r in rows) == 3 and sum(r['evicted'] is not None for r in rows) == 2, 'LRU regression')
    return rows


def words(m, c): return [0x4d4f4531, m['session'], 3, c['request'], 0, c['expert'], c['slot'], c['generation'], STRIDE, 1]


def compile_case(cfg, fmt, m, c):
    from opentpu import language as ol, isa as I
    from opentpu.compiler import current, Tensor
    from opentpu.kernels.mlp import swiglu_down
    @ol.jit
    def expert():
        b = current()
        # The compiler owns all subsequent scheduling; prefix uses otherwise free TMEM.
        b.emit(I.ld(SOURCE, 60000, 16)); b.emit(I.st(MB, 60000, 16))
        b.emit(I.waitw(c['flag'], 60016, c['generation'], I.C_EQ, interval=1000, timeout=1 << 31))
        b.emit(I.st(MB+64, 60016, 1))
        w = fmt.descs(POOL+c['slot']*STRIDE)
        x = ol.quantize(ol.load(Tensor(INPUT, (1,H), (H,1))))
        y = swiglu_down(x, w.wg, w.wu, w.wd)
        ol.store(Tensor(OUT, (1,H), (H,1)), y)
    p = expert.trace(cfg, 0, {}).finish()
    need(len(p) <= cfg.IMEM_WORDS//8, 'Program exceeds IMEM')
    return p


def prepare():
    os.chdir(ROOT); os.environ['PYTHONDONTWRITEBYTECODE']='1'
    sys.path.insert(0, str(ROOT/'third_party/opentpu'))
    import numpy as np
    from opentpu import target, isa as I
    from opentpu.llm.moe import ExpertFormat
    from opentpu.isasim import Machine
    audit = helper('audit', ROOT/'rtl/vivado2018_adapter.py'); before = audit.manifest()
    out = BASE/stamp(); out.mkdir(parents=True); payload=out/'payload'; payload.mkdir(); data=out/'data'; data.mkdir()
    print('OUTPUT '+str(out), flush=True)
    # Exercise the reused streaming path with partial TCP reads and corrupted data.
    import io
    E=helper('local_stream',ROOT/'boards/zcu102/expert_stream.py');E.SIZE=STRIDE
    O=helper('local_pipeline',ROOT/'boards/zcu102/expert_stream_opt.py');O.SIZE=STRIDE
    body=(bytes(range(256))*((STRIDE+255)//256))[:STRIDE]; tests=[]
    class Peer:
        def __init__(self,b):self.b=io.BytesIO(b)
        def recv_into(self,v):return self.b.readinto(v[:min(10007,len(v))])
    for bad in (False,True):
        received=bytearray()
        def writer(b,at):
            need(at==len(received),'Nonsequential chunk');received.extend(b)
        actual=(bytes([body[0]^1])+body[1:]) if bad else body
        rr=O.receive_payload(Peer(actual),{'sha256':digest(body)},'pipeline_sha',writer,E.recv_exact,time.perf_counter_ns)
        need(rr['valid']==(not bad) and received==actual,'Pipeline integrity regression')
        tests.append({'bad_payload':bad,'valid':rr['valid'],'bytes_staged':len(received),'passed':True})
    need(struct.calcsize('<9I')==36 and ((ARM>>16)&0x3fff)==36,'Stream ABI size')
    save(out/'software-tests.json',{'passed':True,'evidence':'software-not-board','streaming':tests,'layout':layout(),'LRU':schedule()})
    cfg = target.config('configs/zcu102-qwen3-d128.toml'); need(target.arch_hash(cfg)==3374276054, 'Architecture drift')
    fmt = ExpertFormat(H,F,cfg.D,'fp4',grp=cfg.WG)
    need(fmt.nbytes <= STRIDE, 'Packed expert does not fit slot')
    m = {'session':secrets.randbelow(0x7ffffffe)+1, 'seed':8403, 'cfg':asdict(cfg),
         'slot_bytes':STRIDE, 'packed_bytes':fmt.nbytes, 'weight_group':cfg.WG, 'layout':layout(),
         'bit_sha256':BIT_SHA, 'cases':schedule(), 'source_sha256':{n:sha(ROOT/n) for n in NAMES},
         'upstream_sha256':before, 'test_kind':'synthetic deterministic weights; real FP4 SwiGLU, H2048 F512 M1; not 35B inference'}
    rng = np.random.default_rng(m['seed']); experts=[]
    # Integers times powers of two avoid random-normal/libm differences across hosts.
    for e in range(5):
        wg = rng.integers(-256,256,(F,H),dtype=np.int16).astype(np.float32)*np.float32(2**-13)
        wu = rng.integers(-256,256,(F,H),dtype=np.int16).astype(np.float32)*np.float32(2**-13)
        wd = rng.integers(-256,256,(H,F),dtype=np.int16).astype(np.float32)*np.float32(2**-12)
        body=fmt.pack(wg,wu,wd).tobytes()+bytes(STRIDE-fmt.nbytes)
        experts.append(body); (data/f'expert-{e}.bin').write_bytes(body)
    x=rng.integers(-128,128,H,dtype=np.int16).astype('<f4')*np.float32(2**-7)
    (payload/'input.bin').write_bytes(x.tobytes())
    m['pool_sha256']=digest(b''.join(experts)); image=np.zeros(OUT+H*4+4096,np.uint8)
    image[INPUT:INPUT+H*4]=x.view(np.uint8)
    goldens={}; isa=[]
    for c in m['cases']:
        body=experts[c['expert']];c.update(sha256=digest(body),program=f'program-{c["request"]}.bin',golden=f'golden-{c["request"]}.bin')
        image[MB:MB+256]=0; image[SOURCE:SOURCE+64]=np.frombuffer(struct.pack('<10I',*words(m,c))+bytes(24),np.uint8)
        image[OUT-64:OUT+H*4+64]=0xa5
        if c['hit']: image[c['flag']:c['flag']+4]=np.frombuffer(struct.pack('<I',c['generation']),np.uint8)
        p=compile_case(cfg,fmt,m,c); mc=Machine(cfg,[p],[image]); calls=[]
        need(sum(ins.op==I.MM for ins in p)==6,'Expected gate/up/down MMs in two chunks')
        (payload/f'program-{c["request"]}.isa.txt').write_text(I.disassemble(p),encoding='utf-8')
        def host(machine):
            d=machine.slices[0].dram
            need(d[MB:MB+40].tobytes()==struct.pack('<10I',*words(m,c)), 'ISA mailbox mismatch')
            d[POOL+c['slot']*STRIDE:POOL+(c['slot']+1)*STRIDE]=np.frombuffer(body,np.uint8)
            d[c['flag']:c['flag']+4]=np.frombuffer(struct.pack('<I',c['generation']),np.uint8); calls.append(1)
        mc.host=host; mc.run(max_steps=100000)
        image=mc.slices[0].dram; result=image[OUT:OUT+H*4].tobytes()
        need(len(calls)==(0 if c['hit'] else 1), 'ISA hit/miss host-hook count')
        need(np.isfinite(np.frombuffer(result,np.float32)).all() and any(result), 'Invalid/zero expert output')
        need(image[OUT-64:OUT].tobytes()==b'\xa5'*64 and image[OUT+H*4:OUT+H*4+64].tobytes()==b'\xa5'*64, 'ISA output bounds')
        if c['expert'] in goldens: need(result==goldens[c['expert']], 'Resident/refilled expert mismatch')
        goldens[c['expert']]=result; c['golden_sha256']=digest(result);c['instructions']=len(p);c['isa_icount']=mc.slices[0].icount
        (payload/c['program']).write_bytes(I.assemble(p).astype('<u4').tobytes());(payload/c['golden']).write_bytes(result)
        isa.append({'request':c['request'],'hit':c['hit'],'slot':c['slot'],'host_hooks':len(calls),'output_sha256':digest(result),'icount':c['isa_icount']})
        print('ISA '+json.dumps(isa[-1]),flush=True)
    need(audit.manifest()==before, 'Upstream changed')
    save(out/'isa-report.json',{'passed':True,'evidence':'isa','cases':isa,'bytes_compared':len(isa)*H*4,'layout':m['layout'],'upstream_unchanged':True})
    # Helpers are copied unchanged outside the repository; no extra repo files.
    for src in ('expert_stream.py','expert_stream_opt.py','linux_selftest.py','linux_transport.c'):
        shutil.copyfile(ROOT/'boards/zcu102'/src,payload/src)
    shutil.copyfile(Path(__file__),payload/Path(__file__).name)
    shutil.copyfile(ROOT/'tools/observability_report.py',payload/'observability_report.py')
    old=json.loads((ACCEPTED/'sealed.json').read_text())
    for name in ('zcu102_d128.bit','zcu102_d128.bit.bin'):
        source=ACCEPTED/name
        if not source.exists():source=ACCEPTED/'payload'/name
        if not source.exists() and name.endswith('.bin'):source=BASE/'accepted-zcu102_d128.bit.bin'
        expected=BIT_SHA if name.endswith('.bit') else old['sealed_files'][name]
        need(sha(source)==expected,'Accepted bit asset drift: '+name);shutil.copyfile(source,payload/name)
    (payload/'Makefile').write_text('obj-m += linux_transport.o\nall:\n\t$(MAKE) -C /lib/modules/$(shell uname -r)/build M=$(CURDIR) modules\n',encoding='ascii')
    m['files']={p.name:sha(p) for p in payload.iterdir() if p.is_file()};save(payload/'manifest.json',m)
    print(json.dumps({'passed':True,'prepared':str(out),'packed_bytes':fmt.nbytes}),flush=True);return 0


def check(folder):
    m=json.loads((folder/'manifest.json').read_text())
    for n,h in m['files'].items():need(Path(n).name==n and sha(folder/n)==h,'Asset drift '+n)
    layout();return m


def stage(out):
    p=out/'payload';m=check(p)
    boot=ssh('cat /proc/sys/kernel/random/boot_id').strip();m['expected_boot_id']=boot
    save(p/'manifest.json',m)
    with tarfile.open(out/'payload.tar','w') as t:
        for f in p.iterdir():t.add(f,arcname=f.name)
    remote='/home/ubuntu/opentpu-moe-expert/'+out.name
    ssh('mkdir -p '+remote);scp(out/'payload.tar',SSH+':'+remote+'/payload.tar')
    log=ssh('cd '+remote+' && tar xf payload.tar && python3 -B moe_expert_board.py --check . && make && modinfo -F srcversion linux_transport.ko && sha256sum linux_transport.ko')
    (out/'module-build.log').write_text(log,encoding='utf-8')
    module_sha=ssh('sha256sum '+remote+'/linux_transport.ko').split()[0]
    srcversion=ssh('modinfo -F srcversion '+remote+'/linux_transport.ko').strip()
    sealed={'remote':remote,'module_sha256':module_sha,'module_srcversion':srcversion,'boot_id':boot,'manifest_sha256':sha(p/'manifest.json')}
    save(out/'sealed.json',sealed);save(out/'module.json',sealed);scp(out/'module.json',SSH+':'+remote+'/module.json')
    print(json.dumps({'passed':True,'remote':remote,'boot_id':boot,'module_sha256':module_sha}),flush=True);return 0


def stream_ioctl(t, cmd, m, c, slot=None):
    if cmd == END:return t.fcntl.ioctl(t.fd, cmd)
    a=array.array('I',[m['session'],3,c['request'],0,c['expert'],c['generation'],STRIDE,c['flag'],c['slot'] if slot is None else slot])
    return t.fcntl.ioctl(t.fd,cmd,a,True)


def net_id(m,c,bad=False):
    return {'session':m['session'],'request':c['request'],'expert':c['expert'],'slot':c['slot'],
            'generation':c['generation'],'bytes':STRIDE,'sha256':c['sha256'],'bad':bad}


def start(t,E,folder,m,c,boot,negative=False):
    E.stop(t)
    E.write(t,struct.pack('<10I',*words(m,c))+bytes(24),SOURCE)
    E.write(t,bytes(256),MB);E.write(t,(folder/'input.bin').read_bytes(),INPUT)
    E.write(t,b'\xa5'*(H*4+128),OUT-64)
    code=(folder/c['program']).read_bytes();E.write(t,code,PROG)
    t.write(16,PROG);t.write(20,len(code)//32);t.write(8,2);E.wait(t,4,0,drained=True)
    if c['hit']:E.write(t,struct.pack('<I',c['generation']),c['flag'])
    else:
        if negative:
            for slot in (SLOTS,0xffffffff):
                E.expect_errno(lambda:stream_ioctl(t,ARM,m,c,slot),errno.EINVAL)
        stream_ioctl(t,ARM,m,c)
    t.write(8,4);before=t.snap(boot);origin=time.monotonic_ns();t.write(8,1)
    if not c['hit']:
        limit=time.monotonic()+3
        while E.read(t,40,MB)!=struct.pack('<10I',*words(m,c)):
            need(time.monotonic()<limit,'Mailbox post timeout');time.sleep(.0001)
        need(not t.reg(12)&1 and E.read(t,4,c['flag'])==bytes(4),'WAITW not blocked')
    return before,origin


def refill(t,E,O,conn,m,c,bad=False):
    identity=net_id(m,c,bad);origin=time.monotonic_ns();E.frame(conn,dict(identity,type='REQUEST'))
    h=E.header(conn);need(E.matches(h,dict(identity,type='SLOT')),'Wrong payload header')
    # Only the byte count changes from 8.4b; same sequential SHA/64KiB implementation.
    result=O.receive_payload(conn,c,'pipeline_sha',
        lambda b,at:E.write(t,b,POOL+c['slot']*STRIDE+at),E.recv_exact)
    trailer=E.header(conn);need(trailer.get('type')=='SENT' and trailer.get('request')==c['request'],'Missing PC trailer')
    checked=time.monotonic_ns();commit_called=False
    if result['valid']:
        need(not bad,'Corrupt payload unexpectedly valid')
        a=time.monotonic_ns();stream_ioctl(t,COMMIT,m,c);b=time.monotonic_ns();commit_called=True
        deadline=time.monotonic()+3
        while E.read(t,4,MB+64)!=struct.pack('<I',c['generation']):
            need(time.monotonic()<deadline,'WAITW wake acknowledgement timeout');time.sleep(.0001)
        ack=time.monotonic_ns()
        result.update(commit_ms=(b-a)/1e6,wake_ack_upper_ms=(ack-b)/1e6,refill_ms=(b-origin)/1e6)
    else:
        need(bad and E.read(t,4,c['flag'])==bytes(4) and not t.reg(12)&1,'Bad data published or WAITW released')
        result.update(commit_ms=0.,wake_ack_upper_ms=0.,refill_ms=(checked-origin)/1e6)
    result.update(commit_called=commit_called,pc_response_ms=trailer['response_ms'],pc_sendall_ms=trailer['sendall_ms'])
    E.frame(conn,{'type':'ACK','request':c['request'],'accepted':result['valid']})
    return result


def report_doc(m,rows,hardware,reservation):
    condition={'target':'ZCU102','implementation_id':'four-slot-fp4-swiglu-WG1',
        'quantization':'fp4','cache_state':'cold',
        'model':{'id':'synthetic-expert-swiglu-H2048-F512','revision':'seed-8403-original-opentpu','weights_sha256':m['pool_sha256']},
        'workload':{'prompt':'synthetic expert access 0,1,2,3,0,4,0,1,1; no tokenizer/LLM generation',
            'prompt_token_ids':[0],'max_new_tokens':1,'sampling':'greedy','batch_size':1,'context_capacity':2,'prefill_chunk':1},
        'architecture':{'hash':3374276054,'D':128,'S':1,'WG':1,'PAIR':True,'H':H,'F':F,'slots':SLOTS},
        'environment':hardware['environment'],'clock_khz':hardware['clock_hz']/1000,
        'transport':{'device':'/dev/otpu_linux','profile':'four-slot-LRU-pipeline_sha','interval_cycles':1000,'chunk_bytes':65536,'slot_bytes':STRIDE}}
    samples=[]
    for r in rows:
        run=dict(r['pl_run'],run_id=str(r['request']),phase='prefill',phase_semantics='one expert MLP, not LLM prefill')
        transfers=[]
        if not r['hit']:
            x=r['refill'];transfers=[{'path':'pc_ps','direction':'write','bytes':STRIDE,'elapsed_ms':x['refill_ms']},
                {'path':'ps_pl','direction':'write','bytes':STRIDE,'elapsed_ms':x['timing']['ddr_write_ms']+x['commit_ms']}]
        samples.append({'request_id':str(r['request']),'session_id':str(m['session']),'status':'ok','warmup':False,'output_tokens':0,
            'timing':{'ttft_ms':None,'prefill_host_ms':None,'decode_step_ms':None,'inter_token_ms':None},'pl_runs':[run],
            'experts':{'lookups':1,'hits':int(r['hit']),'misses':int(not r['hit']),'refill_bytes':0 if r['hit'] else STRIDE,
                'wait_ms':0 if r['hit'] else r['refill']['refill_ms']},'transfers':transfers})
    return {'schema_version':'observability-v1','evidence':'board','passed':True,'condition':condition,'samples':samples,
        'records':rows,'hardware':hardware,'reservation':reservation,
        'provenance':{'source_sha256':m['source_sha256'],'bitstream_sha256':BIT_SHA,
            'pool_sha256':m['pool_sha256'],'schema_compatibility':'v1 phase/token placeholders only: no real LLM tokens generated; output_tokens=0',
            'timing_semantics':'PS monotonic for device orchestration; PC perf_counter durations separate; refill includes request/receive/hash/DDR/commit, not wake poll upper bound'}}


def serve(folder):
    need(os.geteuid()==0,'Run with sudo on board');need(not list(folder.glob('run-*')),'Use fresh staging directory, preserve all old evidence')
    m=check(folder);seal=json.loads((folder/'module.json').read_text());need(sha(folder/'linux_transport.ko')==seal['module_sha256'],'Module drift')
    need(sha(folder/'manifest.json')==seal['manifest_sha256'],'Sealed manifest drift')
    E=helper('stream_base',folder/'expert_stream.py');O=helper('pipeline',folder/'expert_stream_opt.py');L=helper('linux_base',folder/'linux_selftest.py')
    E.SIZE=STRIDE;O.SIZE=STRIDE
    out=folder/('run-'+stamp());out.mkdir();r={'passed':False,'evidence':'board','records':[],'negative_checks':[]};t=None
    try:
        reserved=L.reservation();boot=reserved['boot_id'];need(boot==m['expected_boot_id']==seal['boot_id'],'Boot changed since staging')
        need(not Path('/sys/module/linux_transport').exists() and not Path('/dev/otpu_linux').exists(), 'Expected cold boot with no driver; refusing unknown replacement')
        binary=folder/'zcu102_d128.bit.bin';fw_name='opentpu-c4-'+sha(binary)[:16]+'.bin';fw=Path('/lib/firmware')/fw_name
        if fw.exists():need(sha(fw)==sha(binary),'Firmware collision')
        else:shutil.copyfile(binary,fw)
        manager=Path('/sys/class/fpga_manager/fpga0');(manager/'flags').write_text('0');(manager/'firmware').write_text(fw_name)
        need((manager/'state').read_text().strip()=='operating','FPGA manager failed')
        command(['insmod',folder/'linux_transport.ko','optimized=1','streaming=1','clock_hz=100000000'])
        need(Path('/dev/otpu_linux').exists(),'Driver probe failed')
        need(Path('/sys/module/linux_transport/srcversion').read_text().strip()==seal['module_srcversion'],'Wrong loaded module')
        t=L.Transport();hardware={'id':t.reg(0),'build_id':t.reg(72),'cfg_hash':t.reg(156),'caps':t.reg(64),'clock_hz':t.meta(1),
            'hp_widths':[t.meta(k) for k in (2,3,5,6)],'slots':t.meta(10),'stream_abi':t.meta(11),
            'bitstream_sha256':BIT_SHA,'firmware_sha256':sha(binary),'module_sha256':seal['module_sha256'],'module_srcversion':seal['module_srcversion'],
            'environment':{'kernel':platform.release(),'python':platform.python_version(),'Linux_boot_id':boot},
            'PS_clock':O.clock_info('monotonic')}
        need(hardware['id']==0x4f545055 and hardware['build_id']==0xb183d201 and hardware['cfg_hash']==3374276054 and
             hardware['caps']==0xe7060a73 and hardware['clock_hz']==99990000 and hardware['hp_widths']==[0]*4 and
             hardware['slots']==SLOTS and hardware['stream_abi']==2 and t.meta(8)==t.meta(9)==1,'Hardware/AFI/ABI mismatch')
        r.update(hardware=hardware,reservation=reserved);E.stop(t)
        # Guard the whole pool, and never reinitialize slots during the sequence.
        E.write(t,b'\x3c'*64,POOL-64);E.write(t,b'\xc3'*64,POOL+SLOTS*STRIDE)
        with socket.socket() as server:
            server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);server.bind((BOARD,PORT));server.listen(1);server.settimeout(900)
            save(folder/'ready.json',{'ready':True,'run':out.name,'session':m['session'],'port':PORT});print('READY '+str(out),flush=True)
            conn,peer=server.accept();need(peer[0]==PC,'Unexpected peer')
            with conn:
                conn.settimeout(15);conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                c=m['cases'][0];before,origin=start(t,E,folder,m,c,boot,negative=True)
                checks=[('outside_pool',lambda:E.write(t,b'abcd',PROG),errno.EPERM),
                    ('other_slot',lambda:E.write(t,b'abcd',POOL+STRIDE),errno.EPERM),
                    ('nonsequential',lambda:E.write(t,b'abcd',POOL+4),errno.EPERM),
                    ('flag_bypass',lambda:E.write(t,b'abcd',c['flag']),errno.EPERM),
                    ('early_commit',lambda:stream_ioctl(t,COMMIT,m,c),errno.ENODATA),
                    ('slot_commit_mismatch',lambda:stream_ioctl(t,COMMIT,m,c,1),errno.ESTALE)]
                for name,fn,code in checks:E.expect_errno(fn,code);r['negative_checks'].append({'name':name,'passed':True})
                bad=refill(t,E,O,conn,m,c,bad=True);need(not bad['valid'] and not bad['commit_called'],'Bad payload committed')
                r['negative_checks'] += [{'name':'slot_index_4_and_uint32_max','passed':True},
                    {'name':'bad_payload_unpublished_waitw_still_blocked','passed':True,'commit_called':False,'details':bad}]
                E.stop(t)
                cache={};ages={}
                for c in m['cases']:
                    need((c['expert'] in cache)==c['hit'],'LRU hit disagreement')
                    if c['hit']:need(cache[c['expert']]==c['slot'],'LRU stale slot')
                    else:
                        if len(cache)==SLOTS:
                            victim=min(cache,key=lambda e:ages[e]);need(victim==c['evicted'] and cache[victim]==c['slot'],'LRU victim mismatch');del cache[victim]
                        need(c['slot'] not in cache.values(),'Replacing a still-valid slot')
                    before,origin=start(t,E,folder,m,c,boot)
                    rr=None if c['hit'] else refill(t,E,O,conn,m,c)
                    run=E.complete(t,before,boot);host_ms=(time.monotonic_ns()-origin)/1e6
                    actual=E.read(t,H*4,OUT);need(actual==(folder/c['golden']).read_bytes() and digest(actual)==c['golden_sha256'],'MLP bitwise mismatch')
                    need(E.read(t,64,OUT-64)==b'\xa5'*64 and E.read(t,64,OUT+H*4)==b'\xa5'*64,'Output guard corrupted')
                    need(E.read(t,64,POOL-64)==b'\x3c'*64 and E.read(t,64,POOL+SLOTS*STRIDE)==b'\xc3'*64,'Pool guard corrupted')
                    counters={k:run['counters']['after']['values'][k]-run['counters']['before']['values'][k] for k in L.COUNTERS}
                    need(all(counters[k]>0 for k in ('MXU_BUSY','MXU_MAC','VPU_BUSY')),'Not actual MXU/VPU computation')
                    need(run['icount']==c['isa_icount'],'ISA/board instruction count differs')
                    (out/f'output-{c["request"]}.bin').write_bytes(actual)
                    row=dict(c,bitwise_equal=True,pl_run=run,host_run_through_snap_ms=host_ms,device_ms=run['cycles']/99990,refill=rr,counter_delta=counters)
                    r['records'].append(row);cache[c['expert']]=c['slot'];ages[c['expert']]=c['request']
                    E.stop(t);need(Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot,'Boot changed')
                    need(t.reg(72)==hardware['build_id'] and t.reg(156)==hardware['cfg_hash'] and t.meta(1)==hardware['clock_hz'],'Hardware changed')
                    save(out/'partial.json',r)
                    print(f'Expert {c["expert"]} slot {c["slot"]} {"Hit" if c["hit"] else "Miss"}: cycles={run["cycles"]} bitwise=True MXU_MAC={counters["MXU_MAC"]}',flush=True)
                E.frame(conn,{'type':'DONE','passed':True,'requests':len(r['records'])})
        r['boot_id_after']=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        # firmware is a write-only sysfs attribute on some supported kernels.
        r['firmware_after']={'filename':fw_name,'sha256':sha(fw),'manager_state':(manager/'state').read_text().strip()}
        need(sha(fw)==sha(binary) and r['firmware_after']['manager_state']=='operating' and r['boot_id_after']==boot,'Bitstream/boot changed')
        need(Path('/sys/module/linux_transport/srcversion').read_text().strip()==seal['module_srcversion'],'Module changed')
        doc=report_doc(m,r['records'],hardware,reserved);save(out/'observability.json',doc)
        command([sys.executable,'-B',folder/'observability_report.py',out/'observability.json','--output',out/'formal'])
        r['passed']=True
    except Exception as exc:
        r['error']=type(exc).__name__+': '+str(exc);print('FAILED: '+r['error'],flush=True)
    finally:
        if t is not None:
            try:E.stop(t);r['drained']=True
            except Exception as exc:r['drain_error']=str(exc);r['passed']=False
            t.close()
        save(out/'report.json',r)
    print(json.dumps({'passed':r['passed'],'report':str(out/'report.json')}),flush=True)
    return 0 if r['passed'] else 1


def client(out):
    m=check(out/'payload');seal=json.loads((out/'sealed.json').read_text());E=helper('pc_base',ROOT/'boards/zcu102/expert_stream.py');E.SIZE=STRIDE
    bodies={e:(out/'data'/f'expert-{e}.bin').read_bytes() for e in range(5)}
    need(digest(b''.join(bodies.values()))==m['pool_sha256'],'PC pool drift');deadline=time.perf_counter()+1800
    print('PC waiting for board READY; do not run any other client',flush=True)
    while True:
        try:
            line=ssh('test -f '+seal['remote']+'/ready.json && cat '+seal['remote']+'/ready.json')
            ready=json.loads(line);need(ready['session']==m['session'],'Stale READY');break
        except RuntimeError:
            need(time.perf_counter()<deadline,'Board READY timeout');time.sleep(2)
    records=[]
    with socket.create_connection((BOARD,PORT),timeout=15) as conn:
        conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        while True:
            h=E.header(conn)
            if h.get('type')=='DONE':need(h['passed'] and len(records)==7,'Incomplete network sequence');break
            begin=time.perf_counter_ns();c=m['cases'][h['request']-1];identity=net_id(m,c,h.get('bad',False))
            need(not c['hit'] and E.matches(h,dict(identity,type='REQUEST')),'Unexpected request')
            body=bodies[c['expert']]
            if h['bad']:body=bytes([body[0]^1])+body[1:]
            E.frame(conn,dict(identity,type='SLOT'));a=time.perf_counter_ns();conn.sendall(body);b=time.perf_counter_ns()
            E.frame(conn,{'type':'SENT','request':c['request'],'response_ms':(a-begin)/1e6,'sendall_ms':(b-a)/1e6})
            ack=E.header(conn);need(ack.get('type')=='ACK' and ack['accepted']==(not h['bad']),'Payload acceptance mismatch')
            records.append({'request':c['request'],'bad':h['bad'],'response_ms':(a-begin)/1e6,'sendall_ms':(b-a)/1e6})
            save(out/'pc-client.json',{'passed':False,'records':records})
    save(out/'pc-client.json',{'passed':True,'records':records,'clock':time.get_clock_info('perf_counter').__dict__})
    print('PC client passed; 6 refills + 1 rejected corrupt payload',flush=True);return 0


def collect(out):
    seal=json.loads((out/'sealed.json').read_text());m=check(out/'payload');remote=seal['remote']
    need(remote.startswith('/home/ubuntu/opentpu-moe-expert/') and remote.rsplit('/',1)[1].isalnum(),'Bad remote path')
    evidence=out/('evidence-'+stamp());evidence.mkdir()
    ssh('cd '+remote+' && tar cf evidence.tar run-* manifest.json module.json')
    scp(SSH+':'+remote+'/evidence.tar',evidence/'evidence.tar')
    with tarfile.open(evidence/'evidence.tar') as tar:
        for f in tar.getmembers():need(not Path(f.name).is_absolute() and '..' not in Path(f.name).parts and (f.isfile() or f.isdir()),'Unsafe archive')
        tar.extractall(evidence/'raw',filter='data')
    need(sha(evidence/'raw/manifest.json')==seal['manifest_sha256'],'Remote manifest drift')
    paths=list((evidence/'raw').glob('run-*/report.json'));need(len(paths)==1,'Ambiguous attempt');root=paths[0].parent;r=json.loads(paths[0].read_text())
    need(r['passed'] and r['drained'] and r['boot_id_after']==seal['boot_id'],'Board failed or rebooted')
    need(len(r['records'])==9 and len(r['negative_checks'])==8 and all(x['passed'] for x in r['negative_checks']),'Incomplete verification')
    for c in m['cases']:
        need((root/f'output-{c["request"]}.bin').read_bytes()==(out/'payload'/c['golden']).read_bytes(),'Independent full output comparison failed')
    command([sys.executable,'-B',ROOT/'tools/observability_report.py',root/'observability.json','--output',evidence/'formal'])
    audit=helper('audit',ROOT/'rtl/vivado2018_adapter.py');need(audit.manifest()==m['upstream_sha256'],'Upstream changed')
    groups={}
    for label,hit in (('Hit',True),('Miss',False)):
        rows=[x for x in r['records'] if x['hit']==hit]
        groups[label]={'n':len(rows),'device_ms_mean':statistics.mean(x['device_ms'] for x in rows),
            'cycles_mean':statistics.mean(x['pl_run']['cycles'] for x in rows),
            'counters_mean':{k:statistics.mean(x['counter_delta'][k] for x in rows) for k in rows[0]['counter_delta']},
            'refill_ms_mean':0 if hit else statistics.mean(x['refill']['refill_ms'] for x in rows)}
    hit_ms=groups['Hit']['device_ms_mean'];miss_ms=groups['Miss']['device_ms_mean'];ddr_floor=320*STRIDE/1.72e9*1000
    estimates=[{'hit_rate':h,'expected_misses':320*(1-h),'expert_serial_ms':320*(h*hit_ms+(1-h)*miss_ms),
                'refill_only_ms':320*(1-h)*groups['Miss']['refill_ms_mean']} for h in (0,.5,.8,.9,.95,.99)]
    result={'passed':True,'evidence':'board','groups':groups,'expert_only_estimate':estimates,
        'DDR_reference_1_72GBps_expert_read_ms':ddr_floor,'slot_bytes':STRIDE,'old_WG8_synthetic_slot_bytes':1691648,
        'raw_slot_only_upper_bound':(1<<30)//STRIDE,'pool_slots':SLOTS,
        'refill_to_hit_compute_ratio':groups['Miss']['refill_ms_mean']/hit_ms,'upstream_unchanged':True,
        'negative_checks':r['negative_checks'],'boot_id':seal['boot_id'],'module_sha256':seal['module_sha256'],
        'module_srcversion':seal['module_srcversion'],'bitstream_sha256':BIT_SHA,'bytes_compared':9*H*4,
        'observability_input':str(root/'observability.json'),'formal_report':str(evidence/'formal/report.json'),
        'limits':['Synthetic weights, one token H2048/F512, 9 access sequence: 3 Hit/6 Miss, not a statistical performance campaign.',
            '40 layers x top8=320 is assumed. No real 35B weights/routing/head/attention/DeltaNet/shared experts; no measured full-model latency.',
            'The cache hit rates are assumptions, not predictions from four slots. Miss cycles already contain refill wait; do not add DDR floor again.',
            'Actual layout WG1 is 1712128 bytes; old 1691648 byte synthetic slot was WG8 sizing. Cross-step refill timings are not an identical-byte benchmark.']}
    save(evidence/'report.json',result)
    print(json.dumps({'passed':True,'report':str(evidence/'report.json')}),flush=True);return 0


def main():
    ap=argparse.ArgumentParser(description=__doc__);g=ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--prepare',action='store_true')
    for n in ('check','stage','serve','client','collect'):g.add_argument('--'+n,type=Path)
    a=ap.parse_args()
    if a.prepare:return prepare()
    if a.check:check(a.check.resolve());print('Assets checked; no hardware access');return 0
    if a.stage:return stage(a.stage.resolve())
    if a.serve:return serve(a.serve.resolve())
    if a.client:return client(a.client.resolve())
    return collect(a.collect.resolve())


if __name__=='__main__':raise SystemExit(main())
