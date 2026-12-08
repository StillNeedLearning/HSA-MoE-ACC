"""Step8.4a: synthetic IF-01/IF-04 refill on the accepted bitstream, never reprogram.

PC --prepare, --client STAGING, --collect STAGING; board sudo --serve PAYLOAD.
All assets/evidence live outside Git. No real model weights or credentials.
"""
import argparse
import array
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
BASE = Path('D:/workspace/moe_lab/output/zcu102-expert-stream')
SSH = 'ubuntu@192.168.2.99'
BOARD, PC, PORT = '192.168.2.99', '192.168.2.10', 18584
SLOT, OUT, PROG, MB, SOURCE = 0x02000000, 0x02400000, 0x02800000, 0x01000000, 0x01001000
SIZE, MAGIC = 1691648, 0x4d4f4531
ARM, COMMIT, END = 0x40204f04, 0x40204f05, 0x4f06
BIT_SHA = 'f44570164ff55e0d4e7748fab68cae4ddd5f68b8306211581f4b90730e897a22'
PREVIOUS = Path('D:/workspace/moe_lab/output/zcu102-memory-optimization/board-20261127T015416089599Z')
NAMES = ('boards/zcu102/linux_transport.c', 'boards/zcu102/expert_stream.py', 'docs/zcu102-expert-stream-baseline.md')


def stamp(): return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
def need(ok, msg):
    if not ok: raise RuntimeError(msg)
def sha_bytes(b): return hashlib.sha256(b).hexdigest()
def sha(p): return sha_bytes(Path(p).read_bytes())
def save(p, v): Path(p).write_text(json.dumps(v, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
def helper(name, p):
    s = importlib.util.spec_from_file_location(name, p)
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
def command(args, cwd=None):
    p = subprocess.run(list(map(str, args)), cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
    need(p.returncode == 0, f'{args[0]} exit={p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}')
    return p.stdout + p.stderr
def ssh(cmd): return command(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', SSH, cmd])
def scp(src, dst): return command(['scp', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', src, dst])


def frame(sock, d):
    b = json.dumps(d, separators=(',', ':')).encode('ascii')
    need(len(b) <= 4096, 'Header too large'); sock.sendall(struct.pack('!I', len(b))+b)
def recv_exact(sock, n):
    need(0 <= n <= SIZE, 'Unbounded body')
    b = bytearray(n); v = memoryview(b); at = 0
    while at < n:
        got = sock.recv_into(v[at:]); need(got > 0, 'Peer closed connection'); at += got
    return bytes(b)
def header(sock):
    n = struct.unpack('!I', recv_exact(sock, 4))[0]
    need(0 < n <= 4096, 'Bad frame size')
    d = json.loads(recv_exact(sock, n)); need(isinstance(d, dict), 'Bad JSON header'); return d
def identity(m, c, mode='refill'):
    return {'version': 1, 'session': m['session'], 'run': 2 if mode == 'refill' else 1,
            'request': c['request'], 'layer': c['layer'], 'expert': c['expert'], 'slot': 0,
            'generation': c['generation'], 'bytes': SIZE, 'sha256': c['sha256']}
def matches(h, expected): return all(type(h.get(k)) is type(v) and h[k] == v for k, v in expected.items())
def words(m, c):
    return [MAGIC, m['session'], 2, c['request'], c['layer'], c['expert'], 0, c['generation'], SIZE, 1]
def ioctl(t, cmd, m=None, c=None):
    if cmd == END: return t.fcntl.ioctl(t.fd, cmd)
    b = array.array('I', [m['session'], 2, c['request'], c['layer'], c['expert'], c['generation'], SIZE, c['flag']])
    return t.fcntl.ioctl(t.fd, cmd, b, True)
def write(t, data, at): need(os.pwrite(t.fd, data, at) == len(data), 'Short DDR write')
def read(t, n, at):
    b = os.pread(t.fd, n, at); need(len(b) == n, 'Short DDR read'); return b
def wait(t, mask, wanted, seconds=5, errors=True, drained=False):
    end = time.monotonic()+seconds
    while time.monotonic() < end:
        st = t.reg(12)
        if errors: need(not st & 0x312, 'PL error '+hex(st))
        if st & mask == wanted and (not drained or t.meta(7) & 0xffff0303 == 0x4d320003): return st
        time.sleep(.0001)
    raise TimeoutError('PL wait timeout')
def stop(t):
    t.write(8, 0); wait(t, 8, 8, drained=True); ioctl(t, END)
def load(t, folder, c):
    stop(t)
    write(t, struct.pack('<10I', *words(c['manifest'], c))+bytes(24), SOURCE)
    write(t, bytes(256), MB)
    write(t, b'\x55'*SIZE, SLOT)
    write(t, b'\xa5'*(SIZE+128), OUT-64)
    code = (folder/c['program']).read_bytes(); write(t, code, PROG)
    t.write(16, PROG); t.write(20, len(code)//32); t.write(8, 2); wait(t, 4, 0, drained=True)


def programs(cfg, c):
    from opentpu import isa as I
    p = [I.ld(SOURCE, 32768, 16), I.st(MB, 32768, 16),
         I.waitw(c['flag'], 32784, c['generation'], I.C_EQ, interval=c['interval'], timeout=1 << 31),
         I.st(MB+64, 32784, 1)]
    for at in range(0, SIZE, 16384*4):
        n = min(16384, (SIZE-at)//4)
        p += [I.ld(SLOT+at, 0, n), I.st(OUT+at, 0, n)]
    return p+[I.halt()]


def selftest(out):
    import io
    rows = []
    expected = {'version': 1, 'generation': 7, 'bytes': SIZE}
    for h in [dict(expected, generation=6), dict(expected, bytes=SIZE+4), dict(expected, version=True), {}]:
        need(not matches(h, expected), 'Bad protocol identity accepted'); rows.append('reject:'+repr(h))
    class Peer:
        def __init__(self, b): self.b=io.BytesIO(b)
        def recv_into(self, v): return self.b.readinto(v[:min(13,len(v))])
    b = bytes(range(256))*32; need(recv_exact(Peer(b), len(b)) == b, 'Partial TCP read')
    for b in [struct.pack('!I', 4097), struct.pack('!I', 4)+b'[]  ']:
        try: header(Peer(b))
        except RuntimeError: rows.append('reject malformed frame')
        else: raise RuntimeError('Malformed frame accepted')
    save(out/'software-tests.json', {'passed': True, 'evidence': 'software-not-board', 'checks': rows, 'partial_reads': True})


def prepare():
    os.chdir(ROOT); os.environ['PYTHONDONTWRITEBYTECODE']='1'
    sys.path.insert(0, str(ROOT/'third_party/opentpu'))
    from opentpu import target, isa as I
    from opentpu.isasim import Machine
    import numpy as np
    A=helper('adapter', ROOT/'rtl/vivado2018_adapter.py'); before=A.manifest()
    out=BASE/stamp();out.mkdir(parents=True);payload=out/'payload';payload.mkdir();data=out/'data';data.mkdir()
    print('OUTPUT '+str(out),flush=True)
    selftest(out); cfg=target.config('configs/zcu102-qwen3-d128.toml')
    need(target.arch_hash(cfg)==3374276054, 'Architecture changed')
    m={'version':1,'session':secrets.randbelow(0x7ffffffe)+1,'rounds':20,'warmups':2,'slot_bytes':SIZE,
       'bit_sha256':BIT_SHA,'cfg':asdict(cfg),'cases':[],'source_sha256':{n:sha(ROOT/n) for n in NAMES},
       'upstream_sha256':before,'seed':8401,'test_kind':'synthetic byte-slot; no real MoE model or routing'}
    for r in range(m['rounds']+m['warmups']):
        body=np.random.default_rng([m['seed'],r]).integers(0,256,SIZE,dtype=np.uint8).tobytes()
        c={'request':r+1,'generation':r+1,'layer':r%40,'expert':r%256,'flag':MB+128+(r%2)*64,
           'interval':64 if r%2==0 else 1000,'sha256':sha_bytes(body),'program':f'program-{r}.bin','data':f'slot-{r}.bin','warmup':r<m['warmups']}
        p=programs(cfg,c); image=np.zeros(PROG+4096,dtype=np.uint8)
        image[SOURCE:SOURCE+64]=np.frombuffer(struct.pack('<10I',*words(m,c))+bytes(24),dtype=np.uint8)
        image[SLOT:SLOT+SIZE]=0x55; image[OUT-64:OUT+SIZE+64]=0xa5
        machine=Machine(cfg,[p],[image]);calls=[]
        def host(mc):
            sl=mc.slices[0];need(sl.dram[MB:MB+40].tobytes()==struct.pack('<10I',*words(m,c)), 'ISA request post mismatch')
            sl.dram[SLOT:SLOT+SIZE]=np.frombuffer(body,dtype=np.uint8)
            sl.dram[c['flag']:c['flag']+4]=np.frombuffer(struct.pack('<I',c['generation']),dtype=np.uint8);calls.append(1)
        machine.host=host;machine.run(max_steps=1000)
        golden=machine.slices[0].dram[OUT:OUT+SIZE].tobytes()
        need(golden==body and len(calls)==1, 'ISA slot copy/host wait mismatch')
        c.update(golden_sha256=sha_bytes(golden),instructions=len(p),icount=machine.slices[0].icount)
        (data/c['data']).write_bytes(golden);(payload/c['program']).write_bytes(I.assemble(p).astype('<u4').tobytes())
        m['cases'].append(c);del machine,image
    # Deliberate bounded timeout, then a normal run must recover without reprogramming.
    p=[I.waitw(MB+128,0,0x1234,I.C_EQ,interval=1000,timeout=1000000),I.halt()]
    (payload/'timeout.bin').write_bytes(I.assemble(p).astype('<u4').tobytes())
    m['pool_sha256']=sha_bytes(''.join(c['sha256'] for c in m['cases']).encode('ascii'))
    for src,name in [(ROOT/'boards/zcu102/linux_transport.c','linux_transport.c'),(Path(__file__),'expert_stream.py'),
                     (ROOT/'boards/zcu102/linux_selftest.py','linux_selftest.py'),(ROOT/'tools/observability_report.py','observability_report.py')]:shutil.copyfile(src,payload/name)
    (payload/'Makefile').write_text('obj-m += linux_transport.o\nall:\n\t$(MAKE) -C /lib/modules/$(shell uname -r)/build M=$(CURDIR) modules\n',encoding='ascii')
    m['files']={p.name:sha(p) for p in payload.iterdir() if p.is_file()};save(payload/'manifest.json',m)
    save(out/'isa-report.json',{'passed':True,'evidence':'isa','rounds':len(m['cases']),'bytes_compared':SIZE*len(m['cases']),
                              'host_hooks':len(m['cases']),'pool_sha256':m['pool_sha256'],'upstream_unchanged':A.manifest()==before})
    remote='/home/ubuntu/opentpu-expert/'+out.name
    with tarfile.open(out/'payload.tar','w') as t:
        for p in payload.iterdir():t.add(p,arcname=p.name)
    ssh('mkdir -p '+shlex.quote(remote));scp(out/'payload.tar',SSH+':'+remote+'/payload.tar')
    log=ssh('cd '+remote+' && tar xf payload.tar && make -j2 && python3 expert_stream.py --seal .')
    (out/'remote-compile.log').write_text(log,encoding='utf-8');scp(SSH+':'+remote+'/sealed.json',out/'sealed.json')
    save(out/'staging.json',{'passed':True,'remote':remote,'sealed_sha256':sha(out/'sealed.json'),'upstream_unchanged':A.manifest()==before,
                           'root_command':'sudo python3 expert_stream.py --serve .','PL_started':False})
    print(json.dumps({'passed':True,'staging':str(out),'remote':remote}),flush=True);return 0


def seal(folder):
    need(not(folder/'sealed.json').exists(),'Already sealed');m=json.loads((folder/'manifest.json').read_text())
    for n,h in m['files'].items():need(sha(folder/n)==h,'Asset changed: '+n)
    m['module_sha256']=sha(folder/'linux_transport.ko');m['module_srcversion']=command(['modinfo','-F','srcversion',folder/'linux_transport.ko']).strip()
    m['vermagic']=command(['modinfo','-F','vermagic',folder/'linux_transport.ko']).strip();need(m['vermagic'].startswith(os.uname().release+' '),'Kernel mismatch')
    m['files']['linux_transport.ko']=m['module_sha256'];save(folder/'sealed.json',m);print('Sealed, no hardware access');return 0


def begin(t, folder, m, c, boot, live):
    c=dict(c,manifest=m);load(t,folder,c)
    if live:ioctl(t,ARM,m,c)
    else:write(t,struct.pack('<I',c['generation']),c['flag'])
    t.write(8,4);before=t.snap(boot);start=time.monotonic_ns();t.write(8,1)
    return before,start
def complete(t, before, boot):
    wait(t,1,1,seconds=10);status=wait(t,8,8,drained=True)
    cycles=t.reg(24)|(t.reg(28)<<32);icount=t.reg(32);after=t.snap(boot)
    need(after['values']['RUNNING']-before['values']['RUNNING']==cycles>0,'CYCLES/SNAP mismatch')
    return {'cycles':cycles,'icount':icount,'counters':{'regmap':5,'scope':'run_only','dram_beat_bytes':64,'before':before,'after':after},
            'completion':{'halted':bool(status&1),'wr_idle':bool(status&8),'output_visible':True}}
def guards(t):
    need(read(t,64,OUT-64)==b'\xa5'*64 and read(t,64,OUT+SIZE)==b'\xa5'*64,'Output guard corrupted')
def expect_errno(call, expected):
    try:call()
    except OSError as e:need(e.errno==expected,f'Unexpected errno {e.errno}, expected {expected}');return
    raise RuntimeError('Protected operation accepted')


def serve(folder):
    import errno
    import numpy as np
    need(os.geteuid()==0,'Run with sudo on Ubuntu');need(not list(folder.glob('run-*')),'Fresh staged directory required')
    m=json.loads((folder/'sealed.json').read_text())
    for n,h in m['files'].items():need(sha(folder/n)==h,'Sealed asset changed: '+n)
    L=helper('linux',folder/'linux_selftest.py');reserved=L.reservation();out=folder/('run-'+stamp());out.mkdir()
    report={'passed':False,'evidence':'board','reservation':reserved,'records':[],'resident_controls':[],'link_baseline':[],'negative_checks':[]};t=None
    try:
        need(Path('/sys/class/fpga_manager/fpga0/state').read_text().strip()=='operating','Accepted bitstream must already be loaded')
        prior=Path('/sys/module/linux_transport/srcversion').read_text().strip()
        need(prior in ('9F46BF22FB85BB316C32FC2', m['module_srcversion']),
             'Expected accepted Step8.3d driver or this sealed refill driver; refusing unknown replacement')
        report['prior_module_srcversion']=prior
        t=L.Transport();need(t.reg(72)==0xb183d201 and t.reg(156)==3374276054 and t.reg(64)&(1<<31),'Wrong build/WAITW missing')
        need(t.meta(1)==99990000 and t.meta(8)==1,'Expected 100MHz dual HP profile')
        st=t.reg(12);need(not st&0x316 and (not st&128 or st&1),'Active/erroring prior RUN')
        t.write(8,0);wait(t,8,8,drained=True);t.close();t=None
        command(['rmmod','linux_transport']);command(['insmod',folder/'linux_transport.ko','optimized=1','streaming=1','clock_hz=100000000'])
        need(Path('/dev/otpu_linux').exists(),'Driver probe failed');t=L.Transport()
        hardware={'id':t.reg(0),'build_id':t.reg(72),'cfg_hash':t.reg(156),'caps':t.reg(64),'clock_hz':t.meta(1),'streaming':t.meta(9),
                  'hp_widths':[t.meta(k) for k in (2,3,5,6)],'module_srcversion':Path('/sys/module/linux_transport/srcversion').read_text().strip()}
        need(hardware['id']==0x4f545055 and hardware['build_id']==0xb183d201 and hardware['caps']&(1<<31) and hardware['clock_hz']==99990000 and
             hardware['streaming']==1 and hardware['hp_widths']==[0]*4 and hardware['module_srcversion']==m['module_srcversion'],'Hardware identity/AFI mismatch')
        report['hardware']=hardware;boot=reserved['boot_id']
        # Matched resident control uses the identical instruction sequence and byte count.
        for j in range(4):
            c=m['cases'][j];before,_=begin(t,folder,m,c,boot,False)
            r=complete(t,before,boot);actual=read(t,SIZE,OUT);need(actual==b'\x55'*SIZE,'Resident control copy mismatch');guards(t)
            r.update(warmup=j==0,bitwise_equal=True);report['resident_controls'].append(r);stop(t)
        save(out/'partial.json',report)
        with socket.socket() as server:
            server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);server.bind((BOARD,PORT));server.listen(1);server.settimeout(900)
            save(folder/'ready.json',{'ready':True,'run':out.name,'port':PORT,'session':m['session']});print('READY '+str(out),flush=True)
            conn,peer=server.accept();need(peer[0]==PC,'Unexpected client address')
            with conn:
                conn.settimeout(10);conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                for mode in ('link','refill'):
                    for idx,c in enumerate(m['cases']):
                        expected=identity(m,c,mode);row={'mode':mode,'request':c['request'],'warmup':c['warmup']};before=None
                        if mode=='refill':
                            before,start=begin(t,folder,m,c,boot,True)
                            end=time.monotonic()+3
                            while read(t,40,MB)!=struct.pack('<10I',*words(m,c)):
                                need(time.monotonic()<end,'PL mailbox post timeout');time.sleep(.0001)
                            need(not t.reg(12)&1 and struct.unpack('<I',read(t,4,c['flag']))[0]==0,'WAITW did not block')
                            request_at=time.monotonic_ns()
                            if idx==0:
                                for name,call,err in [
                                    ('outside_slot',lambda:write(t,b'1234',PROG),errno.EPERM),
                                    ('flag_bypass',lambda:write(t,b'1234',c['flag']),errno.EPERM),
                                    ('out_of_order_chunk',lambda:write(t,b'1234',SLOT+4),errno.EPERM),
                                    ('early_commit',lambda:ioctl(t,COMMIT,m,c),errno.ENODATA),
                                    ('stale_generation',lambda:ioctl(t,COMMIT,m,dict(c,generation=c['generation']+1)),errno.ESTALE),
                                    ('rearm_active',lambda:ioctl(t,ARM,m,c),errno.EBUSY),
                                    ('end_active',lambda:ioctl(t,END),errno.EBUSY)]:
                                    expect_errno(call,err);report['negative_checks'].append(name)
                        service=time.monotonic_ns();frame(conn,dict(expected,type='REQUEST',mode=mode))
                        while True:
                            h=header(conn)
                            if h.get('type')!='SLOT' or not matches(h,expected):
                                frame(conn,{'type':'ERROR','reason':'stale_or_invalid_header'});report['negative_checks'].append('network_stale_header');continue
                            rx=time.monotonic_ns();body=recv_exact(conn,SIZE);received=time.monotonic_ns()
                            if sha_bytes(body)!=c['sha256']:
                                need(mode=='refill' and not t.reg(12)&1 and read(t,4,c['flag'])==bytes(4),'Corrupt payload released PL')
                                frame(conn,{'type':'ERROR','reason':'payload_sha256'});report['negative_checks'].append('network_corrupt_payload');continue
                            break
                        row['pc_ps_service_ms']=(received-service)/1e6;row['body_receive_ms']=(received-rx)/1e6
                        if mode=='link':
                            frame(conn,dict(expected,type='RECEIVED'));sent=time.monotonic_ns();conn.sendall(body)
                            ack=header(conn);need(ack.get('type')=='ECHO_ACK' and matches(ack,expected),'Echo mismatch')
                            row['ps_pc_service_ms']=(time.monotonic_ns()-sent)/1e6;report['link_baseline'].append(row)
                            frame(conn,dict(expected,type='RESULT',record=row))
                        else:
                            dd=time.monotonic_ns();write(t,body,SLOT);dd_done=time.monotonic_ns()
                            commit_begin=time.monotonic_ns();ioctl(t,COMMIT,m,c);committed=time.monotonic_ns()
                            end=time.monotonic()+5
                            while read(t,4,MB+64)!=struct.pack('<I',c['generation']):
                                need(time.monotonic()<end,'Wake acknowledgement timeout');time.sleep(.0001)
                            acked=time.monotonic_ns();r=complete(t,before,boot)
                            output=read(t,SIZE,OUT);need(output==body and sha_bytes(output)==c['golden_sha256'],'PL/ISA full-slot mismatch');guards(t)
                            need(r['icount']==c['icount'],'Retired instruction mismatch')
                            (out/f"output-{idx}.bin").write_bytes(output)
                            expect_errno(lambda:ioctl(t,COMMIT,m,c),errno.EALREADY)
                            row.update(ps_ddr_write_ms=(dd_done-dd)/1e6,commit_ioctl_ms=(committed-commit_begin)/1e6,
                                       refill_ms=(committed-request_at)/1e6,wake_ack_upper_ms=(acked-commit_begin)/1e6,
                                       bitwise_equal=True,output_sha256=sha_bytes(output),pl_run=r)
                            report['records'].append(row);stop(t)
                            frame(conn,dict(expected,type='RESULT',record=row))
                        # A replay returns the cached answer, never re-executes DMA or PL.
                        h=header(conn)
                        if h.get('type')=='REPLAY' and matches(h,expected):
                            frame(conn,dict(expected,type='RESULT',record=row,replayed=True));report['negative_checks'].append('duplicate_deduplicated');h=header(conn)
                        need(h.get('type')=='NEXT' and matches(h,expected),'NEXT identity mismatch')
                        save(out/'partial.json',report)
                stop(t);write(t,bytes(256),MB);code=(folder/'timeout.bin').read_bytes();write(t,code,PROG)
                t.write(16,PROG);t.write(20,len(code)//32);t.write(8,2);wait(t,4,0,drained=True);t.write(8,1)
                status=wait(t,0x102,0x102,errors=False);need(status&0x102==0x102,'WAITW timeout not signalled');stop(t)
                c=m['cases'][0];before,_=begin(t,folder,m,c,boot,False);complete(t,before,boot);need(read(t,SIZE,OUT)==b'\x55'*SIZE,'Timeout recovery mismatch');stop(t)
                report['negative_checks'].append('WAITW_timeout_and_next_run_recovery');frame(conn,{'type':'FINISHED','passed':True})
        # Report uses v1 microtest compatibility fields, not fake language tokens.
        samples=[]
        for row,c in zip(report['records'],m['cases']):
            r=dict(row['pl_run'],run_id='refill-'+str(c['request']),phase='prefill',phase_semantics='synthetic expert slot microbenchmark; not LLM prefill')
            samples.append({'request_id':str(c['request']),'session_id':str(m['session']),'status':'ok','warmup':c['warmup'],'output_tokens':0,
                'timing':{'ttft_ms':None,'prefill_host_ms':None,'decode_step_ms':None,'inter_token_ms':None},'pl_runs':[r],
                'experts':{'lookups':1,'hits':0,'misses':1,'refill_bytes':SIZE,'wait_ms':row['refill_ms']},
                'transfers':[{'path':'pc_ps','direction':'write','bytes':SIZE,'elapsed_ms':row['pc_ps_service_ms']},
                             {'path':'ps_pl','direction':'write','bytes':SIZE,'elapsed_ms':row['ps_ddr_write_ms']+row['commit_ioctl_ms']}]})
        report.update(schema_version='observability-v1',passed=True,
            condition={'target':'ZCU102-xczu9eg-ffvb1156-2-e','implementation_id':'if04-single-slot-waitw-v1','quantization':'synthetic-slot-bytes','cache_state':'cold','clock_khz':hardware['clock_hz']/1000,
                'model':{'id':'synthetic/if04-expert-slot','revision':'seed8401-v1','weights_sha256':m['pool_sha256']},
                'workload':{'prompt':'Synthetic expert refill; no language inference','prompt_token_ids':[0],'max_new_tokens':1,'batch_size':1,'context_capacity':2,'prefill_chunk':1,'sampling':'greedy','kind':'synthetic-expert-slot'},
                'architecture':{'S':1,'D':128,'CFG_HASH':3374276054,'HP_ports':2,'read_outstanding':4},
                'environment':{'kernel':platform.release(),'python':platform.python_version(),'numpy':np.__version__,'Linux_boot_id':boot},
                'transport':{'kind':'TCP single peer + exclusive Device-memory driver','slot_bytes':SIZE,'one_outstanding_request':True}},
            provenance={'bitstream_sha256':BIT_SHA,'module_sha256':m['module_sha256'],'source_sha256':m['source_sha256'],
                'schema_compatibility':'v1 requires token fields: [0]/greedy are unused placeholders, output_tokens=0; no LLM tokens measured',
                'wake_measurement':'PS commit ioctl start to observing PL DDR acknowledgement; includes barriers, polling and scheduling; upper bound, not pure PL cycles',
                'no_bitstream_reload':True,'no_real_model_weights':True},samples=samples)
        save(out/'report.json',report);command([sys.executable,folder/'observability_report.py',out/'report.json','--output',out/'validation'])
    except Exception as exc:
        report.update(passed=False,error=f'{type(exc).__name__}: {exc}');print('FAILED:',report['error'],flush=True)
    finally:
        if t is not None:t.close()
        report['boot_id_after']=Path('/proc/sys/kernel/random/boot_id').read_text().strip();save(out/'report.json',report)
        d=subprocess.run(['dmesg'],capture_output=True,text=True);(out/'kernel-filtered.log').write_text('\n'.join(x for x in d.stdout.splitlines() if 'otpu_linux' in x or 'opentpu' in x)+'\n')
    print(json.dumps({'passed':report['passed'],'report':str(out/'report.json')}),flush=True);return 0 if report['passed'] else 1


def client(staging):
    m=json.loads((staging/'payload/manifest.json').read_text());out=staging/('client-'+stamp());out.mkdir();rows=[]
    with socket.create_connection((BOARD,PORT),timeout=10) as sock:
        sock.settimeout(15);sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        need(sock.getsockname()[0]==PC,'Unexpected PC address')
        for mode in ('link','refill'):
            for idx,c in enumerate(m['cases']):
                expected=identity(m,c,mode);h=header(sock);need(h.get('type')=='REQUEST' and h.get('mode')==mode and matches(h,expected),'Request identity mismatch')
                body=(staging/'data'/c['data']).read_bytes();need(sha_bytes(body)==c['sha256'],'PC asset changed')
                if mode=='refill' and idx==0:
                    frame(sock,dict(expected,type='SLOT',generation=0));need(header(sock).get('type')=='ERROR','Stale generation accepted')
                    bad=bytearray(body);bad[SIZE//2]^=1;frame(sock,dict(expected,type='SLOT'));sock.sendall(bad)
                    need(header(sock).get('type')=='ERROR','Corrupt payload accepted')
                start=time.monotonic_ns();frame(sock,dict(expected,type='SLOT'));sock.sendall(body)
                r=header(sock)
                if mode=='link':
                    need(r.get('type')=='RECEIVED' and matches(r,expected),'Upload acknowledgement mismatch');uploaded=time.monotonic_ns()
                    echoed=recv_exact(sock,SIZE);need(echoed==body,'Download bit mismatch');frame(sock,dict(expected,type='ECHO_ACK'))
                    r=header(sock);rows.append({'request':c['request'],'warmup':c['warmup'],'upload_ack_ms':(uploaded-start)/1e6,'echo_roundtrip_ms':(time.monotonic_ns()-start)/1e6})
                need(r.get('type')=='RESULT' and matches(r,expected),'Result identity mismatch')
                if idx==1:
                    frame(sock,dict(expected,type='REPLAY'));replay=header(sock);need(replay.get('replayed') is True and replay['record']==r['record'],'Replay re-executed or changed result')
                frame(sock,dict(expected,type='NEXT'))
        need(header(sock)=={'type':'FINISHED','passed':True},'Final board checks failed')
    save(out/'report.json',{'passed':True,'evidence':'network-client-not-PL-timing','records':rows});print(json.dumps({'passed':True,'report':str(out/'report.json')}));return 0


def collect(staging):
    stage=json.loads((staging/'staging.json').read_text());remote=stage['remote'];need(remote.startswith('/home/ubuntu/opentpu-expert/') and remote.rsplit('/',1)[1].isalnum(),'Unexpected remote')
    name='evidence-'+stamp();ssh('cd '+remote+' && tar cf '+name+'.tar run-* sealed.json')
    out=staging/name;out.mkdir();scp(SSH+':'+remote+'/'+name+'.tar',out/'evidence.tar')
    with tarfile.open(out/'evidence.tar') as t:
        for x in t.getmembers():need(not Path(x.name).is_absolute() and '..' not in Path(x.name).parts and (x.isfile() or x.isdir()),'Unsafe archive')
        t.extractall(out/'raw',filter='data')
    need(sha(out/'raw/sealed.json')==stage['sealed_sha256'],'Sealed metadata drift')
    files=list((out/'raw').glob('run-*/report.json'));need(len(files)==1,'Expected one board attempt');path=files[0];r=json.loads(path.read_text());m=json.loads((staging/'payload/manifest.json').read_text())
    need(r['passed'] and r['boot_id_after']==r['reservation']['boot_id'],'Board failure/reset')
    for idx,c in enumerate(m['cases']):
        actual=(path.parent/f'output-{idx}.bin').read_bytes();golden=(staging/'data'/c['data']).read_bytes()
        need(actual==golden and sha_bytes(actual)==c['golden_sha256'],'Independent PC full-slot bit mismatch')
    command([sys.executable,ROOT/'tools/observability_report.py',path,'--output',out/'formal'])
    A=helper('audit_adapter',ROOT/'rtl/vivado2018_adapter.py');need(A.manifest()==m['upstream_sha256'],'Upstream changed')
    import statistics
    live=[v for v in r['records'] if not v['warmup']];link=[v for v in r['link_baseline'] if not v['warmup']]
    def stats(xs):
        xs=sorted(xs);return {'n':len(xs),'mean':statistics.mean(xs),'min':xs[0],'max':xs[-1],'p50':statistics.median(xs),'p95_nearest_rank':xs[max(0,__import__('math').ceil(.95*len(xs))-1)]}
    summary={'passed':True,'evidence':'board','scope':'Step8.4a synthetic single-slot only','slot_bytes':SIZE,'measured_rounds':len(live),
        'pc_ps_service_MBps':SIZE*len(link)/sum(v['pc_ps_service_ms'] for v in link)/1000,
        'ps_pc_service_MBps':SIZE*len(link)/sum(v['ps_pc_service_ms'] for v in link)/1000,
        'refill_ms':stats([v['refill_ms'] for v in live]),'ps_ddr_write_ms':stats([v['ps_ddr_write_ms'] for v in live]),
        'wake_ack_upper_ms':stats([v['wake_ack_upper_ms'] for v in live]),
        'resident_cycles':stats([v['cycles'] for v in r['resident_controls'] if not v['warmup']]),
        'negative_checks':r['negative_checks'],'raw_report':str(path),'raw_sha256':sha(path),
        'source_sha256':{n:sha(ROOT/n) for n in NAMES},'upstream_unchanged':True,'independent_bytes_compared':SIZE*len(m['cases']),
        'limits':['Synthetic slot copy, not real 35B expert arithmetic/router/cache policy.',
                  'Wake is a PS-observed upper bound including barriers/polling/scheduling, not pure WAITW hardware cycles.',
                  'Network rates include application framing/validation and differ from PHY wire rate.','20 rounds: descriptive p95, not production tail latency.']}
    save(out/'report.json',summary);print(json.dumps({'passed':True,'report':str(out/'report.json')}));return 0


def main():
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--prepare',action='store_true');g.add_argument('--seal',type=Path);g.add_argument('--serve',type=Path);g.add_argument('--client',type=Path);g.add_argument('--collect',type=Path)
    a=p.parse_args()
    if a.prepare:return prepare()
    if a.seal:return seal(a.seal.resolve())
    if a.serve:return serve(a.serve.resolve())
    if a.client:return client(a.client.resolve())
    return collect(a.collect.resolve())


if __name__=='__main__':raise SystemExit(main())
